"""Lesson 8.4 / X22, X40: hyperparameter tuning with walk-forward validation (pump XGBoost RUL, ~3 minutes).
Same budget (30 tries) for random search and Optuna TPE; a 3x3x3 grid (27 tries) for comparison.
Every try is scored by walk-forward MAE on the TRAIN+VAL period only; the test period is touched ONCE,
by the winner. (Tuning on the test set is the textbook leak.)
"""
import time

import numpy as np
import optuna
from sklearn.metrics import mean_absolute_error
from xgboost import XGBRegressor

from ml.data.datasets import family_dataset
from ml.data.splits import walk_forward_folds

optuna.logging.set_verbosity(optuna.logging.WARNING)
rows, _, feats = family_dataset("pump", stride=15)
dev, test = rows[rows.split.isin(["train", "val"])], rows[rows.split == "test"]
folds = list(walk_forward_folds(dev, n_folds=3))
SPACE = {"max_depth": (3, 9), "learning_rate": (0.02, 0.3), "n_estimators": (100, 500), "min_child_weight": (1, 20)}


def wf_mae(params):
    return np.mean([mean_absolute_error(v.rul_hours, XGBRegressor(**params, n_jobs=4, random_state=0)
                                        .fit(t[feats], t.rul_hours).predict(v[feats])) for t, v in folds])


def test_mae(params):
    m = XGBRegressor(**params, n_jobs=4, random_state=0).fit(dev[feats], dev.rul_hours)
    return mean_absolute_error(test.rul_hours, m.predict(test[feats]))


def sample(rng):
    return {"max_depth": int(rng.integers(*SPACE["max_depth"])), "learning_rate": float(np.exp(rng.uniform(np.log(0.02), np.log(0.3)))),
            "n_estimators": int(rng.integers(*SPACE["n_estimators"])), "min_child_weight": int(rng.integers(*SPACE["min_child_weight"]))}


results = {}
t = time.time()
d = {"max_depth": 6, "learning_rate": 0.3, "n_estimators": 100, "min_child_weight": 1}
results["defaults"] = (wf_mae(d), d, time.time() - t)

t = time.time()
grid = [{"max_depth": a, "learning_rate": b, "n_estimators": c, "min_child_weight": 5}
        for a in (3, 6, 9) for b in (0.03, 0.1, 0.3) for c in (100, 300, 500)]
scores = [wf_mae(p) for p in grid]
results["grid (27)"] = (min(scores), grid[int(np.argmin(scores))], time.time() - t)

t = time.time()
rng = np.random.default_rng(0)
cands = [sample(rng) for _ in range(30)]
scores = [wf_mae(p) for p in cands]
results["random (30)"] = (min(scores), cands[int(np.argmin(scores))], time.time() - t)

t = time.time()
def objective(trial):
    p = {"max_depth": trial.suggest_int("max_depth", *SPACE["max_depth"]),
         "learning_rate": trial.suggest_float("learning_rate", *SPACE["learning_rate"], log=True),
         "n_estimators": trial.suggest_int("n_estimators", *SPACE["n_estimators"]),
         "min_child_weight": trial.suggest_int("min_child_weight", *SPACE["min_child_weight"])}
    return wf_mae(p)
study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=0))
study.optimize(objective, n_trials=30)
results["Optuna TPE (30)"] = (study.best_value, study.best_params, time.time() - t)

print(f"{'method':16s} {'walk-forward MAE':>17s} {'test MAE (once)':>16s} {'seconds':>8s}  best params")
for name, (wf, p, secs) in results.items():
    print(f"{name:16s} {wf:17.2f} {test_mae(p):16.2f} {secs:8.0f}  {p}")
