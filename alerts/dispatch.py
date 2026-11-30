"""Lesson 11.3: sending alerts where people work. Three channels, each with its real message format:

  eventbridge     every alert -> an EventBridge event (source "pdm.alerts", detail-type "MachineAlert").
                  Rules in AWS fan it out: Teams/Slack, the Power BI feed, the data lake (prediction_events).
  pagerduty       CRITICAL only -> PagerDuty Events API v2 "trigger", dedup_key = machine + rule, so a
                  repeat updates the same incident instead of paging the on-call engineer twice.
  sap_work_order  HIGH/CRITICAL -> a PM notification (type M2, malfunction report) for the equipment,
                  with the action text and priority; SAP PM / the planner turns it into a work order.
                  The work order id comes back and is stored on the alert: that is how Module 5's outcome
                  labels (was the alert right?) find the technician's close code later.

Locally nothing leaves the laptop: every message is appended to data/outbox/<channel>.jsonl exactly as it
would be sent (DRY RUN). On AWS, set PDM_DISPATCH=live and the same payloads go out with boto3 / requests.
Idempotent: a message id (alert_id + channel) is never written twice, so a retried request cannot page
twice or create two SAP notifications.
"""
import json
import os
from pathlib import Path

OUTBOX = Path(os.environ.get("PDM_OUTBOX", "data/outbox"))
PRIORITY = {"CRITICAL": "1", "HIGH": "2", "MEDIUM": "3", "LOW": "4"}       # SAP priority: 1 very high


def eventbridge(a):
    return {"Source": "pdm.alerts", "DetailType": "MachineAlert", "EventBusName": "pdm-bus",
            "Detail": json.dumps(a)}


def pagerduty(a):
    return {"routing_key": "${PAGERDUTY_ROUTING_KEY}", "event_action": "trigger",
            "dedup_key": f"{a['equipment_id']}:{a['rule_id']}",
            "payload": {"summary": f"{a['equipment_id']}: {a['action']}", "severity": "critical",
                        "source": a["equipment_id"], "component": a["family"],
                        "custom_details": {"alert_id": a["alert_id"], "rul_p10_h": a["rul_p10"],
                                           "anomaly_score": a["anomaly_score"], "models": a["model_versions"]}}}


def sap_work_order(a):
    return {"NotificationType": "M2", "Equipment": a["equipment_id"].upper(), "Priority": PRIORITY[a["severity"]],
            "ShortText": a["action"][:40], "LongText": f"{a['action']} | alert {a['alert_id']} | "
            f"RUL p10 {a['rul_p10']} h | anomaly {a['anomaly_score']} | models {a['model_versions']}",
            "ReportedBy": "PDM_SYSTEM", "ExternalReference": a["alert_id"]}


BUILD = {"eventbridge": eventbridge, "pagerduty": pagerduty, "sap_work_order": sap_work_order}


class Dispatcher:
    def __init__(self, outbox=None):
        self.outbox = Path(outbox or os.environ.get("PDM_OUTBOX", "data/outbox"))
        self.outbox.mkdir(parents=True, exist_ok=True)
        self.sent = set()
        for f in self.outbox.glob("*.jsonl"):                    # survive restarts: never resend
            self.sent |= {json.loads(l)["message_id"] for l in f.read_text().splitlines() if l}
        self.wo_counter = len([m for m in self.sent if m.endswith(":sap_work_order")])

    def send(self, alert, channels):
        a = alert.to_dict()
        out = []
        for ch in channels:
            mid = f"{a['alert_id']}:{ch}"
            if mid in self.sent:
                continue
            msg = {"message_id": mid, "channel": ch, "mode": os.environ.get("PDM_DISPATCH", "dry-run"), "body": BUILD[ch](a)}
            with open(self.outbox / f"{ch}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(msg, default=str) + "\n")
            self.sent.add(mid)
            if ch == "sap_work_order":                       # SAP answers with the notification number
                self.wo_counter += 1
                alert.work_order_id = f"WO-{10000000 + self.wo_counter}"
            out.append(ch)
        return out
