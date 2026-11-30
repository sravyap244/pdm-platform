"""Lesson 5.5: labels.outcomes = was each ALERT right? This is how the business measures the models.

For every HIGH/CRITICAL alert (Module 11 writes them to data/lake/gold/prediction_events):
  TRUE          a work order was created and closed with a defect/failure code (D*, F*),
                OR nobody created one but a real failure happened within 7 days (a missed chance)
  FALSE         the work order was closed "no fault found" (NFF),
                or no work order and no failure within 7 days of the alert
  INCONCLUSIVE  closed as "adjusted" / "cleaned" (ADJ, CLN): can't tell -> left out of precision
  PENDING       the work order is still open, or the alert is less than 7 days old
Precision = TRUE / (TRUE + FALSE). Technicians' close codes are the only ground truth we have, which is
why codes like ADJ are a data-quality problem for the whole ML system.

Run:  python -m batch.labels.build_prediction_outcomes          (after Module 11 creates alerts)
      python -m batch.labels.build_prediction_outcomes --demo   (made-up alerts, to see every outcome)
"""
import sys

import pandas as pd

from batch import lake_io

EVENTS = "data/lake/gold/prediction_events"
WORK_ORDERS = "data/lake/silver/work_orders"
FAILURES = "data/lake/gold/labels/failures"
OUTCOMES = "data/lake/gold/labels/outcomes"
WINDOW = pd.Timedelta(days=7)


def outcomes(alerts, work_orders, failures, now):
    a = alerts.merge(work_orders[["wo_id", "completed_ts", "close_code"]], how="left",
                     left_on="work_order_id", right_on="wo_id")

    def failed_within(row):
        f = failures[(failures.equipment_id == row.equipment_id) &
                     (failures.failure_ts >= row.prediction_time) &
                     (failures.failure_ts <= row.prediction_time + WINDOW)]
        return len(f) > 0

    def decide(row):
        code = row.close_code if isinstance(row.close_code, str) else ""
        if isinstance(row.work_order_id, str) and row.work_order_id:
            if pd.isna(row.wo_id) or pd.isna(row.completed_ts):
                return "PENDING"
            if code[:1] in ("D", "F"):
                return "TRUE"
            if code == "NFF":
                return "FALSE"
            if code in ("ADJ", "CLN"):
                return "INCONCLUSIVE"
            return "PENDING"
        if failed_within(row):
            return "TRUE"
        return "FALSE" if now - row.prediction_time > WINDOW else "PENDING"

    a["outcome"] = a.apply(decide, axis=1)
    return a[["alert_id", "equipment_id", "prediction_time", "severity", "work_order_id", "close_code", "outcome"]]


def demo():
    t = pd.Timestamp("2026-02-01", tz="UTC")
    fails = lake_io.read(FAILURES)
    f = fails.iloc[0]
    alerts = pd.DataFrame([
        ("A1", "pump_007", t, "HIGH", "WO-X1"), ("A2", "pump_007", t, "HIGH", "WO-X2"),
        ("A3", "pump_007", t, "CRITICAL", "WO-X3"), ("A4", "pump_007", t, "HIGH", "WO-X4"),
        ("A5", f.equipment_id, f.failure_ts - pd.Timedelta(days=2), "HIGH", None),
        ("A6", "motor_016", t - pd.Timedelta(days=20), "HIGH", None),
        ("A7", "motor_016", pd.Timestamp("2026-03-01", tz="UTC"), "HIGH", None)],
        columns=["alert_id", "equipment_id", "prediction_time", "severity", "work_order_id"])
    wo = pd.DataFrame([
        ("WO-X1", t + pd.Timedelta(hours=5), "F01"), ("WO-X2", t + pd.Timedelta(hours=3), "NFF"),
        ("WO-X3", t + pd.Timedelta(hours=2), "ADJ"), ("WO-X4", pd.NaT, None)],
        columns=["wo_id", "completed_ts", "close_code"])
    o = outcomes(alerts, wo, fails, now=pd.Timestamp("2026-03-03", tz="UTC"))
    print(o.to_string(index=False))
    decided = o[o.outcome.isin(["TRUE", "FALSE"])]
    print(f"precision = TRUE / (TRUE + FALSE) = {(decided.outcome == 'TRUE').mean():.2f}")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    elif not lake_io.exists(EVENTS):
        print("no prediction_events yet (they arrive with Module 11). Try --demo.")
    else:
        o = outcomes(lake_io.read(EVENTS).query("severity in ['HIGH', 'CRITICAL']"), lake_io.read(WORK_ORDERS),
                     lake_io.read(FAILURES), pd.Timestamp.now(tz="UTC"))
        o = o.astype({"work_order_id": "string", "close_code": "string"})     # all-empty columns need a type
        lake_io.overwrite(OUTCOMES, o)
        print(o.outcome.value_counts().to_string())
