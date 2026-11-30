"""Lesson 3.9 (rewritten in 5.x with pandas): bring SAP work orders into the lake, once a day.

Input: an SAP export (one JSON per line). Default = the 60-day history from edge/simulator/history.py;
       pass another file to ingest today's export.  In a real plant: a daily extract from SAP PM.
  Bronze  data/lake/bronze/sap_work_orders   orders as exported + file name + ingest time
                                             merge on (wo_id, completed_ts): re-running adds nothing
  Silver  data/lake/silver/work_orders       typed timestamps + flags, upsert on wo_id
                                             (an order can be corrected in SAP later)
Flags (labels are built from them in Module 5; nothing is thrown away here):
  is_breakdown        order_type == PM01 (breakdown)
  is_preventive       order_type == PM02 (planned work before a failure -> censoring, 5.3)
  is_predictive       order_type == PM03 (created by OUR alerts, Module 11 -> prediction outcomes, 5.5)
  is_real_failure     close_code F01..F12
  is_inconclusive     close_code ADJ / CLN (adjusted / cleaned)
  is_duplicate_ticket wo_id ends with -DUP
  repair_minutes      completed_ts - malfunction_start
Small table -> pandas + deltalake instead of Spark (see batch/lake_io.py).

Run:  python -m batch.labels.sap_ingest [path/to/export.jsonl]
"""
import sys
from datetime import datetime, timezone

import pandas as pd

from batch import lake_io

SOURCE = "data/sap/history_work_orders.jsonl"
BRONZE = "data/lake/bronze/sap_work_orders"
SILVER = "data/lake/silver/work_orders"


def flag_work_orders(wo):
    """Pure function: Bronze rows -> Silver rows. Imported by the label jobs' tests."""
    wo = wo.copy()
    wo["malfunction_start"] = pd.to_datetime(wo["malfunction_start"], utc=True)
    wo["completed_ts"] = pd.to_datetime(wo["completed_ts"], utc=True)
    wo["is_breakdown"] = wo.order_type == "PM01"
    wo["is_preventive"] = wo.order_type == "PM02"
    wo["is_predictive"] = wo.order_type == "PM03"
    wo["is_real_failure"] = wo.close_code.fillna("").str.match(r"^F\d{2}$")
    wo["is_inconclusive"] = wo.close_code.isin(["ADJ", "CLN"])
    wo["is_duplicate_ticket"] = wo.wo_id.str.endswith("-DUP")
    wo["repair_minutes"] = ((wo.completed_ts - wo.malfunction_start).dt.total_seconds() / 60).round(1)
    return wo.drop(columns=["source_file", "ingest_ts"], errors="ignore")


def main(source):
    raw = pd.read_json(source, lines=True, dtype=False)
    raw["source_file"] = source
    raw["ingest_ts"] = datetime.now(timezone.utc).isoformat()
    lake_io.merge(BRONZE, raw.astype(str), ["wo_id", "completed_ts"])
    silver = flag_work_orders(lake_io.read(BRONZE))
    lake_io.merge(SILVER, silver, ["wo_id"], update=True)
    s = lake_io.read(SILVER)
    print(f"work orders {len(s)} | breakdowns {s.is_breakdown.sum()} | real failures {s.is_real_failure.sum()}"
          f" | preventive {s.is_preventive.sum()} | inconclusive {s.is_inconclusive.sum()}"
          f" | duplicate tickets {s.is_duplicate_ticket.sum()}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else SOURCE)
