"""Module 8 experiments, RUL side (pump, ~10-15 minutes on a laptop CPU). X20, X21, X37, X38, X39.
Same windows (60 min, stride 15), same chronological split + purge, same test period for every model.
Training windows are capped at 15,000 to keep each run around a minute.
"""
import time

import numpy as np
import pandas as pd
import tensorflow as tf
from xgboost import XGBRegressor

from ml.data.datasets import family_dataset
from ml.evaluation.metrics import rul_metrics
from ml.features.scaling import Scaler
from ml.models.baselines import arima_threshold
from ml.models.lstm import build_rul_model, fit_rul, late_penalty_mae, predict_rul

tf.random.set_seed(0)
rows, w, feats = family_dataset("pump", stride=15)
sc = Scaler("standard").fit(rows[rows.split == "train"], feats)
mu, sd = np.array(sc.center, "float32"), np.array(sc.scale, "float32")
X, y, sp = (w["X"] - mu) / sd, w["y"], w["split"]
rng = np.random.default_rng(0)
tr = np.nonzero(sp == "train")[0]
tr = rng.choice(tr, min(15000, len(tr)), replace=False)
va, te = np.nonzero(sp == "val")[0], np.nonzero(sp == "test")[0]
print(f"pump windows: train {len(tr):,} | val {len(va):,} | test {len(te):,} | shape {X.shape[1:]}\n")
HEAD = f"{'model':34s} {'MAE':>6s} {'RMSE':>6s} {'MAE<=48h':>8s} {'late':>6s} {'NASA':>8s} {'train s':>7s}"


def show(name, pred, secs):
    m = rul_metrics(y[te], pred)
    print(f"{name:34s} {m['mae']:6.1f} {m['rmse']:6.1f} {m['mae_le48']:8.1f} {m['late_rate']:6.1%} {m['nasa']:8.1f} {secs:7.0f}")
    return m


def keras_run(name, cols=slice(None), steps=slice(None), **kw):
    t = time.time()
    tf.keras.utils.set_random_seed(0)
    model = build_rul_model(X[:, steps].shape[1], X.shape[2], **kw)
    fit_rul(model, X[tr][:, steps, cols], y[tr], X[va][:, steps, cols], y[va], epochs=30)
    return show(name, predict_rul(model, X[te][:, steps, cols]), time.time() - t)


print("X20: RUL model (lower is better; 'late' = predictions > 6 h too optimistic)")
print("(first run, LSTM on raw hours, no target scaling: MAE 52.8 h, worse than the mean -> see ml/models/lstm.py)")
print(HEAD)
show("predict the training mean", np.full(len(te), y[tr].mean()), 0)
t = time.time()
flat = lambda idx: np.hstack([X[idx][:, -1, :], X[idx].mean(1), X[idx][:, -1, :] - X[idx][:, 0, :]])  # noqa: E731
xgb = XGBRegressor(n_estimators=300, max_depth=6, learning_rate=0.05, n_jobs=4, random_state=0).fit(flat(tr), y[tr])
show("XGBoost (last, mean, change)", xgb.predict(flat(te)), time.time() - t)
t = time.time()
hi = X[:, :, feats.index("temperature_mean_z")]
level = np.median(hi[tr][y[tr] < 2, -1])
sub = rng.choice(len(te), 300, replace=False)
pred = np.array([arima_threshold(hi[te][i], level, step_min=1) for i in sub])
m = rul_metrics(y[te][sub], pred)
print(f"{'ARIMA time-to-threshold (300)':34s} {m['mae']:6.1f} {m['rmse']:6.1f} {m['mae_le48']:8.1f} {m['late_rate']:6.1%} {m['nasa']:8.1f} {time.time() - t:7.0f}")
keras_run("LSTM 32", kind="lstm")
keras_run("GRU 32", kind="gru")
keras_run("1D-CNN", kind="cnn")

print("\nX21: loss and window length (LSTM 32)")
print(HEAD)
for loss in ("mse", "mae", "huber"):
    keras_run(f"loss {loss}", loss=loss)
keras_run("window 30 min (last half)", steps=slice(30, None))

print("\nX38: LSTM architecture")
print(HEAD)
for units in (16, 64):
    keras_run(f"1 layer x {units} units", units=units)
keras_run("2 stacked layers x 32", layers=2)
keras_run("dropout 0.0", dropout=0.0)
keras_run("dropout 0.5", dropout=0.5)

print("\nX39: asymmetric loss (late errors cost 2x)")
print(HEAD)
keras_run("MAE (symmetric)", loss="mae")
keras_run("late-penalty MAE (2x)", loss=late_penalty_mae(2.0))

print("\nX37: survival models (lifelines) on single rows, censored at the 168 h cap")
from lifelines import CoxPHFitter, WeibullAFTFitter  # noqa: E402
from lifelines.utils import concordance_index  # noqa: E402
train_rows = rows[rows.split == "train"].sample(8000, random_state=0)
test_rows = rows[rows.split == "test"]
cols = [c for c in feats if train_rows[c].std() > 0]
def surv_df(d):
    out = pd.DataFrame(sc.transform(d), columns=feats)[cols]
    out["T"] = d.rul_hours.clip(lower=0.01).to_numpy()
    out["E"] = (d.rul_hours < 168).astype(int).to_numpy()     # event seen within the cap; else censored at 168
    return out
for name, fitter in (("Cox PH", CoxPHFitter(penalizer=0.1)), ("Weibull AFT", WeibullAFTFitter(penalizer=0.1))):
    t = time.time()
    fitter.fit(surv_df(train_rows), "T", "E")
    te_df = surv_df(test_rows)
    med = np.asarray(fitter.predict_median(te_df[cols])).ravel()
    med = np.where(np.isfinite(med), med, 168)
    ci = concordance_index(te_df["T"], med, te_df["E"])
    m = rul_metrics(test_rows.rul_hours, med)
    print(f"  {name:12s} concordance {ci:.3f} | MAE of median time-to-failure {m['mae']:5.1f} h | late {m['late_rate']:.1%} | {time.time() - t:.0f} s")
