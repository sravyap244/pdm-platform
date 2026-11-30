"""Module 8 experiments, ANOMALY side (pump, ~3 minutes). X18 (+ X35, X36, X28 confirmed with the real AE).
All models learn from the SAME healthy training rows (RUL >= 168 h, outliers removed) and are scored on the
SAME test period (chronological split + purge). Positive = minute less than 24 h before a failure.
"""
import numpy as np
import tensorflow as tf

from ml.data.datasets import family_dataset, healthy_train
from ml.evaluation.metrics import anomaly_metrics
from ml.features.scaling import Scaler
from ml.models import baselines
from ml.models.autoencoder import build_autoencoder, fit_autoencoder, reconstruction_error

tf.random.set_seed(0)
rows, windows, feats = family_dataset("pump", stride=15)
healthy = healthy_train(rows, feats)
val_h = rows[(rows.split == "val") & (rows.rul_hours >= 168)]
test = rows[rows.split == "test"]
y = (test.rul_hours < 24).to_numpy()
print(f"pump: healthy train {len(healthy):,} rows | test {len(test):,} rows ({y.mean():.1%} near failure) | {len(feats)} features\n")

sc = Scaler("standard").fit(healthy, feats)
Htr, Hva, Xte = sc.transform(healthy), sc.transform(val_h), sc.transform(test)

print("X18: anomaly model -> PR-AUC (higher = better) | ROC-AUC | precision at 80% recall | size  (AEs: 3 seeds)")
for name, fn in (("robust z rule", baselines.robust_z), ("Isolation Forest", baselines.isolation_forest),
                 ("One-Class SVM", baselines.one_class_svm), ("PCA reconstruction", baselines.pca)):
    m = anomaly_metrics(y, fn(Htr, Xte))
    print(f"  {name:28s} {m['pr_auc']:.3f} | {m['roc_auc']:.3f} | {m['precision_at_recall80']:.3f}")


def ae_run(label, kind="standard", seeds=(0, 1, 2), **kw):
    """Neural nets start from random weights: one run can be lucky or unlucky. 3 seeds, mean +/- std."""
    s = Scaler(kind).fit(healthy, feats)
    a, b, t = s.transform(healthy), s.transform(val_h), s.transform(test)
    pr, p80 = [], []
    for seed in seeds:
        tf.keras.utils.set_random_seed(seed)
        ae = fit_autoencoder(build_autoencoder(len(feats), **kw), a, b)
        m = anomaly_metrics(y, reconstruction_error(ae, t))
        pr.append(m["pr_auc"])
        p80.append(m["precision_at_recall80"])
    print(f"  {label:28s} {np.mean(pr):.3f} +/- {np.std(pr):.3f} | prec@80 {np.mean(p80):.3f} | {ae.count_params():,} params")
    return np.mean(pr)


for bn in (4, 8, 16):
    ae_run(f"AE n-32-{bn}-32-n (ReLU)", bottleneck=bn)

print("\nX36: AE architecture (bottleneck 8)")
ae_run("n-8-n (no hidden layer)", hidden=0, bottleneck=8)
ae_run("n-32-8-32-n ReLU", bottleneck=8)
ae_run("n-32-32-8-32-32-n (deeper)", bottleneck=8, depth=2)
ae_run("n-32-8-32-n tanh", bottleneck=8, activation="tanh")

print("\nX28 confirmed with the real AE: scaler kind (n-32-8-32-n)")
for kind in ("standard", "robust", "minmax"):
    ae_run(f"{kind} scaler", kind=kind, bottleneck=8)

print("\nX35: LSTM-AutoEncoder on 60-minute windows (sequence-aware)")
X, yw, sp = windows["X"], windows["y"], windows["split"]
mu, sd = np.array(sc.center, "float32"), np.array(sc.scale, "float32")
Xs = (X - mu) / sd
tr = Xs[(sp == "train") & (yw >= 168)][:6000]
va = Xs[(sp == "val") & (yw >= 168)][:1500]
te, yte = Xs[sp == "test"], yw[sp == "test"] < 24
inp = tf.keras.Input(shape=X.shape[1:])
h = tf.keras.layers.LSTM(32)(inp)
h = tf.keras.layers.RepeatVector(X.shape[1])(h)
h = tf.keras.layers.LSTM(32, return_sequences=True)(h)
out = tf.keras.layers.TimeDistributed(tf.keras.layers.Dense(X.shape[2]))(h)
lae = tf.keras.Model(inp, out)
lae.compile("adam", "mse")
lae.fit(tr, tr, validation_data=(va, va), epochs=6, batch_size=128, verbose=0,
        callbacks=[tf.keras.callbacks.EarlyStopping(patience=2, restore_best_weights=True)])
err = ((lae.predict(te, verbose=0, batch_size=512) - te) ** 2).mean(axis=(1, 2))
m = anomaly_metrics(yte, err)
print(f"  {'LSTM-AE (windows)':28s} {m['pr_auc']:.3f} | {m['roc_auc']:.3f} | {m['precision_at_recall80']:.3f} | {lae.count_params():,} params"
      f"  (scored on {len(te):,} windows, {yte.mean():.1%} near failure)")
