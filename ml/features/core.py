"""Lesson 3.6 (+4.2, 4.3): the SHARED feature math (Rule 2: one code path = no training/serving skew).

One minute of Silver rows for one machine -> one dict of numbers.
The SAME function is called by:
  - Gold streaming (Spark, via mapInPandas)        -> Lesson 3.5
  - training, when features are rebuilt offline     -> Module 7-8
  - the online store / API at serving time          -> Lesson 3.7, Module 11
Never copy this math somewhere else: import it.

What is computed now (generic, per channel the family has):
  <ch>_mean, <ch>_std, <ch>_min, <ch>_max, <ch>_last
  vib_rms, vib_kurtosis (vibration families only): shape of the shaking, spikes = bearing knocks

Bad values (Lesson 4.3, experiment X7 = "NULL + reason"):
  a reading flagged out_of_range:<channel>=... loses ONLY that channel's value (set to NaN);
  its other channels are still used. n_bad = readings with any issue.
Missing values (Lesson 4.2, experiment X5) are NOT filled here: a channel with fewer than MIN_VALID real
values in the minute gives None for all its features.
  Filling + the imputed flag happens in ml/features/missing.py, after this function.
"""
import numpy as np
import pandas as pd

from ml.features.domain import domain_features
from schemas.raw_contract import FAMILY_CHANNELS

MIN_VALID = 30     # X2: a channel needs >= 30 real values in the minute, else its features are None (-> imputed)


def _num(x):
    """NaN / None -> None, numpy float -> plain float (so it can go into JSON, Delta, Redis)."""
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)


def _null_bad_values(rows):
    """X7: blank out only the channel named in each out_of_range issue. Returns (rows, n_bad)."""
    rows = rows.copy()
    if "dq_issues" not in rows.columns:
        return rows, 0
    n_bad = 0
    for i, issues in zip(rows.index, rows["dq_issues"]):
        if issues is None or len(issues) == 0:
            continue
        n_bad += 1
        for issue in issues:
            if issue.startswith("out_of_range:"):
                channel = issue.split(":", 1)[1].split("=", 1)[0]
                if channel in rows.columns:
                    rows.at[i, channel] = np.nan
    return rows, n_bad


def minute_features(family, rows):
    """rows: pandas DataFrame of ONE machine's Silver rows for ONE window (columns = channels,
    ts_device, dq_issues). Returns {feature_name: float or None}."""
    rows, n_bad = _null_bad_values(rows.sort_values("ts_device"))
    f = {"n_rows": float(len(rows)), "n_bad": float(n_bad)}
    for ch in FAMILY_CHANNELS[family]:
        s = pd.to_numeric(rows[ch], errors="coerce").dropna() if ch in rows.columns else pd.Series(dtype=float)
        if len(s) < MIN_VALID:                 # too few real values: a mean of 3 readings is not trustworthy
            s = s.iloc[0:0]
        f[f"{ch}_mean"] = _num(s.mean()) if len(s) else None
        f[f"{ch}_std"] = _num(s.std(ddof=0)) if len(s) > 1 else None
        f[f"{ch}_min"] = _num(s.min()) if len(s) else None
        f[f"{ch}_max"] = _num(s.max()) if len(s) else None
        f[f"{ch}_last"] = _num(s.iloc[-1]) if len(s) else None
    if "vibration" in FAMILY_CHANNELS[family]:
        v = pd.to_numeric(rows["vibration"], errors="coerce").dropna().to_numpy() \
            if "vibration" in rows.columns else np.array([])
        v = v if len(v) >= MIN_VALID else v[:0]
        f["vib_rms"] = _num(np.sqrt(np.mean(v ** 2))) if len(v) else None
        f["vib_kurtosis"] = _num(pd.Series(v).kurt() + 3) if len(v) > 3 else None   # 3 = normal noise
        for band in ("vib_1x", "vib_2x"):           # raw.v2 edge bands (Lesson 7.3); None for raw.v1 boxes
            b = pd.to_numeric(rows[band], errors="coerce").dropna() if band in rows.columns else pd.Series(dtype=float)
            f[f"{band}_mean"] = _num(b.mean()) if len(b) >= MIN_VALID else None
    f.update({k: _num(float(v)) for k, v in domain_features(family, f).items()})   # Lesson 7.1
    return f
