"""Lesson 5.3: labels.rul = ONE row per machine-minute: how many hours until the next failure?

  rul_hours = next failure_ts - window_start, CAPPED at 168 h (7 days)
Why the cap: beyond a week the planner only needs "healthy for now"; uncapped targets (hundreds of hours)
dominate the loss and make the model worst exactly where it matters, close to failure.

CENSORING (we don't know when it would have failed):
  - planned maintenance (PM02) happened before the next failure -> the part was replaced while degrading
  - the history ENDS before the next failure (the machine is still running today)
A censored minute is DROPPED, unless at least 168 h were observed without a failure: then 168 is correct anyway.
Minutes while the machine is DOWN (between failure_ts and repaired_ts) are dropped: nothing to predict.

Output: equipment_id, window_start, rul_hours, next_failure_ts, censored_kept (True = kept thanks to the cap)
Run:  python -m batch.labels.build_rul_labels
"""
import numpy as np
import pandas as pd

from batch import lake_io

GOLD = "data/lake/gold/history_machine_minute"
FAILURES = "data/lake/gold/labels/failures"
WORK_ORDERS = "data/lake/silver/work_orders"
RUL = "data/lake/gold/labels/rul"
CAP_H = 168


HOUR_NS = 3_600 * 10**9


def _ns(series):
    """Timestamps -> int64 nanoseconds since 1970 (UTC). Plain numbers: fast and no time-zone surprises."""
    return pd.to_datetime(series, utc=True).astype("datetime64[ns, UTC]").astype("int64").to_numpy()


def rul_for_machine(minutes, failures, preventive_done, data_end, cap_h=CAP_H):
    """ONE machine. minutes: its window_starts. failures: its rows of labels.failures.
    preventive_done: completion times of its PM02 orders. data_end: end of the history. Pure pandas/numpy."""
    t = np.sort(_ns(minutes))
    f = failures.sort_values("failure_ts")
    F, R = _ns(f.failure_ts), _ns(f.repaired_ts)
    P = np.sort(_ns(preventive_done))
    end = _ns(pd.Series([data_end]))[0]

    nxt = np.searchsorted(F, t, side="right")                 # index of the next failure after t
    has_next = nxt < len(F)
    next_f = np.where(has_next, F[np.minimum(nxt, len(F) - 1)] if len(F) else 0, 0)
    prev = nxt - 1                                            # the last failure at or before t
    down = (prev >= 0) & (t < (R[np.maximum(prev, 0)] if len(R) else t))   # broken, waiting for repair

    horizon = np.where(has_next, next_f, end)                 # where our knowledge stops
    i = np.searchsorted(P, t, side="right")
    pm_next = np.where(i < len(P), P[np.minimum(i, len(P) - 1)] if len(P) else 0, np.iinfo(np.int64).max)
    pm_before = pm_next < horizon                             # part replaced before it failed
    censored = pm_before | ~has_next
    observed_h = (np.minimum(pm_next, horizon) - t) / HOUR_NS  # hours we SAW without a failure
    rul_raw = np.where(has_next, (next_f - t) / HOUR_NS, np.nan)

    keep = ~down & (~censored | (observed_h >= cap_h))
    rul = np.where(censored, cap_h, np.minimum(rul_raw, cap_h))
    out = pd.DataFrame({
        "window_start": pd.to_datetime(t, utc=True),
        "rul_hours": rul,
        "next_failure_ts": pd.to_datetime(np.where(has_next, next_f, 0), utc=True).where(has_next),
        "censored_kept": censored,
        "rul_raw_hours": rul_raw,
    })
    return out[keep].reset_index(drop=True)


def build(gold_path=GOLD):
    failures = lake_io.read(FAILURES)
    wo = lake_io.read(WORK_ORDERS)
    machines = sorted(lake_io.read(gold_path, columns=["equipment_id"]).equipment_id.unique())
    out, total = [], 0
    for eq in machines:
        minutes = lake_io.read(gold_path, columns=["window_start"], filters=[("equipment_id", "=", eq)]).window_start
        total += len(minutes)
        r = rul_for_machine(minutes, failures[failures.equipment_id == eq],
                            wo[(wo.equipment_id == eq) & wo.is_preventive].completed_ts,
                            minutes.max() + pd.Timedelta(minutes=1))
        out.append(r.assign(equipment_id=eq))
    return pd.concat(out, ignore_index=True), total


if __name__ == "__main__":
    rul, total = build()
    lake_io.overwrite(RUL, rul.drop(columns=["rul_raw_hours"]), partition_by=["equipment_id"])
    print(f"machine-minutes {total:,} | labelled {len(rul):,} ({len(rul) / total:.1%})"
          f" | kept thanks to the cap {int(rul.censored_kept.sum()):,}"
          f" | RUL < 24 h {int((rul.rul_hours < 24).sum()):,} | = 168 h (capped) {int((rul.rul_hours >= 168).sum()):,}")
