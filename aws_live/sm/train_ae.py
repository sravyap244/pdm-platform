"""Phase 4: the AutoEncoder training job, run by SageMaker inside AWS's TensorFlow container.
Same recipe as ml/training/train_ae.py (Lesson 8.5), self-contained because the container only gets this file:
  input  /opt/ml/input/data/train/data.npz   made on the laptop by  python -m aws_live.phase4 prepare
  1) minmax scaler fitted on HEALTHY TRAIN rows only (X13, X28)
  2) n -> 32 -> 8 -> 32 -> n ReLU, 3 seeds, keep the lowest validation loss (X36)
  3) threshold = p99 of healthy validation errors; score = error / threshold
  4) test metrics + the robust-z baseline on the same rows -> printed as "METRIC name=value" lines,
     which SageMaker turns into training-job metrics; the pipeline's gate step reads them
  output /opt/ml/model/1/  = a TensorFlow SavedModel that takes RAW features and returns the anomaly score
         /opt/ml/model/meta.json, scaler.json
"""
import argparse
import json
import os

import numpy as np
import tensorflow as tf


def average_precision(y, s):
    """PR-AUC as sklearn's average_precision_score (no sklearn needed in the container)."""
    order = np.argsort(-s, kind="mergesort")
    y, s = y[order].astype(float), s[order]
    distinct = np.r_[np.where(np.diff(s))[0], len(s) - 1]
    tp = np.cumsum(y)[distinct]
    fp = (distinct + 1) - tp
    precision, recall = tp / (tp + fp), tp / max(y.sum(), 1)
    return float(np.sum(np.diff(np.r_[0.0, recall]) * precision))


def robust_z(train, X):
    med = np.median(train, 0)
    mad = np.median(np.abs(train - med), 0) * 1.4826
    return np.max(np.abs(X - med) / np.where(mad > 0, mad, 1), axis=1)


def build(n, hidden, bottleneck):
    inp = tf.keras.Input(shape=(n,))
    x = tf.keras.layers.Dense(hidden, activation="relu")(inp)
    z = tf.keras.layers.Dense(bottleneck, activation="relu", name="bottleneck")(x)
    x = tf.keras.layers.Dense(hidden, activation="relu")(z)
    model = tf.keras.Model(inp, tf.keras.layers.Dense(n, activation="linear")(x))
    model.compile(optimizer=tf.keras.optimizers.Adam(1e-3), loss="mse")
    return model


def errors(model, X):
    return np.mean((model.predict(X, verbose=0, batch_size=2048) - X) ** 2, axis=1)


class Scorer(tf.Module):
    """What the endpoint runs: raw features -> scale -> rebuild -> error / threshold."""

    def __init__(self, ae, center, scale, threshold):
        super().__init__()
        self.ae = ae
        self.center = tf.constant(center, tf.float32)
        self.scale = tf.constant(scale, tf.float32)
        self.threshold = tf.constant(threshold, tf.float32)

    @tf.function(input_signature=[tf.TensorSpec([None, None], tf.float32, name="features")])
    def serve(self, features):
        x = (features - self.center) / self.scale
        err = tf.reduce_mean(tf.square(self.ae(x) - x), axis=1)
        return {"anomaly_score": err / self.threshold}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="pump")
    ap.add_argument("--hidden", type=int, default=32)
    ap.add_argument("--bottleneck", type=int, default=8)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--train", default=os.environ.get("SM_CHANNEL_TRAIN", "data/sm_local"))
    ap.add_argument("--out", default=os.environ.get("SM_MODEL_DIR", "data/sm_local/model"))
    a, _ = ap.parse_known_args()                       # SageMaker adds its own arguments (e.g. --model_dir)

    d = np.load(os.path.join(a.train, "data.npz"), allow_pickle=True)
    feats = [str(f) for f in d["features"]]
    raw_h, raw_v, raw_t = d["healthy_train"], d["healthy_val"], d["test"]
    y, healthy_t = d["y_test"].astype(bool), d["healthy_test"].astype(bool)
    center = np.nanmin(raw_h, 0)
    scale = np.nanmax(raw_h, 0) - center
    scale = np.where(scale > 0, scale, 1.0)
    H, V, T = [((m - center) / scale).astype("float32") for m in (raw_h, raw_v, raw_t)]
    print(f"family {a.family}: {len(feats)} features | healthy train {len(H):,} | healthy val {len(V):,} | "
          f"test {len(T):,} ({int(y.sum()):,} within 24 h of failure)")

    best, best_loss, best_seed = None, np.inf, None
    for seed in range(a.seeds):
        tf.keras.utils.set_random_seed(seed)
        m = build(len(feats), a.hidden, a.bottleneck)
        m.fit(H, H, validation_data=(V, V), epochs=a.epochs, batch_size=256, verbose=0,
              callbacks=[tf.keras.callbacks.EarlyStopping(patience=4, restore_best_weights=True)])
        loss = float(errors(m, V).mean())
        print(f"  seed {seed}: validation loss {loss:.6f}")
        if loss < best_loss:
            best, best_loss, best_seed = m, loss, seed
    threshold = float(np.quantile(errors(best, V), 0.99))
    score = errors(best, T) / threshold
    base = robust_z(H, T)
    metrics = {"pr_auc": round(average_precision(y, score), 4),
               "baseline_pr_auc": round(average_precision(y, base), 4),
               "alert_rate_healthy_test": round(float((score[healthy_t] > 1).mean()), 4),
               "positive_rate": round(float(y.mean()), 4)}
    metrics["gap_vs_baseline"] = round(metrics["pr_auc"] - metrics["baseline_pr_auc"], 4)
    for k, v in metrics.items():
        print(f"METRIC {k}={v}")

    os.makedirs(a.out, exist_ok=True)
    scorer = Scorer(best, center.astype("float32"), scale.astype("float32"), threshold)
    tf.saved_model.save(scorer, os.path.join(a.out, "1"), signatures={"serving_default": scorer.serve})
    with open(os.path.join(a.out, "scaler.json"), "w") as f:
        json.dump({"kind": "minmax", "center": center.tolist(), "scale": scale.tolist(), "columns": feats}, f)
    with open(os.path.join(a.out, "meta.json"), "w") as f:
        json.dump({"family": a.family, "kind": "autoencoder", "features": feats, "threshold": threshold,
                   "architecture": f"n-{a.hidden}-{a.bottleneck}-{a.hidden}-n relu", "seed": best_seed,
                   "val_loss": best_loss, "metrics": metrics, "order_hash": str(d["order_hash"])}, f, indent=2)
    print(f"saved SavedModel + meta.json to {a.out}")


if __name__ == "__main__":
    main()