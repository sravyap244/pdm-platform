"""Lesson 9.1 (used from Module 8 on): the metrics, and what each one tells the business.

Anomaly (AutoEncoder), positives = minutes less than 24 h before a failure (12-13% of minutes, 6.3):
  PR-AUC             area under precision-recall. Accuracy would be 87% for "always healthy"; ROC-AUC is
                     flattered by the many easy negatives; PR-AUC only rewards finding the rare positives.
  precision@recall80 if we catch 80% of near-failure minutes, how many alerts are real?
RUL (LSTM), in hours:
  MAE                average miss, easy to explain ("off by 14 hours on average")
  RMSE               punishes big misses more than MAE; RMSE >> MAE = a few very wrong predictions
  MAE<=48h           MAE only where it matters: the last 2 days before failure
  late_rate          share of predictions more than 6 h too LATE (predicting more life than is left):
                     the dangerous mistake, the machine breaks before the planned repair
  NASA score         asymmetric: late errors cost exp(d/10), early ones exp(-d/13) (from NASA's C-MAPSS)
"""
import numpy as np
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score


def anomaly_metrics(y_true, score):
    p, r, _ = precision_recall_curve(y_true, score)
    return {"pr_auc": round(float(average_precision_score(y_true, score)), 3),
            "roc_auc": round(float(roc_auc_score(y_true, score)), 3),
            "precision_at_recall80": round(float(p[r >= 0.8].max()), 3)}


def rul_metrics(y_true, y_pred):
    y_true, y_pred = np.asarray(y_true, float), np.minimum(np.asarray(y_pred, float).ravel(), 168)
    d = y_pred - y_true
    near = y_true <= 48
    nasa = np.where(d < 0, np.exp(-d / 13) - 1, np.exp(np.minimum(d, 100) / 10) - 1)
    return {"mae": round(float(np.abs(d).mean()), 2),
            "rmse": round(float(np.sqrt((d ** 2).mean())), 2),
            "mae_le48": round(float(np.abs(d[near]).mean()), 2) if near.any() else None,
            "late_rate": round(float((d > 6).mean()), 3),
            "nasa": round(float(nasa.mean()), 1)}
