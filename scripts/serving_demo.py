"""Lessons 11.1-11.3 end to end: replay the TEST period of the fleet through the API, as the stream would.

For every scored minute (every 5th running minute) of every machine, oldest first:
  POST /v1/ingest  -> anomaly score, RUL (every 15 minutes, from the last 60 minutes), rule engine, dispatch
A technician "visits" each HIGH/CRITICAL alert 8 hours later and answers through POST /v1/alerts/{id}/feedback:
  confirmed if the machine really failed within 7 days (-> hold: no repeat alerts while the work order is open),
  else no_fault_found (-> 24 h cooldown for that rule). When the machine is repaired (its failure's repaired_ts),
  SAP closes the work order: feedback "repaired" releases the hold. Minutes between a failure and its repair
  are sent with in_planned_maintenance = true (a work order is in progress): no model alerts then.
At the end: alerts by family / rule / severity, what dedup and cooldown saved, precision from the feedback,
messages in data/outbox/, and prediction events written to the lake for Module 5's outcome job.

Uses FastAPI's TestClient: real HTTP requests and responses, without starting a server.
Run:  python -m scripts.serving_demo            (all families, ~5-15 min)
      python -m scripts.serving_demo pump       (one family, ~1-3 min)
"""
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from batch import lake_io
from ml.data.datasets import family_dataset
from ml.evaluation.evaluate import FAILURES
from schemas.raw_contract import FAMILY_CHANNELS

RUL_EVERY = 3                                     # every 3rd scored row = every 15 minutes
VISIT_AFTER = pd.Timedelta(hours=8)
families = sys.argv[1:] or list(FAMILY_CHANNELS)
shutil.rmtree("data/outbox", ignore_errors=True)
shutil.rmtree("data/lake/gold/prediction_events", ignore_errors=True)

from serving import app as api                                         # noqa: E402  (after the clean-up)

failures = lake_io.read(FAILURES)
with TestClient(api.app) as client:
    print("models:")
    for fam, m in client.get("/models").json()["families"].items():
        if fam in families:
            print(f"  {fam:20s} anomaly {m['anomaly']['kind']}:{m['anomaly']['version']} ({m['anomaly']['source']}) | "
                  f"rul {m['rul']['version'] + ' (' + m['rul']['source'] + ')' if m['rul'] else 'none -> anomaly-only'}")
    t0, n_req, visits, verdicts = time.perf_counter(), 0, [], Counter()
    for fam in families:
        rows, w, feats = family_dataset(fam, stride=5)
        test = rows[rows.split == "test"].sort_values("window_start")
        te = w["split"] == "test"
        seq = {}                                       # per machine: window end times (sorted) + windows
        for e in np.unique(w["equipment_id"][te]):
            m = te & (w["equipment_id"] == e)
            o = np.argsort(w["end_ts"][m])
            seq[e] = (w["end_ts"][m][o], w["X"][m][o])
        f_fail = failures[failures.equipment_id.isin(test.equipment_id.unique())]
        k = Counter()
        for r in test.itertuples(index=False):
            ts = r.window_start
            while visits and visits[0][0] <= ts:                       # technician visits that are due
                _, aid, eq, pt = visits.pop(0)
                if eq is None:                                         # a repair event
                    client.post(f"/v1/alerts/{aid}/feedback", json={"verdict": "repaired", "technician": "sap"})
                    continue
                hit = f_fail[(f_fail.equipment_id == eq) & (f_fail.failure_ts >= pt) & (f_fail.failure_ts <= pt + pd.Timedelta(days=7))]
                v = "confirmed" if len(hit) else "no_fault_found"
                client.post(f"/v1/alerts/{aid}/feedback", json={"verdict": v, "technician": "tech-07"})
                verdicts[v] += 1
                if len(hit):                                           # SAP closes the order after the repair
                    visits.append((hit.repaired_ts.min(), aid, None, pt))
                    visits.sort(key=lambda v: v[0])
            fm = f_fail[f_fail.equipment_id == r.equipment_id]     # broken / under repair right now? (SAP knows)
            in_repair = bool(((fm.failure_ts <= ts) & (fm.repaired_ts >= ts)).any())
            body = {"equipment_id": r.equipment_id, "ts": ts.isoformat(), "in_planned_maintenance": in_repair,
                    "features": {f: float(getattr(r, f)) for f in feats}}
            k[r.equipment_id] += 1
            x = None
            if r.equipment_id in seq and k[r.equipment_id] % RUL_EVERY == 0:
                ends, X = seq[r.equipment_id]                  # the newest 60-minute window ending <= now
                i = np.searchsorted(ends, ts.value, side="right") - 1
                if i >= 0 and ts.value - ends[i] <= 10 * 60 * 10**9:
                    x = X[i]
            if x is not None:
                body["sequence"] = [dict(zip(feats, map(float, row))) for row in x]
            res = client.post("/v1/ingest", json=body).json()
            n_req += 1
            for a in res["new_alerts"]:
                if a["severity"] in ("HIGH", "CRITICAL"):
                    visits.append((ts + VISIT_AFTER, a["alert_id"], a["equipment_id"], ts))
            visits.sort(key=lambda v: v[0])
        print(f"  replayed {fam:20s} {len(test):6,d} minutes")
    secs = time.perf_counter() - t0
    alerts = pd.DataFrame(client.get("/v1/alerts", params={"status": None}).json() or
                          [a.to_dict() for a in api.ENGINE.alerts.values()])
    one = test.equipment_id.iloc[-1]
    status = client.get(f"/v1/machines/{one}/status").json()
    metrics = client.get("/metrics").text
    written = api.flush_events()

print(f"\n{n_req:,} ingest requests in {secs:.0f} s = {secs / n_req * 1000:.1f} ms each (score + RUL + rules + dispatch)")
st = api.ENGINE.stats
print(f"rule engine: evaluated {st['evaluated']:,} | new alerts {st['new']} | deduplicated {st['deduplicated']:,} | "
      f"suppressed {st['suppressed']} | quiet after 'no fault found' {st['cooled_down']:,} | held (work order open) {st['held_by_work_order']:,}")
if len(alerts):
    print("\nalerts by family and severity:")
    print(pd.crosstab(alerts.family, alerts.severity).to_string())
    print("\nalerts by rule:", dict(Counter(alerts.rule_id)))
hi = sum(verdicts.values())
if hi:
    print(f"\ntechnician feedback on HIGH/CRITICAL: {dict(verdicts)} -> precision {verdicts['confirmed'] / hi:.0%}")
print("\noutbox (dry run, exactly what would be sent):")
for f in sorted(Path("data/outbox").glob("*.jsonl")):
    print(f"  {f.name:24s} {sum(1 for _ in open(f)):5d} messages")
print(f"\nprediction events written to the lake: {written} -> python -m batch.labels.build_prediction_outcomes")
print(f"\nGET /v1/machines/{one}/status -> score {status['anomaly_score']}, RUL p10 {status['rul_p10']}, "
      f"open alerts {len(status['open_alerts'])}")
print("GET /metrics (first lines):\n  " + "\n  ".join(metrics.splitlines()[:4]))
