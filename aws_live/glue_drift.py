"""Phase 6: AWS Glue (Python shell) job = the nightly DRIFT check (Lesson 10.5 / X43), one run for all families.
  reference  s3://<artifacts>/drift/reference/<family>.json  profile of the TRAINING period (bin edges + shares) and
             the calibrated per-feature limits, made on the laptop by  python -m aws_live.phase6 prepare
  current    s3://<lake>/gold/drift_current/<family>.parquet  the last 7 days of Gold minutes (running minutes)
For each feature: PSI = sum((cur - ref) * ln(cur / ref)) over the reference's 10 quantile bins.
Published to CloudWatch, namespace PdM/Drift, dimension Family:
  MaxPSI             the worst feature's PSI (dashboard line at the textbook 0.15)
  FeaturesOverLimit  how many features are above THEIR calibrated limit (max(0.25, 1.5 x worst healthy week))
                     -> the alarm. A raw 0.15 line would false-alarm on some families every week (X43).
Report: s3://<lake>/gold/drift_reports/dt=<day>/<family>.json
"""
import io
import json
import sys
from datetime import datetime, timezone

import boto3
import numpy as np
import pandas as pd

EPS = 1e-4
FAMILIES = ["pump", "conveyor", "motor", "cnc_machine", "press_machine", "robotic_welding_arm"]


def arg(name, default=None):
    flag = f"--{name}"
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default


LAKE, ART = arg("lake_bucket"), arg("artifacts_bucket")
s3, cw = boto3.client("s3"), boto3.client("cloudwatch")


def psi(prof, cur):
    cur = cur[~np.isnan(cur)]
    inner = np.array(prof["inner_edges"])
    c = np.bincount(np.searchsorted(inner, cur, side="right"), minlength=len(inner) + 1) / max(len(cur), 1)
    r = np.clip(np.array(prof["shares"]), EPS, None)
    c = np.clip(c, EPS, None)
    return float(np.sum((c - r) * np.log(c / r)))


def check(family, day):
    ref = json.loads(s3.get_object(Bucket=ART, Key=f"drift/reference/{family}.json")["Body"].read())
    cur = pd.read_parquet(io.BytesIO(s3.get_object(Bucket=LAKE, Key=f"gold/drift_current/{family}.parquet")["Body"].read()))
    rows = []
    for f in ref["features"]:
        p = round(psi(ref["profile"][f], cur[f].to_numpy(float)), 3)
        lim = ref["limits"][f]
        rows.append({"feature": f, "psi": p, "limit": lim,
                     "status": "act" if p > lim else "watch" if p > lim / 2 else "ok"})
    rows.sort(key=lambda r: -r["psi"])
    over = [r["feature"] for r in rows if r["status"] == "act"]
    report = {"family": family, "day": day, "rows": int(len(cur)),
              "window": [str(cur.window_start.min()), str(cur.window_start.max())],
              "max_psi": rows[0]["psi"], "worst_feature": rows[0]["feature"], "features_over_limit": over,
              "level": "act" if over else "watch" if any(r["status"] == "watch" for r in rows) else "ok",
              "features": rows}
    s3.put_object(Bucket=LAKE, Key=f"gold/drift_reports/dt={day}/{family}.json",
                  Body=json.dumps(report, indent=2).encode())
    cw.put_metric_data(Namespace="PdM/Drift", MetricData=[
        {"MetricName": "MaxPSI", "Dimensions": [{"Name": "Family", "Value": family}], "Value": report["max_psi"]},
        {"MetricName": "FeaturesOverLimit", "Dimensions": [{"Name": "Family", "Value": family}], "Value": len(over)}])
    return report


def main():
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    print(f"{'family':20s} {'level':6s} {'max PSI':>8s}  worst feature            over limit")
    for fam in FAMILIES:
        r = check(fam, day)
        print(f"{fam:20s} {r['level']:6s} {r['max_psi']:8.3f}  {r['worst_feature']:24s} {', '.join(r['features_over_limit']) or '-'}")
    print(f"reports: s3://{LAKE}/gold/drift_reports/dt={day}/  | metrics: CloudWatch PdM/Drift")


if __name__ == "__main__":
    main()