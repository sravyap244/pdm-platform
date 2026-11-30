"""Lesson 11.1 / X41 + X42: HOW and WHERE to serve the models (pump, ~1-2 minutes).

X41 serving MODE. The anomaly score of every minute is the same whichever way we serve; what changes is WHEN
    an alert can be raised and how many model runs it costs. We replay the pump test period:
      streaming   score each minute as it arrives (alert as soon as 3 rows are above the threshold)
      batch N     score everything every N minutes (alert at the first batch run after the episode starts)
      on request  score only when someone opens the dashboard: no proactive alerts at all
    -> median lead time before failure, failures detected, model runs per day (36 machines).
X42 model HOSTING. Measured here: the cost of each layer for one prediction
      in-process (Python function)  |  through FastAPI (HTTP request, validation, JSON)  |  TFLite (edge)
    plus the trade-offs of the AWS options (see the printed table).
Run:  python -m scripts.serving_experiments
"""
import json
import time

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from batch import lake_io
from ml.data.datasets import family_dataset
from ml.evaluation.evaluate import FAILURES
from ml.evaluation.events import HORIZON, alert_episodes
from serving.model_store import ModelStore

FAM = "pump"
store = ModelStore([FAM])
store.load()
rows, w, feats = family_dataset(FAM)
test = rows[rows.split == "test"].sort_values(["equipment_id", "window_start"]).copy()
test["score"], _, m = store.score_anomaly(FAM, test[feats].to_dict("records"))
fail = lake_io.read(FAILURES)
period = (test.window_start.min(), test.window_start.max())
fail = fail[fail.equipment_id.isin(test.equipment_id.unique()) & (fail.failure_ts >= period[0] + HORIZON) & (fail.failure_ts <= period[1])]
episodes = alert_episodes(test)                                   # when streaming would alert
print(f"X41: {FAM}, anomaly model {m.kind}:{m.version}, {len(fail)} failures in the test period\n")
print(f"  {'mode':12s} | detected | median lead (h) | model runs / day (36 machines)")
for name, every in (("streaming", 0), ("batch 15 min", 15), ("batch 1 h", 60), ("batch 6 h", 360), ("batch 24 h", 1440)):
    if every:
        step = pd.Timedelta(minutes=every)
        seen = episodes.alert_ts.dt.ceil(f"{every}min")           # first batch run after the episode starts
        runs = 36 * 1440 / every
    else:
        seen, runs = episodes.alert_ts, 36 * 1440 / 5
    a = episodes.assign(alert_ts=seen)
    leads = []
    for _, f in fail.iterrows():
        x = a[(a.equipment_id == f.equipment_id) & (a.alert_ts < f.failure_ts) & (a.alert_ts >= f.failure_ts - HORIZON)]
        if len(x):
            leads.append((f.failure_ts - x.alert_ts.min()).total_seconds() / 3600)
    print(f"  {name:12s} | {len(leads)}/{len(fail):<6d} | {np.median(leads) if leads else float('nan'):15.1f} | {runs:,.0f}")
print(f"  {'on request':12s} | 0/{len(fail):<6d} | {'-':>15s} | only when someone looks")
print("  -> this fleet degrades over DAYS, so even a 6-hour batch loses only hours of a ~3-day warning; the")
print("     fast failures (a seal blowing, a bearing seizing) are where minutes matter, and an alert that waits")
print("     for a nightly batch can arrive after the breakdown. Streaming costs more model runs, but each one is")
print("     ~0.5 ms on one CPU: cheap. Choice: STREAMING for anomaly (and the edge as backup), RUL every 15 min")
print("     (it moves slowly; 4x fewer runs), batch for backfills and reports, on-request for the dashboard.\n")

print("X42: where does one prediction's time go? (median of 300 calls, this laptop)")
feat = test[feats].iloc[0].to_dict()
seq = [dict(zip(feats, map(float, r))) for r in w["X"][0]]


def timeit(fn, n=300):
    fn()
    t = []
    for _ in range(n):
        s = time.perf_counter()
        fn()
        t.append((time.perf_counter() - s) * 1000)
    return float(np.median(t))


from serving import app as api                                   # noqa: E402

with TestClient(api.app) as client:
    rows_ = {
        "anomaly, in-process": timeit(lambda: store.score_anomaly(FAM, [feat])),
        "anomaly, HTTP (FastAPI)": timeit(lambda: client.post("/v1/score/anomaly", json={"equipment_id": "pump_007", "features": feat})),
        "RUL, in-process": timeit(lambda: store.predict_rul(FAM, [seq])),
        "RUL, HTTP (FastAPI)": timeit(lambda: client.post("/v1/predict/rul", json={"equipment_id": "pump_007", "minutes": seq})),
        "batch of 36 machines, HTTP": timeit(lambda: client.post("/v1/score/batch", json=[{"equipment_id": f"pump_{i:03d}", "features": feat} for i in range(36)]), 100),
    }
try:
    from edge.tflite.edge_scorer import EdgeScorer
    edge = EdgeScorer(f"data/edge_bundle/{FAM}")
    rows_["anomaly, TFLite (edge)"] = timeit(lambda: edge.score("pump_007", feat))
except Exception as e:                                           # bundle not built yet
    rows_["anomaly, TFLite (edge)"] = float("nan")
    print(f"  (edge bundle missing: run python -m edge.tflite.build_tflite {FAM} first)")
for k, v in rows_.items():
    print(f"  {k:28s} {v:7.2f} ms")
print("""
  Hosting options (AWS)            fits when                                   watch out for
  FastAPI container on ECS Fargate many small models + rules + state in one    you run the scaling / patching
                                   service; ms latency; steady traffic
  SageMaker real-time endpoint     big models, GPUs, per-model autoscaling,    one endpoint per model (12 here)
                                   built-in model monitor                      costs even when idle
  SageMaker serverless / Lambda    rare, spiky calls                           cold starts of seconds (TensorFlow)
  Greengrass + TFLite at the edge  no internet, sub-ms, data stays in plant    fleet deployment, old hardware
  -> Choice: ONE FastAPI container (all families, rules, dispatch) on ECS Fargate behind an ALB, 2 tasks
     for availability; the AE also at the edge as the offline backup. Our models are KBs and score in ~1 ms,
     so the HTTP layer costs more than the model: SageMaker endpoints only if a model ever needs a GPU.""")
