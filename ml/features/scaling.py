"""Lesson 7.9: scaling. Neural networks (AutoEncoder, LSTM) need features on similar scales; trees don't.
Rules:
  1) FIT ON TRAIN ONLY. Fitting on all data lets the test period (including its failures) shape the
     scale -> leakage and optimistic scores (experiment X13).
  2) SAVE the fitted numbers (scaler.json) with the model; serving and the edge load the SAME file.
     Re-fitting at serving time = training/serving skew.
Kinds: standard (mean / std), robust (median / IQR, ignores spikes), minmax (min / max, one spike squeezes
everything else). Experiment X28 compares them.
"""
import json

import numpy as np


class Scaler:
    def __init__(self, kind="standard", center=None, scale=None, columns=None):
        self.kind, self.center, self.scale, self.columns = kind, center, scale, columns

    def fit(self, df, columns):
        X = df[columns].to_numpy(dtype=float)
        if self.kind == "standard":
            c, s = np.nanmean(X, 0), np.nanstd(X, 0)
        elif self.kind == "robust":
            q1, q2, q3 = np.nanpercentile(X, [25, 50, 75], axis=0)
            c, s = q2, q3 - q1
        else:
            c, s = np.nanmin(X, 0), np.nanmax(X, 0) - np.nanmin(X, 0)
        self.center, self.scale, self.columns = c.tolist(), np.where(s > 0, s, 1.0).tolist(), list(columns)
        return self

    def transform(self, df):
        return (df[self.columns].to_numpy(dtype=float) - np.array(self.center)) / np.array(self.scale)

    def save(self, path):
        with open(path, "w") as f:
            json.dump({"kind": self.kind, "center": self.center, "scale": self.scale, "columns": self.columns}, f)

    @classmethod
    def load(cls, path):
        with open(path) as f:
            return cls(**json.load(f))
