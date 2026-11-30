"""Phase 6a driver (laptop): nightly drift check on AWS -> CloudWatch metrics -> alarm -> e-mail.
  python -m aws_live.phase6 prepare        reference profiles + calibrated limits (training period) and the last
                                           7 days of Gold minutes -> S3 (run once, BEFORE 'drift')
  python -m aws_live.phase6 drift          run the Glue drift job now and print the result (normally 23:30 UTC)
  python -m aws_live.phase6 inject         simulate a recalibrated pump temperature sensor (+5 %) in the current week
  python -m aws_live.phase6 restore        put the real current week back
  python -m aws_live.phase6 alarms         state of the 6 drift alarms
"""
import io
import json
import sys
import time

import pandas as pd

from aws_live.common import session

S = session()
ACCT = S.client("sts").get_caller_identity()["Account"]
LAKE, ART = f"pdm-lake-{ACCT}", f"pdm-artifacts-{ACCT}"
FAMILIES = ["pump", "conveyor", "motor", "cnc_machine", "press_machine", "robotic_welding_arm"]
s3 = S.client("s3")


def _put_parquet(df, key):
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    s3.put_object(Bucket=LAKE, Key=key, Body=buf.getvalue())


def _get_parquet(key):
    return pd.read_parquet(io.BytesIO(s3.get_object(Bucket=LAKE, Key=key)["Body"].read()))


def prepare():
    """Same split as ml/monitoring/drift.check_family: reference = training period, current = last 7 days."""
    from ml.data.datasets import family_dataset
    from ml.features.build import build_family_table
    from ml.monitoring.drift import build_reference, calibrate
    for fam in FAMILIES:
        rows, _, feats = family_dataset(fam)
        train_end = rows[rows.split == "train"].window_start.max()
        live, _ = build_family_table(fam, every=5)                     # every running minute
        ref_rows = live[live.window_start <= train_end]
        cur = live[live.window_start > live.window_start.max() - pd.Timedelta(days=7)]
        prof = build_reference(ref_rows, feats)
        for p in prof.values():
            p.pop("sample", None)                                      # KS sample not needed on AWS
        limits = calibrate(build_reference(ref_rows, feats), ref_rows, feats)
        s3.put_object(Bucket=ART, Key=f"drift/reference/{fam}.json",
                      Body=json.dumps({"family": fam, "features": feats, "profile": prof, "limits": limits,
                                       "reference_end": str(train_end)}).encode())
        _put_parquet(cur[["equipment_id", "window_start"] + feats].reset_index(drop=True),
                     f"gold/drift_current/{fam}.parquet")
        print(f"{fam:20s} reference {len(ref_rows):,} minutes (to {train_end:%d %b}) | current week {len(cur):,} minutes | "
              f"{len(feats)} features, limits {min(limits.values()):.2f}-{max(limits.values()):.2f}")


def drift():
    glue = S.client("glue")
    rid = glue.start_job_run(JobName="pdm-drift")["JobRunId"]
    print("Glue run", rid, "(1-2 minutes)")
    while True:
        jr = glue.get_job_run(JobName="pdm-drift", RunId=rid)["JobRun"]
        if jr["JobRunState"] in ("SUCCEEDED", "FAILED", "STOPPED", "TIMEOUT", "ERROR"):
            break
        print("  ", jr["JobRunState"])
        time.sleep(20)
    print("  ", jr["JobRunState"], jr.get("ErrorMessage", ""))
    day = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
    print(f"\n{'family':20s} {'level':6s} {'max PSI':>8s}  worst feature            over its limit")
    for fam in FAMILIES:
        r = json.loads(s3.get_object(Bucket=LAKE, Key=f"gold/drift_reports/dt={day}/{fam}.json")["Body"].read())
        print(f"{fam:20s} {r['level']:6s} {r['max_psi']:8.3f}  {r['worst_feature']:24s} "
              f"{', '.join(r['features_over_limit']) or '-'}")
    print("\nAlarm = any feature above its calibrated limit. CloudWatch -> Alarms shows ALARM within ~5 min, then an e-mail.")


def inject():
    key = "gold/drift_current/pump.parquet"
    cur = _get_parquet(key)
    s3.copy_object(Bucket=LAKE, Key=key + ".orig", CopySource={"Bucket": LAKE, "Key": key})
    cols = [c for c in cur.columns if c.startswith("temperature_") and not c.endswith("_z")]
    cur[cols] = cur[cols] * 1.05
    _put_parquet(cur, key)
    print(f"pump current week: {', '.join(cols)} x 1.05 (a recalibrated sensor reads 5 % high). Now run: drift")


def restore():
    key = "gold/drift_current/pump.parquet"
    s3.copy_object(Bucket=LAKE, Key=key, CopySource={"Bucket": LAKE, "Key": key + ".orig"})
    print("pump current week restored. Run drift again: the alarm goes back to OK")


def alarms():
    for a in S.client("cloudwatch").describe_alarms(AlarmNamePrefix="pdm-drift-")["MetricAlarms"]:
        print(f"{a['AlarmName']:32s} {a['StateValue']:18s} {a['StateUpdatedTimestamp']:%d %b %H:%M}  {a['StateReason'][:80]}")


if __name__ == "__main__":
    {"prepare": prepare, "drift": drift, "inject": inject, "restore": restore, "alarms": alarms}[sys.argv[1]]()