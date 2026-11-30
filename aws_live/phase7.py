"""Phase 7 driver, run on the laptop: the business view (Athena views -> Power BI).
  python -m aws_live.phase7 upload    put the alerts of the Module 11 replay + their outcomes into the lake as Athena tables
  python -m aws_live.phase7 views     create the 5 views of sql/athena/ in Athena (database pdm_gold)
  python -m aws_live.phase7 show      row counts + the fleet KPIs, straight from Athena (what Power BI will import)
In a company the API writes every alert to the lake and the nightly outcome job adds the verdicts; here the alerts
come from your full-fleet replay (Module 11) because the cloud API only ran for one machine in Phase 5.
"""
import io
import sys
from pathlib import Path

import pandas as pd

from aws_live.common import session
from aws_live.lake_tables import run
from batch import lake_io

S = session()
ACCT = S.client("sts").get_caller_identity()["Account"]
LAKE = f"pdm-lake-{ACCT}"
s3 = S.client("s3")
TABLES = {"prediction_events": "data/lake/gold/prediction_events", "outcomes": "data/lake/gold/labels/outcomes"}
VIEWS = ["v_alerts", "v_alert_precision_weekly", "v_failure_detection", "v_maintenance_mix_monthly", "v_fleet_kpi"]


def athena_type(dtype):
    if "datetime" in str(dtype):
        return "timestamp"
    if "int" in str(dtype):
        return "bigint"
    if "float" in str(dtype):
        return "double"
    if "bool" in str(dtype):
        return "boolean"
    return "string"


def sql(q):
    rows, err = run(q)
    if err:
        raise SystemExit(f"Athena error: {err}")
    return rows


def upload():
    for table, local in TABLES.items():
        if not lake_io.exists(local):
            raise SystemExit(f"{local} missing: run  python -m scripts.serving_demo  and then  "
                             "python -m batch.labels.build_prediction_outcomes  first")
        df = lake_io.read(local)
        for c in df.columns:                                   # Athena wants timestamps without a time zone
            if isinstance(df[c].dtype, pd.DatetimeTZDtype):
                df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)
            elif athena_type(df[c].dtype) == "string":
                df[c] = df[c].astype("string")                 # an all-empty column must still be stored as text
        old = s3.list_objects_v2(Bucket=LAKE, Prefix=f"gold/{table}/").get("Contents", [])
        for o in old:                                          # overwrite: run it again = same result
            s3.delete_object(Bucket=LAKE, Key=o["Key"])
        buf = io.BytesIO()
        df.to_parquet(buf, index=False, coerce_timestamps="ms", allow_truncated_timestamps=True)
        s3.put_object(Bucket=LAKE, Key=f"gold/{table}/data.parquet", Body=buf.getvalue())
        cols = ", ".join(f"`{c}` {athena_type(t)}" for c, t in df.dtypes.items())
        sql(f"DROP TABLE IF EXISTS pdm_gold.{table}")
        sql(f"CREATE EXTERNAL TABLE pdm_gold.{table} ({cols}) STORED AS PARQUET LOCATION 's3://{LAKE}/gold/{table}/'")
        print(f"pdm_gold.{table:18s} {len(df):5d} rows -> s3://{LAKE}/gold/{table}/")


def views():
    for f in sorted(Path("sql/athena").glob("*.sql")):
        q = f.read_text().replace("\r\n", "\n")
        if "v_failure_detection" in f.name:
            # only judge failures inside the period the models watched (SAP also has newer failures, e.g. Phase 3's demo)
            q = q.replace("+ INTERVAL '7' DAY\nGROUP BY",
                          "+ INTERVAL '7' DAY\n  AND f.failure_ts <= (SELECT MAX(prediction_time) FROM pdm_gold.prediction_events) + INTERVAL '7' DAY"
                          "\nGROUP BY")
            assert "MAX(prediction_time)" in q, "03_v_failure_detection.sql differs from the guide's version"
        q = "\n".join(line for line in q.splitlines() if not line.strip().startswith("--"))
        sql(q)
        print("created", q.split("VIEW ")[1].split()[0])


def show():
    print("rows per view:")
    for v in VIEWS:
        print(f"  pdm_gold.{v:28s} {sql(f'SELECT count(*) FROM pdm_gold.{v}')[1][0]}")
    for title, q in [("fleet KPIs (the Power BI cards)",
                      "SELECT family, failures, detected, round(detection_rate, 2) AS detection_rate, "
                      "round(median_lead_h, 1) AS median_lead_h, alerts, round(precision, 2) AS precision, "
                      "round(alerts_per_failure, 1) AS alerts_per_failure FROM pdm_gold.v_fleet_kpi ORDER BY family"),
                     ("alert outcomes (HIGH + CRITICAL)",
                      "SELECT outcome, count(*) AS alerts FROM pdm_gold.v_alerts "
                      "WHERE severity IN ('HIGH','CRITICAL') GROUP BY 1 ORDER BY 2 DESC"),
                     ("maintenance mix per month",
                      "SELECT CAST(month AS date) AS month, sum(breakdowns) AS breakdowns, sum(preventive) AS preventive, "
                      "sum(predictive) AS predictive, round(sum(breakdown_repair_h), 1) AS breakdown_repair_h "
                      "FROM pdm_gold.v_maintenance_mix_monthly GROUP BY 1 ORDER BY 1")]:
        rows = sql(q)
        print(f"\n{title}:")
        for r in rows:
            print("  " + " | ".join(str(c) for c in r))


if __name__ == "__main__":
    {"upload": upload, "views": views, "show": show}[sys.argv[1]]()