"""Lesson 5.6: label QUALITY gate. Runs after the label jobs; if it fails, the DAG stops and nobody retrains
on broken labels. Each check is a reason a model could silently get worse:
  - no failures at all            -> the SAP extract failed (models would learn "nothing ever breaks")
  - RUL labels null / negative     -> a join or time-zone bug
  - RUL above the 168 h cap        -> the cap was not applied
  - censored share above 50 %      -> PM02 codes or the extract window are wrong
  - windows ending < 24 h before failure under 2 % -> almost no examples of the moment that matters
  - inconclusive (ADJ/CLN) share of breakdowns above 20 % -> close-code discipline problem, tell maintenance

Run:  python -m batch.quality.label_checks      (exit code 1 = failed, so Airflow marks the task red)
"""
import sys

from batch import lake_io

FAILURES = "data/lake/gold/labels/failures"
RUL = "data/lake/gold/labels/rul"
SEQUENCES = "data/lake/gold/labels/sequences"
WORK_ORDERS = "data/lake/silver/work_orders"


def run_checks():
    f, r = lake_io.read(FAILURES), lake_io.read(RUL, columns=["rul_hours", "censored_kept"])
    s, wo = lake_io.read(SEQUENCES, columns=["rul_hours"]), lake_io.read(WORK_ORDERS)
    breakdowns = wo[wo.is_breakdown]
    checks = {
        "failures exist": len(f) > 0,
        "RUL never null or negative": bool(r.rul_hours.notna().all() and (r.rul_hours >= 0).all()),
        "RUL capped at 168 h": bool(r.rul_hours.max() <= 168),
        "censored share <= 50%": r.censored_kept.mean() <= 0.5,
        "near-failure windows >= 2%": (s.rul_hours < 24).mean() >= 0.02,
        "inconclusive breakdowns <= 20%": breakdowns.is_inconclusive.mean() <= 0.20,
    }
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    return all(checks.values())


if __name__ == "__main__":
    sys.exit(0 if run_checks() else 1)
