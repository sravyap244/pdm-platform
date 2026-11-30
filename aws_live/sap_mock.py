"""Phase 3: a MOCK SAP PM system as an AWS Lambda. Each work order is one JSON file in S3.
  {"action": "create", "equipment_id": "pump_001", "order_type": "PM01", "plant_id": "chennai"}   open an order
  {"action": "close", "wo_id": "...", "close_code": "F04", "root_cause": "belt slip"}             technician closes it
  {"action": "list"}                                                                                open + closed orders
  {"action": "export"}   nightly (EventBridge 22:30 UTC): closed orders not yet exported -> sap/exports/dt=<day>/
Same fields as the 60-day history file, so the label job treats history and new orders the same way.
Phase 5 will call "create" with order_type PM03 when our model raises an alert.
"""
import json
import os
from datetime import datetime, timezone

import boto3

s3 = boto3.client("s3")
BUCKET = os.environ["LAKE_BUCKET"]
ORDERS = "sap/orders/"


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _get(wo_id):
    return json.loads(s3.get_object(Bucket=BUCKET, Key=f"{ORDERS}{wo_id}.json")["Body"].read())


def _put(wo):
    s3.put_object(Bucket=BUCKET, Key=f"{ORDERS}{wo['wo_id']}.json", Body=json.dumps(wo).encode())


def _all():
    out = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=ORDERS):
        for o in page.get("Contents", []):
            out.append(json.loads(s3.get_object(Bucket=BUCKET, Key=o["Key"])["Body"].read()))
    return out


def create(e):
    eq = e["equipment_id"]
    wo = {"wo_id": f"WO-{eq}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}", "equipment_id": eq,
          "plant_id": e.get("plant_id", "chennai"), "order_type": e.get("order_type", "PM01"),
          "malfunction_start": e.get("malfunction_start", _now()), "completed_ts": None,
          "close_code": None, "root_cause": None, "description": e.get("description", ""),
          "status": "OPEN", "exported": False}
    _put(wo)
    return wo


def close(e):
    wo = _get(e["wo_id"])
    wo.update(completed_ts=e.get("completed_ts", _now()), close_code=e.get("close_code", "F01"),
              root_cause=e.get("root_cause", ""), status="CLOSED")
    _put(wo)
    return wo


def export(_e):
    todo = [w for w in _all() if w["status"] == "CLOSED" and not w.get("exported")]
    if not todo:
        return {"exported": 0}
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    key = f"sap/exports/dt={day}/export-{datetime.now(timezone.utc).strftime('%H%M%S')}.jsonl"
    cols = ["wo_id", "equipment_id", "plant_id", "order_type", "malfunction_start", "completed_ts",
            "close_code", "root_cause"]
    s3.put_object(Bucket=BUCKET, Key=key, Body="\n".join(json.dumps({c: w[c] for c in cols}) for w in todo).encode())
    for w in todo:
        w["exported"] = True
        _put(w)
    return {"exported": len(todo), "file": f"s3://{BUCKET}/{key}"}


def handler(event, _context):
    action = event.get("action", "list")
    if action == "create":
        return create(event)
    if action == "close":
        return close(event)
    if action == "export":
        return export(event)
    if action == "list":
        return {"orders": sorted(_all(), key=lambda w: w["malfunction_start"])}
    return {"error": f"unknown action {action}"}