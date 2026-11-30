"""Phase 3 driver, run on the laptop:
  python -m aws_live.phase3 history     upload the 60-day SAP history (data/sap/history_work_orders.jsonl) = first SAP extract
  python -m aws_live.phase3 demo        mock SAP: open a breakdown order, close it, export it (what happens every night)
  python -m aws_live.phase3 labels      run the Glue label job now and wait for it (normally 23:00 UTC by itself)
  python -m aws_live.phase3 query       Athena: row counts + failures per machine + RUL just before a failure
"""
import json
import sys
import time

from aws_live.common import session
from aws_live.lake_tables import run

S = session()
ACCT = S.client("sts").get_caller_identity()["Account"]
LAKE = f"pdm-lake-{ACCT}"


def sap(payload):
    r = S.client("lambda").invoke(FunctionName="pdm-sap-mock", Payload=json.dumps(payload).encode())
    out = json.loads(r["Payload"].read())
    if "FunctionError" in r:
        raise SystemExit(f"Lambda error: {out}")
    return out


def history():
    S.client("s3").upload_file("data/sap/history_work_orders.jsonl", LAKE, "sap/exports/dt=history/export.jsonl")
    print(f"uploaded -> s3://{LAKE}/sap/exports/dt=history/export.jsonl")


def demo():
    wo = sap({"action": "create", "equipment_id": "conveyor_001", "order_type": "PM01",
              "description": "belt slipping, loud noise"})
    print("SAP created :", wo["wo_id"], wo["status"], wo["malfunction_start"])
    wo = sap({"action": "close", "wo_id": wo["wo_id"], "close_code": "F04", "root_cause": "belt slip"})
    print("SAP closed  :", wo["wo_id"], wo["status"], wo["completed_ts"], wo["close_code"])
    print("SAP export  :", sap({"action": "export"}))
    print("orders in mock SAP:", len(sap({"action": "list"})["orders"]))


def labels():
    glue = S.client("glue")
    rid = glue.start_job_run(JobName="pdm-labels")["JobRunId"]
    print("Glue run", rid, "(about 1-3 minutes)")
    while True:
        jr = glue.get_job_run(JobName="pdm-labels", RunId=rid)["JobRun"]
        print("  ", jr["JobRunState"])
        if jr["JobRunState"] in ("SUCCEEDED", "FAILED", "STOPPED", "TIMEOUT", "ERROR"):
            break
        time.sleep(20)
    if jr["JobRunState"] != "SUCCEEDED":
        print(jr.get("ErrorMessage", ""), "\nLogs: CloudWatch -> Log groups -> /aws-glue/python-jobs/error, stream", rid)


def query():
    for t in ["pdm_bronze.sap_work_orders", "pdm_silver.work_orders", "pdm_gold.failures", "pdm_gold.rul_labels"]:
        rows, err = run(f"SELECT count(*) FROM {t}")
        print(f"{t:28s} {rows[1][0] if rows else 'error: ' + err[:120]}")
    rows, _ = run("SELECT equipment_id, count(*) AS failures, round(avg(date_diff('minute', failure_ts, repaired_ts)), 0) "
                  "AS avg_repair_min FROM pdm_gold.failures GROUP BY 1 ORDER BY 2 DESC")
    print("\nfailures per machine:")
    for r in rows or []:
        print("  " + " | ".join(str(c) for c in r))
    rows, _ = run("SELECT window_start, rul_hours, fail_24h FROM pdm_gold.rul_labels WHERE equipment_id = 'conveyor_001' "
                  "AND rul_hours < 25 AND minute(window_start) = 0 ORDER BY window_start LIMIT 8")
    print("\nconveyor_001, hourly, the day before its first failure:")
    for r in rows or []:
        print("  " + " | ".join(str(c) for c in r))


if __name__ == "__main__":
    {"history": history, "demo": demo, "labels": labels, "query": query}[sys.argv[1]]()