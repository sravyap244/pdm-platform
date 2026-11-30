"""Lesson 9.3: evaluate.py = ONE script that scores a saved model the same way every time and writes the
result next to it (evaluation.json). The gates (9.4) and the registry (Module 10) read that file, never a
number someone copied from a notebook.

For an AutoEncoder folder:  row metrics (PR-AUC ...), event metrics at the saved threshold (detected failures,
  lead time, false alarms / machine-week), the cost sweep (9.2) and the cost-optimal threshold, per-machine
  false-alarm rates (one noisy machine can ruin trust in the whole system).
For an LSTM folder:  RUL metrics, error and BIAS by true-RUL bucket (where is it wrong, early or late?),
  per-machine MAE, and the XGBoost baseline stored by the training job.
Run:  python -m ml.evaluation.evaluate                 (latest model of every family and kind)
      python -m ml.evaluation.evaluate models/pump/lstm/20261125T205731
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import tensorflow as tf

from batch import lake_io
from ml.data.datasets import family_dataset, healthy_train_val
from ml.evaluation.events import alert_episodes, event_metrics
from ml.evaluation.metrics import anomaly_metrics, rul_metrics
from ml.evaluation.threshold import sweep
from ml.features.scaling import Scaler
from ml.models.autoencoder import reconstruction_error
from ml.models.lstm import predict_quantiles, predict_rul

FAILURES = "data/lake/gold/labels/failures"
PLANT_COST_FA = 10                     # this plant's false-alarm cost (relative to 100 for a missed failure)
BUCKETS = [0, 24, 48, 96, 168.01]


def latest(family, kind):
    d = sorted((Path("models") / family / kind).glob("*"))
    return d[-1] if d else None


def evaluate_ae(path, meta):
    rows, _, feats = family_dataset(meta["family"])
    _, val_h = healthy_train_val(rows, feats)
    test = rows[rows.split == "test"].copy()
    sc = Scaler.load(path / "scaler.json")
    model = tf.keras.models.load_model(path / "model.keras")
    val_err = reconstruction_error(model, sc.transform(val_h))
    test["err"] = reconstruction_error(model, sc.transform(test))
    test["score"] = test.err / meta["threshold"]
    failures = lake_io.read(FAILURES)
    failures = failures[failures.equipment_id.isin(test.equipment_id.unique())]
    period = (test.window_start.min(), test.window_start.max())
    n = test.equipment_id.nunique()
    alerts = alert_episodes(test)
    sweep_rows, best = sweep(val_err, test, failures, period, n)
    healthy = test[test.rul_hours >= 168]
    per_machine = (healthy.assign(a=healthy.score > 1).groupby("equipment_id").a.mean().round(4).to_dict())
    return {"kind": "autoencoder", "rows": anomaly_metrics(test.rul_hours < 24, test.score),
            "events": event_metrics(alerts, failures, *period, n), "threshold_sweep": sweep_rows,
            "cost_optimal_quantile": best, "plant_cost_fa": PLANT_COST_FA,
            "recommended_quantile": best[PLANT_COST_FA], "healthy_alert_rate_by_machine": per_machine,
            "baseline_robust_z": meta.get("baseline_robust_z")}


def evaluate_lstm(path, meta):
    _, w, feats = family_dataset(meta["family"], stride=5)
    sc = Scaler.load(path / "scaler.json")
    X = (w["X"] - np.array(sc.center, "float32")) / np.array(sc.scale, "float32")
    te = w["split"] == "test"
    model = tf.keras.models.load_model(path / "model.keras", compile=False)
    y = w["y"][te]
    extra = {}
    if meta.get("outputs") == "p10,p50,p90":                       # quantile model: publish p10 (plan by)
        q = predict_quantiles(model, X[te])
        pred = q[:, 0]
        extra = {"median_metrics": rul_metrics(y, q[:, 1]),
                 "coverage_80": round(float(((y >= q[:, 0]) & (y <= q[:, 2])).mean()), 3)}
    else:
        pred = predict_rul(model, X[te])
    d = np.minimum(pred, 168) - y
    b = pd.cut(y, BUCKETS, right=False, labels=["0-24", "24-48", "48-96", "96-168"])
    by_bucket = (pd.DataFrame({"b": b, "abs": np.abs(d), "bias": d}).groupby("b", observed=True)
                 .agg(mae=("abs", "mean"), bias=("bias", "mean"), n=("abs", "size")).round(1).to_dict("index"))
    per_machine = (pd.DataFrame({"m": w["equipment_id"][te], "abs": np.abs(d)}).groupby("m")["abs"].mean().round(1).to_dict())
    return {"kind": "lstm_rul", "objective": meta.get("objective", "mae"), "metrics": rul_metrics(y, pred), **extra,
            "by_true_rul": by_bucket,
            "mae_by_machine": per_machine, "baseline_xgboost": meta.get("baseline_xgboost")}


def evaluate(path):
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    ev = evaluate_ae(path, meta) if meta["kind"] == "autoencoder" else evaluate_lstm(path, meta)
    ev.update({"family": meta["family"], "model_version": meta["version"], "order_hash": meta["order_hash"]})
    (path / "evaluation.json").write_text(json.dumps(ev, indent=2, default=str))
    return ev


if __name__ == "__main__":
    from schemas.raw_contract import FAMILY_CHANNELS
    paths = sys.argv[1:] or [p for f in FAMILY_CHANNELS for k in ("ae", "lstm") if (p := latest(f, k))]
    for p in paths:
        ev = evaluate(p)
        if ev["kind"] == "autoencoder":
            e = ev["events"]
            print(f"{ev['family']:20s} AE   PR-AUC {ev['rows']['pr_auc']:.3f} | detected {e['detected']}/{e['failures']} "
                  f"| lead {e['median_lead_h']} h | false alarms/machine-week {e['false_alarms_per_machine_week']} "
                  f"| cost-optimal quantile {ev['recommended_quantile']}")
        else:
            m = ev["metrics"]
            print(f"{ev['family']:20s} LSTM MAE {m['mae']:5.1f} | <=48h {m['mae_le48']:5.1f} | late {m['late_rate']:.1%} "
                  f"| bias 0-24h {ev['by_true_rul'].get('0-24', {}).get('bias')} h, 96-168h {ev['by_true_rul'].get('96-168', {}).get('bias')} h")
