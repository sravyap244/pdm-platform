"""Lesson 8.3 / X15-X16: what if we framed it as a CLASSIFIER, "will it fail within 48 h?" (pump, ~1 minute)

Positives are rare (about 1 in 4 rows here, 1 in 8 for 24 h), so a plain classifier leans to "healthy".
Techniques: class weights | undersampling healthy rows | SMOTE (synthetic positives, train only) |
SMOTE done BEFORE the split (the classic leak) | focal loss (down-weights easy examples) | threshold moving.
All on the same chronological split; metric PR-AUC (+ precision / recall at the threshold used).
"""
import numpy as np
import tensorflow as tf
from imblearn.over_sampling import SMOTE
from imblearn.under_sampling import RandomUnderSampler
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from xgboost import XGBClassifier

from ml.data.datasets import family_dataset
from ml.features.scaling import Scaler

tf.random.set_seed(0)
rows, _, feats = family_dataset("pump", stride=15)
sc = Scaler("standard").fit(rows[rows.split == "train"], feats)
tr, va, te = (rows[rows.split == s] for s in ("train", "val", "test"))
Xtr, Xva, Xte = sc.transform(tr), sc.transform(va), sc.transform(te)
ytr, yva, yte = ((d.rul_hours < 48).to_numpy() for d in (tr, va, te))
print(f"positives (fails within 48 h): train {ytr.mean():.1%} | test {yte.mean():.1%}\n")


def report(name, p, thr=0.5):
    pred = p >= thr
    print(f"  {name:38s} PR-AUC {average_precision_score(yte, p):.3f} | at threshold {thr:.2f}: "
          f"precision {precision_score(yte, pred, zero_division=0):.3f} recall {recall_score(yte, pred):.3f}")


def xgb(**kw):
    return XGBClassifier(n_estimators=300, max_depth=5, learning_rate=0.05, n_jobs=4, random_state=0, **kw)


report("no handling", xgb().fit(Xtr, ytr).predict_proba(Xte)[:, 1])
report("class weights (scale_pos_weight)", xgb(scale_pos_weight=(1 - ytr.mean()) / ytr.mean()).fit(Xtr, ytr).predict_proba(Xte)[:, 1])
Xu, yu = RandomUnderSampler(random_state=0).fit_resample(Xtr, ytr)
report("undersample healthy (train only)", xgb().fit(Xu, yu).predict_proba(Xte)[:, 1])
Xs, ys = SMOTE(random_state=0).fit_resample(Xtr, ytr)
report("SMOTE (train only)", xgb().fit(Xs, ys).predict_proba(Xte)[:, 1])

# the LEAK: oversample the whole dataset, THEN split randomly -> synthetic copies of test points in training
Xall, yall = np.vstack([Xtr, Xva, Xte]), np.concatenate([ytr, yva, yte])
Xl, yl = SMOTE(random_state=0).fit_resample(Xall, yall)
a, b, ya, yb = train_test_split(Xl, yl, test_size=0.2, random_state=0)
p_leak = xgb().fit(a, ya).predict_proba(b)[:, 1]
print(f"  {'SMOTE before a random split (LEAK)':38s} PR-AUC {average_precision_score(yb, p_leak):.3f}   <- looks brilliant, means nothing")

mlp = tf.keras.Sequential([tf.keras.Input((len(feats),)), tf.keras.layers.Dense(32, activation="relu"),
                           tf.keras.layers.Dense(1, activation="sigmoid")])
mlp.compile("adam", tf.keras.losses.BinaryFocalCrossentropy(gamma=2.0))
mlp.fit(Xtr, ytr, validation_data=(Xva, yva), epochs=10, batch_size=256, verbose=0)
report("focal loss (small network)", mlp.predict(Xte, verbose=0).ravel())

p_va, p_te = (xgb().fit(Xtr, ytr).predict_proba(X)[:, 1] for X in (Xva, Xte))
thrs = np.linspace(0.05, 0.95, 19)
best = thrs[np.argmax([f1_score(yva, p_va >= t) for t in thrs])]
report(f"threshold moving (best F1 on VALIDATION)", p_te, thr=best)
print("\n  Note: threshold moving and class weights change WHERE the line is drawn; PR-AUC (the whole curve)")
print("  barely moves, because the ranking of the minutes is the same. Choose the line by cost (Module 9).")
