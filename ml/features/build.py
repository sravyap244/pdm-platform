"""Lesson 7.x: build the full CANDIDATE feature table for one family (training side).

Gold minute features (generic + domain + bands, from core.py)
  + trend: temperature slope over 10 minutes (7.4)
  + per-machine baseline z-scores of the channel means and vib_rms (7.7)
  restricted to RUNNING minutes (7.6), with RUL labels.
Selection (7.11-7.12) picks from these candidates; the result is frozen in the feature contract (7.10).
Serving (Module 11) builds the same columns from Gold rows in Redis + the stored baselines.
"""
import pandas as pd

from ml.data.load import family_frame
from ml.features.baseline import apply_baselines, daily_baselines
from ml.features.regime import running_mask
from ml.features.trends import add_trends
from schemas.raw_contract import FAMILY_CHANNELS

TREND_WINDOW = 10


def z_columns(family):
    cols = [f"{c}_mean" for c in FAMILY_CHANNELS[family]]
    return cols + (["vib_rms"] if "vibration" in FAMILY_CHANNELS[family] else [])


def build_family_table(family, every=5, trend_windows=(TREND_WINDOW,)):
    df, minute_features = family_frame(family, every=1)
    df = df[running_mask(df, family)]
    parts, zc = [], z_columns(family)
    for _, g in df.groupby("equipment_id"):
        g = g.sort_values("window_start").copy()
        g = add_trends(g, "temperature_mean", trend_windows)
        g = apply_baselines(g, daily_baselines(g, zc), zc)
        parts.append(g)
    df = pd.concat(parts, ignore_index=True)
    if every > 1:
        df = df[df.groupby("equipment_id").cumcount() % every == 0]
    trend_cols = [f"temperature_slope_{w}m" for w in trend_windows]
    candidates = minute_features + trend_cols + [f"{c}_z" for c in zc]
    return df.reset_index(drop=True), candidates
