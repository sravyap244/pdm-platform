"""Lesson 5.2: labels.failures = ONE row per REAL failure (the truth every other label is built from).

From Silver work orders:
  keep    breakdown orders (PM01) closed with a real failure code (F01..F12)
  exclude ADJ/CLN ("adjusted", "cleaned"): the technician found nothing definite -> not a failure label
  merge   tickets for the same machine less than MERGE_HOURS apart = the same breakdown
          (two technicians, two shifts, one broken pump). New failure only if > 24 h after the previous one.
Output columns: equipment_id, failure_id, failure_ts (first ticket's malfunction_start), repaired_ts
(last completion), close_code, root_cause, n_tickets.

Run:  python -m batch.labels.build_failure_timeline
"""
import pandas as pd

from batch import lake_io

WORK_ORDERS = "data/lake/silver/work_orders"
FAILURES = "data/lake/gold/labels/failures"
MERGE_HOURS = 24          # experiment X31 (scripts/label_experiments.py)


def failure_timeline(wo, merge_hours=MERGE_HOURS):
    f = wo[wo.is_breakdown & wo.is_real_failure].sort_values(["equipment_id", "malfunction_start"]).copy()
    gap = f.groupby("equipment_id").malfunction_start.diff()
    f["new_event"] = gap.isna() | (gap > pd.Timedelta(hours=merge_hours))
    f["failure_id"] = f.groupby("equipment_id").new_event.cumsum().astype(int)
    out = (f.groupby(["equipment_id", "failure_id"])
             .agg(failure_ts=("malfunction_start", "min"), repaired_ts=("completed_ts", "max"),
                  close_code=("close_code", "first"), root_cause=("root_cause", "first"),
                  n_tickets=("wo_id", "count"))
             .reset_index())
    return out


if __name__ == "__main__":
    wo = lake_io.read(WORK_ORDERS)
    failures = failure_timeline(wo)
    lake_io.overwrite(FAILURES, failures)
    print(f"breakdown tickets {int(wo.is_breakdown.sum())} | excluded inconclusive {int((wo.is_breakdown & wo.is_inconclusive).sum())}"
          f" | real failures after merging {len(failures)} | machines with failures {failures.equipment_id.nunique()}")
    print(failures.head(5).to_string(index=False))
