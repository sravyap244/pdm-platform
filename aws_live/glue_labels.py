"""Phase 3: AWS Glue (Python shell) job = the nightly LABEL job. Same logic as batch/labels/*, on S3.
  Bronze  pdm_bronze.sap_work_orders   every SAP export line as received (history + nightly exports)
  Silver  pdm_silver.work_orders       one row per wo_id (latest export wins) + flags
  Gold    pdm_gold.failures            one row per REAL failure (PM01 + F-code, tickets <24 h apart merged)
  Gold    pdm_gold.rul_labels          one row per machine-minute: hours to next failure, capped at 168,
                                       censored minutes dropped, fail_24h = rul_hours < 24 (classifier label)
Written as Parquet with awswrangler, which also creates/updates the Glue catalog tables -> Athena can query them.
Self-contained on purpose: Glue Python shell has pandas/numpy/awswrangler but not our deltalake helpers.
"""
import json
import sys

import awswrangler as wr
import boto3
import numpy as np
import pandas as pd

CAP_H = 168
MERGE_HOURS = 24
HOUR_NS = 3_600 * 10**9


def arg(name, default=None):
    flag = f"--{name}"
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default


LAKE = arg("lake_bucket")
s3 = boto3.client("s3")


def read_exports():
    rows = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=LAKE, Prefix="sap/exports/"):
        for o in page.get("Contents", []):
            body = s3.get_object(Bucket=LAKE, Key=o["Key"])["Body"].read().decode()
            for line in body.splitlines():
                if line.strip():
                    r = json.loads(line)
                    r["source_file"], r["file_ts"] = o["Key"], o["LastModified"].isoformat()
                    rows.append(r)
    return pd.DataFrame(rows)


def flag_work_orders(wo):
    wo = wo.sort_values("file_ts").drop_duplicates("wo_id", keep="last").copy()
    wo["malfunction_start"] = pd.to_datetime(wo["malfunction_start"], utc=True)
    wo["completed_ts"] = pd.to_datetime(wo["completed_ts"], utc=True)
    wo["is_breakdown"] = wo.order_type == "PM01"
    wo["is_preventive"] = wo.order_type == "PM02"
    wo["is_predictive"] = wo.order_type == "PM03"
    wo["is_real_failure"] = wo.close_code.fillna("").str.match(r"^F\d{2}$")
    wo["is_inconclusive"] = wo.close_code.isin(["ADJ", "CLN"])
    wo["is_duplicate_ticket"] = wo.wo_id.str.endswith("-DUP")
    wo["repair_minutes"] = ((wo.completed_ts - wo.malfunction_start).dt.total_seconds() / 60).round(1)
    return wo.drop(columns=["source_file", "file_ts"])


def failure_timeline(wo):
    f = wo[wo.is_breakdown & wo.is_real_failure].sort_values(["equipment_id", "malfunction_start"]).copy()
    gap = f.groupby("equipment_id").malfunction_start.diff()
    f["failure_id"] = (gap.isna() | (gap > pd.Timedelta(hours=MERGE_HOURS))).groupby(f.equipment_id).cumsum().astype(int)
    return (f.groupby(["equipment_id", "failure_id"])
             .agg(failure_ts=("malfunction_start", "min"), repaired_ts=("completed_ts", "max"),
                  close_code=("close_code", "first"), root_cause=("root_cause", "first"), n_tickets=("wo_id", "count"))
             .reset_index())


def _ns(s):
    return pd.to_datetime(s, utc=True).astype("datetime64[ns, UTC]").astype("int64").to_numpy()


def rul_for_machine(t, F, R, P, end):
    """t: minute starts (ns). F/R: failure and repair times. P: preventive completions. end: history end."""
    nxt = np.searchsorted(F, t, side="right")
    has_next = nxt < len(F)
    next_f = np.where(has_next, F[np.minimum(nxt, len(F) - 1)] if len(F) else 0, 0)
    prev = nxt - 1
    down = (prev >= 0) & (t < (R[np.maximum(prev, 0)] if len(R) else t))
    horizon = np.where(has_next, next_f, end)
    i = np.searchsorted(P, t, side="right")
    pm_next = np.where(i < len(P), P[np.minimum(i, len(P) - 1)] if len(P) else 0, np.iinfo(np.int64).max)
    censored = (pm_next < horizon) | ~has_next
    observed_h = (np.minimum(pm_next, horizon) - t) / HOUR_NS
    rul = np.where(censored, CAP_H, np.minimum(np.where(has_next, (next_f - t) / HOUR_NS, CAP_H), CAP_H))
    keep = ~down & (~censored | (observed_h >= CAP_H))
    return pd.DataFrame({"window_start": pd.to_datetime(t[keep], utc=True), "rul_hours": rul[keep].round(3),
                         "censored_kept": censored[keep]})


def rul_labels(wo, failures, start, end):
    """Labels only where sensor history exists: the 60-day history window (in production: the Gold minutes)."""
    grid = np.arange(_ns(pd.Series([start]))[0], _ns(pd.Series([end]))[0], 60 * 10**9, dtype=np.int64)
    out = []
    for eq in sorted(wo.equipment_id.unique()):
        f = failures[failures.equipment_id == eq].sort_values("failure_ts")
        p = np.sort(_ns(wo[(wo.equipment_id == eq) & wo.is_preventive].completed_ts.dropna()))
        r = rul_for_machine(grid, _ns(f.failure_ts), _ns(f.repaired_ts), p, grid[-1] + 60 * 10**9)
        out.append(r.assign(equipment_id=eq))
    rul = pd.concat(out, ignore_index=True)
    rul["fail_24h"] = rul.rul_hours < 24
    return rul, len(grid) * wo.equipment_id.nunique()


def naive(df):
    """Athena wants timestamps without a time zone: store UTC wall time."""
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)
    return df


def save(df, layer, table, partition_cols=None):
    wr.s3.to_parquet(naive(df.copy()), path=f"s3://{LAKE}/{layer}/{table}/", dataset=True, mode="overwrite",
                     database=f"pdm_{layer}", table=table, partition_cols=partition_cols)
    print(f"  wrote pdm_{layer}.{table}: {len(df):,} rows")


def main():
    bronze = read_exports()
    print(f"SAP export lines read: {len(bronze)} from {bronze.source_file.nunique()} file(s)")
    save(bronze.astype(str), "bronze", "sap_work_orders")
    hist = bronze[bronze.source_file.str.contains("dt=history")]
    start = pd.to_datetime(hist.malfunction_start, utc=True).min().floor("D")
    end = pd.to_datetime(hist.completed_ts, utc=True).max().ceil("D")
    wo = flag_work_orders(bronze)
    save(wo, "silver", "work_orders")
    failures = failure_timeline(wo)
    save(failures, "gold", "failures")
    rul, total = rul_labels(wo, failures, start, end)
    save(rul, "gold", "rul_labels", partition_cols=["equipment_id"])
    print(f"breakdowns {int(wo.is_breakdown.sum())} | real failures {len(failures)} | machine-minutes {total:,}"
          f" | labelled {len(rul):,} | fail_24h {int(rul.fail_24h.sum()):,} | capped {int((rul.rul_hours >= CAP_H).sum()):,}")


if __name__ == "__main__":
    main()