"""Lesson 8.5: train the AutoEncoder for one family (also runs as a SageMaker script-mode job, 8.7).

Decisions used (see docs/decisions): healthy training rows = RUL >= 168 h + per-machine outliers removed
(X6); architecture n -> 32 -> 8 -> 32 -> n ReLU (X18, X36); MINMAX scaler fitted on healthy train (X28:
0.978 +/- 0.011 vs standard 0.890 +/- 0.079); 3 seeds, keep the one with the lowest VALIDATION loss
(a seed is a hyperparameter of a neural net: one unlucky start can cost 0.08 PR-AUC); threshold = p99 of
healthy validation errors (X19 sweeps it in Module 9).
The job also scores the robust-z BASELINE on the same test period and stores both: the gate (9.4)
refuses an AE that doesn't beat the baseline.

Run:  python -m ml.training.train_ae --family pump
"""
import argparse

import numpy as np
import tensorflow as tf

from ml.data.datasets import family_dataset, healthy_train_val
from ml.evaluation.metrics import anomaly_metrics
from ml.features.scaling import Scaler
from ml.models import baselines
from ml.models.autoencoder import build_autoencoder, fit_autoencoder, reconstruction_error
from ml.training.common import model_dir, track, write_meta
from schemas.features.contract import load_contract

THRESHOLD_Q = 0.99


def main(family, seeds=(0, 1, 2), hidden=32, bottleneck=8, scaler_kind="minmax"):
    rows, _, feats = family_dataset(family)
    healthy, val_h = healthy_train_val(rows, feats)
    test = rows[rows.split == "test"]
    sc = Scaler(scaler_kind).fit(healthy, feats)
    Htr, Hva, Xte = sc.transform(healthy), sc.transform(val_h), sc.transform(test)

    best, best_loss, best_seed = None, np.inf, None
    for seed in seeds:
        tf.keras.utils.set_random_seed(seed)
        ae = fit_autoencoder(build_autoencoder(len(feats), hidden=hidden, bottleneck=bottleneck), Htr, Hva)
        loss = float(np.mean((ae.predict(Hva, verbose=0, batch_size=2048) - Hva) ** 2))   # validation MSE
        if loss < best_loss:
            best, best_loss, best_seed = ae, loss, seed
    threshold = float(np.quantile(reconstruction_error(best, Hva), THRESHOLD_Q))
    y = (test.rul_hours < 24).to_numpy()
    score = reconstruction_error(best, Xte) / threshold
    metrics = anomaly_metrics(y, score)
    metrics["alert_rate_healthy_test"] = round(float((score[test.rul_hours >= 168] > 1).mean()), 4)
    base = anomaly_metrics(y, baselines.robust_z(Htr, Xte))

    out, version = model_dir(family, "ae")
    best.save(out / "model.keras")
    sc.save(out / "scaler.json")
    contract = load_contract(family)
    meta = write_meta(out, family=family, kind="autoencoder", version=version, contract_version=contract.version,
                      order_hash=contract.order_hash, features=feats, threshold=threshold, threshold_quantile=THRESHOLD_Q,
                      architecture=f"n-{hidden}-{bottleneck}-{hidden}-n relu", scaler=scaler_kind, seed=best_seed,
                      val_loss=best_loss, metrics=metrics, baseline_robust_z=base,
                      data={"healthy_train_rows": len(healthy), "test_rows": len(test),
                            "test_from": str(test.window_start.min()), "test_to": str(test.window_start.max())})
    track(f"ae-{family}-{version}", {"family": family, "hidden": hidden, "bottleneck": bottleneck, "scaler": scaler_kind,
                                     "seed": best_seed, "order_hash": contract.order_hash},
          {**metrics, "baseline_pr_auc": base["pr_auc"], "threshold": threshold}, out)
    print(f"{family:20s} AE PR-AUC {metrics['pr_auc']:.3f} (baseline robust z {base['pr_auc']:.3f}) | "
          f"threshold {threshold:.4f} | healthy alert rate {metrics['alert_rate_healthy_test']:.2%} | saved {out}")
    return meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="pump")
    main(ap.parse_args().family)
