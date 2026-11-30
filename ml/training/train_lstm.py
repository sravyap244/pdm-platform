"""Lesson 8.6: train the RUL model for one family (also runs as a SageMaker script-mode job, 8.7).

Decisions used (see docs/decisions and the experiment notes): 60-minute windows, stride 5 (5.4); standard
scaler fitted on TRAIN rows (7.9); target scaled to RUL/168 (the bug story in ml/models/lstm.py); the
architecture, loss and dropout chosen in X20 / X21 / X38 / X39 (defaults below); 3 seeds, keep the lowest
validation loss. The job also trains the XGBoost baseline on the same windows and stores both: the gate
(9.4) refuses an LSTM that doesn't beat it where it matters (MAE <= 48 h, late rate).

Run:  python -m ml.training.train_lstm --family pump
"""
import argparse

import numpy as np
import tensorflow as tf
from xgboost import XGBRegressor

from ml.data.datasets import family_dataset
from ml.evaluation.metrics import rul_metrics
from ml.features.scaling import Scaler
from ml.models.lstm import (build_quantile_model, build_rul_model, fit_rul, late_penalty_mae, predict_quantiles,
                            predict_rul)
from ml.training.common import model_dir, track, write_meta
from schemas.features.contract import load_contract

DEFAULTS = {"kind": "lstm", "units": 32, "layers": 1, "dropout": 0.2, "loss": "mae"}
# objective (Lesson 9.4, when a family fails the late-rate gate):
#   "mae"      point prediction, MAE loss (the default from Module 8)
#   "late2"    point prediction, late errors cost 2x (X39)
#   "quantile" p10 / p50 / p90 (X34): the PUBLISHED RUL is p10 = "plan the repair before this"
OBJECTIVES = ("mae", "late2", "quantile")


def flat(X):
    return np.hstack([X[:, -1, :], X.mean(1), X[:, -1, :] - X[:, 0, :]])


def main(family, seeds=(0, 1), max_train=30000, objective="mae", **hp):
    hp = {**DEFAULTS, **hp}
    if objective == "late2":
        hp["loss"] = late_penalty_mae(2.0)
    rows, w, feats = family_dataset(family, stride=5)
    sc = Scaler("standard").fit(rows[rows.split == "train"], feats)
    X = (w["X"] - np.array(sc.center, "float32")) / np.array(sc.scale, "float32")
    y, sp = w["y"], w["split"]
    rng = np.random.default_rng(0)
    tr = np.nonzero(sp == "train")[0]
    tr = rng.choice(tr, min(max_train, len(tr)), replace=False)
    va, te = np.nonzero(sp == "val")[0], np.nonzero(sp == "test")[0]

    best, best_loss, best_seed = None, np.inf, None
    for seed in seeds:
        tf.keras.utils.set_random_seed(seed)
        if objective == "quantile":
            m = fit_rul(build_quantile_model(X.shape[1], X.shape[2], units=hp["units"], dropout=hp["dropout"]),
                        X[tr], y[tr], X[va], y[va])
            loss = float(np.abs(predict_quantiles(m, X[va])[:, 1] - y[va]).mean())
        else:
            m = fit_rul(build_rul_model(X.shape[1], X.shape[2], **hp), X[tr], y[tr], X[va], y[va])
            loss = float(np.abs(predict_rul(m, X[va]) - y[va]).mean())
        if loss < best_loss:
            best, best_loss, best_seed = m, loss, seed
    if objective == "quantile":
        q = predict_quantiles(best, X[te])
        metrics = rul_metrics(y[te], q[:, 0])                     # the PUBLISHED value is p10
        metrics["median"] = rul_metrics(y[te], q[:, 1])
        metrics["coverage_80"] = round(float(((y[te] >= q[:, 0]) & (y[te] <= q[:, 2])).mean()), 3)
    else:
        metrics = rul_metrics(y[te], predict_rul(best, X[te]))
    xgb = XGBRegressor(n_estimators=300, max_depth=6, learning_rate=0.05, n_jobs=4, random_state=0).fit(flat(X[tr]), y[tr])
    base = rul_metrics(y[te], xgb.predict(flat(X[te])))

    out, version = model_dir(family, "lstm")
    best.save(out / "model.keras")
    sc.save(out / "scaler.json")
    contract = load_contract(family)
    meta = write_meta(out, family=family, kind="lstm_rul", version=version, contract_version=contract.version,
                      order_hash=contract.order_hash, features=feats, seq_len=int(X.shape[1]), target_scale=168,
                      hyperparameters={k: (v if isinstance(v, (str, int, float)) else "late_penalty_mae(2.0)") for k, v in hp.items()},
                      objective=objective, outputs="p10,p50,p90" if objective == "quantile" else "point", seed=best_seed, val_loss=best_loss, metrics=metrics, baseline_xgboost=base,
                      data={"train_windows": len(tr), "test_windows": len(te)})
    track(f"lstm-{family}-{version}", {"family": family, "objective": objective, "units": hp["units"], "seed": best_seed,
                                       "order_hash": contract.order_hash},
          {**{k: v for k, v in metrics.items() if not isinstance(v, dict)}, **{f"baseline_{k}": v for k, v in base.items()}}, out)
    print(f"{family:20s} LSTM MAE {metrics['mae']:5.1f} h, <=48h {metrics['mae_le48']:4.1f}, late {metrics['late_rate']:.1%} | "
          f"XGBoost MAE {base['mae']:5.1f}, <=48h {base['mae_le48']:4.1f}, late {base['late_rate']:.1%} | saved {out}")
    return meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="pump")
    ap.add_argument("--objective", choices=OBJECTIVES, default="mae")
    a = ap.parse_args()
    main(a.family, objective=a.objective)
