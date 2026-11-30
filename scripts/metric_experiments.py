"""Lesson 9.1-9.2 experiments: WHY these metrics and this threshold (pump, ~1 minute).

X17  the same useless model ("always healthy") under accuracy, ROC-AUC and PR-AUC
X33  the same LSTM predictions under MAE, RMSE, MAPE, R^2 and the NASA score
X19  the AE threshold sweep (p95 ... p99.5) x false-alarm cost (5 / 10 / 20 / 50) from evaluation.json
"""
import json
from pathlib import Path

import numpy as np
import tensorflow as tf
from sklearn.metrics import accuracy_score, average_precision_score, r2_score, roc_auc_score

from ml.data.datasets import family_dataset
from ml.evaluation.evaluate import latest
from ml.evaluation.metrics import rul_metrics
from ml.features.scaling import Scaler
from ml.models.lstm import predict_rul

rows, w, feats = family_dataset("pump", stride=5)
test = rows[rows.split == "test"]
y = (test.rul_hours < 24).to_numpy()
rng = np.random.default_rng(0)
print(f"X17: 'always healthy' model on the pump test period ({y.mean():.1%} of minutes are < 24 h before failure)")
always = np.zeros(len(y))
noisy = rng.random(len(y)) * 0.01                        # tiny random scores so the curves are defined
print(f"  accuracy {accuracy_score(y, always > 0.5):.3f}   <- looks excellent, catches nothing")
print(f"  ROC-AUC  {roc_auc_score(y, noisy):.3f}   <- correctly says 'random'")
print(f"  PR-AUC   {average_precision_score(y, noisy):.3f}   <- equals the share of positives: no skill at all")
print("  -> accuracy is useless for rare events; PR-AUC's floor is the positive rate, so it shows real skill.")

path = latest("pump", "lstm")
meta = json.loads((path / "meta.json").read_text())
sc = Scaler.load(path / "scaler.json")
X = (w["X"] - np.array(sc.center, "float32")) / np.array(sc.scale, "float32")
te = w["split"] == "test"
model = tf.keras.models.load_model(path / "model.keras", compile=False)
yt = w["y"][te]
pred = predict_rul(model, X[te]) if meta.get("outputs") != "p10,p50,p90" else None
if pred is not None:
    m = rul_metrics(yt, pred)
    mape = np.mean(np.abs(pred - yt) / np.maximum(yt, 1)) * 100
    print(f"\nX33: one set of pump LSTM predictions, five metrics")
    print(f"  MAE  {m['mae']:6.1f} h   average miss, in hours: the one a planner understands")
    print(f"  RMSE {m['rmse']:6.1f} h   RMSE/MAE = {m['rmse'] / m['mae']:.2f}: a few large misses exist")
    print(f"  MAPE {mape:6.0f} %   explodes near failure (dividing by RUL close to 0): misleading exactly where it matters")
    print(f"  R2   {r2_score(yt, pred):6.3f}     'explains x% of variance': fine for a report, says nothing about late errors")
    print(f"  NASA {m['nasa']:6.1f}     asymmetric: late errors cost more; good for comparing models, hard to explain")
    print("  -> gate on MAE<=48h + late rate (business), report RMSE and NASA alongside.")

ev = json.loads((latest("pump", "ae") / "evaluation.json").read_text())
print("\nX19: AE threshold quantile vs cost (missed failure = 100, false alarm = 5 / 10 / 20 / 50)")
print(f"  {'quantile':>8s} {'detected':>9s} {'lead h':>7s} {'false alarms':>13s} " + " ".join(f"cost@{c:>2}" for c in (5, 10, 20, 50)))
for r in ev["threshold_sweep"]:
    print(f"  {r['quantile']:8.3f} {r['detected']:4d}/{r['failures']:<4d} {str(r['median_lead_h']):>7s} {r['false_alarm_episodes']:13d} "
          + " ".join(f"{r['cost'][str(c)] if str(c) in r['cost'] else r['cost'][c]:7d}" for c in (5, 10, 20, 50)))
print(f"  cost-optimal quantile per false-alarm cost: {ev['cost_optimal_quantile']}")
