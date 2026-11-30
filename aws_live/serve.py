"""Phase 5: start the Module 11 API (serving/app.py) inside the ECS container, unchanged, with three AWS add-ons:
  1) robust-z baselines are read from models/<family>/robust_z.json (made on the laptop by phase5 prepare),
     because the container has no data/ folder to fit them from
  2) registry paths written on Windows (models\\pump\\ae\\...) are read as models/pump/ae/... on Linux
  3) PDM_DISPATCH=live: every alert that goes to the 'eventbridge' channel is ALSO put on the EventBridge bus
     pdm-bus. Rules there fan it out: SAP PM03 work order (Lambda pdm-sap-mock), e-mail (SNS), log (CloudWatch).
     The outbox file is still written first, so a message id is never sent twice (idempotent, Lesson 11.3).
Run in the container:  python -m aws_live.serve        (locally too: python -m aws_live.serve, then /docs)
"""
import json
import os
from pathlib import Path

import numpy as np
import uvicorn

from alerts import dispatch
from ml.registry import registry
from serving import model_store


def robust_z_from_file(family, contract):
    d = json.loads((Path("models") / family / "robust_z.json").read_text())
    return model_store.Loaded(family, "robust_z", "baseline", "baseline", None, np.array(d["median"], "float32"),
                              np.array(d["mad"], "float32"), float(d["threshold"]))


_champion_path = registry.champion_path


def champion_path_posix(family, kind):
    p = _champion_path(family, kind)
    return None if p is None else Path(str(p).replace("\\", "/"))


_send = dispatch.Dispatcher.send
_events = None


def send_live(self, alert, channels):
    global _events
    sent = _send(self, alert, channels)                  # outbox first: decides what is new
    if "eventbridge" in sent and os.environ.get("PDM_DISPATCH") == "live":
        if _events is None:
            import boto3
            _events = boto3.client("events")
        entry = dispatch.eventbridge(alert.to_dict())
        entry["EventBusName"] = os.environ.get("PDM_EVENT_BUS", "pdm-bus")
        r = _events.put_events(Entries=[entry])
        ok = r.get("FailedEntryCount", 0) == 0
        print(f"alert {alert.severity:8s} {alert.equipment_id} {alert.rule_id} -> EventBridge "
              f"{'ok' if ok else 'FAILED ' + str(r['Entries'])}", flush=True)
    return sent


model_store._robust_z = robust_z_from_file
registry.champion_path = champion_path_posix
dispatch.Dispatcher.send = send_live

if __name__ == "__main__":
    from serving.app import app
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))