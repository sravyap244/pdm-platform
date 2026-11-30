"""Module 6 experiments: how much does the SPLIT change the score?  (pump family, ~1-2 minutes)

Model for the experiment: a gradient-boosted tree (HistGradientBoostingRegressor) predicting rul_hours from
the minute features. Not the final model (that's the LSTM, Module 8); the point is the split, not the model.
Metric: MAE in hours on the held-out part.

X14  random split vs chronological vs chronological + purge (168 h)
     "real future" = the honest answer: train on the first 70% of time, test on the last 15%
X32  split unit: new TIME (same machines) vs new MACHINES (same time)
6.4  walk-forward: 4 folds of 7 days -> is the score stable or one lucky week?
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error

from ml.data.load import family_frame
from ml.data.splits import chronological_split, machine_split, walk_forward_folds

from batch import lake_io

df, FEATURES = family_frame("pump", every=5)
df = df[df.rul_hours.notna()].reset_index(drop=True)

# A legitimate feature we will add in Module 7: hours since the machine was last repaired / serviced.
# (Known at prediction time, very useful, and it makes each episode's rows easy to tell apart.)
wo = lake_io.read("data/lake/silver/work_orders")
events = wo[wo.is_breakdown | wo.is_preventive][["equipment_id", "completed_ts"]].sort_values("completed_ts")
df = df.sort_values("window_start")
df = pd.merge_asof(df, events.rename(columns={"completed_ts": "last_service"}), left_on="window_start",
                   right_on="last_service", by="equipment_id", direction="backward")
df["hours_since_service"] = ((df.window_start - df.last_service.fillna(df.window_start.min()))
                             .dt.total_seconds() / 3600)
df = df.sort_values(["equipment_id", "window_start"]).reset_index(drop=True)


def fit_score(train, test, cols=None):
    cols = cols or FEATURES
    m = HistGradientBoostingRegressor(max_iter=200, random_state=0).fit(train[cols], train.rul_hours)
    return mean_absolute_error(test.rul_hours, m.predict(test[cols]))


print(f"pump rows {len(df):,} (every 5th labelled minute, 6 machines, 60 days)\n")
print("X14: split strategy -> MAE (hours) on the held-out rows")
rng = np.random.default_rng(0)
idx = rng.permutation(len(df))
cut = int(0.85 * len(df))
t = df.window_start.sort_values().to_numpy()
t70, t85 = t[int(0.70 * len(t))], t[int(0.85 * len(t))]
tr, va, te = chronological_split(df)
AGE = FEATURES + ["hours_since_service"]
for name, cols in (("minute features only", FEATURES), ("+ hours_since_service", AGE)):
    r = fit_score(df.iloc[idx[:cut]], df.iloc[idx[cut:]], cols)
    n = fit_score(df[df.window_start < t70], df[df.window_start >= t85], cols)
    p = fit_score(tr, te, cols)
    print(f"  {name:24s} | random {r:5.1f} h | chronological {n:5.1f} h | chronological + 168 h purge {p:5.1f} h")
print("  With minute features only, random is no better than chronological: simulated noise is independent minute to")
print("  minute, so neighbours don't give the answer away. Add a feature that tells episodes apart (age since")
print("  service) and the random split 'finds' the answer by looking up the same episode's neighbours in training.")
print("  Real sensors drift slowly, so real neighbouring minutes always share such a fingerprint.")
purge_mae = fit_score(tr, te, AGE)

print("\nX32: what is being held out?")
machines = sorted(df.equipment_id.unique())
new_machine = []
for test_m in (machines[:2], machines[2:4], machines[4:]):
    a, b = machine_split(df, test_m)
    new_machine.append(fit_score(a, b, AGE))
print(f"  new time, same machines (chronological + purge)   MAE {purge_mae:6.1f} h")
print(f"  new machines, same time (3 folds of 2 pumps)      MAE {np.mean(new_machine):6.1f} h  (folds {np.round(new_machine, 1)})")

print("\n6.4: walk-forward, 4 folds x 7 days, 168 h purge")
scores = []
for i, (a, b) in enumerate(walk_forward_folds(df), 1):
    s = fit_score(a, b, AGE)
    scores.append(s)
    print(f"  fold {i}: train until {a.window_start.max():%b %d} ({len(a):6,d} rows) -> validate "
          f"{b.window_start.min():%b %d}-{b.window_start.max():%b %d}: MAE {s:5.1f} h")
print(f"  mean {np.mean(scores):.1f} h, spread (std) {np.std(scores):.1f} h")
