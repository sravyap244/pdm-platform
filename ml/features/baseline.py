"""Lesson 7.7: per-machine BASELINE normalisation. EDA (6.3) showed each machine has its own level
(about 3x the minute-to-minute wobble). A model trained on raw values learns "pump_009 runs hot" instead of
"this pump is hotter than ITS normal". Fix: express a feature as a robust z-score against the machine's
own recent normal:
    z = (x - baseline_median) / (1.4826 x baseline_MAD)
Baseline for day d = median over the previous 30 days (d-30 .. d-1) of that machine's daily medians
(and daily MADs), running minutes only. Point-in-time: day d never uses day d or later. A median shrugs
off the few days of degradation inside 30 days, so the baseline doesn't chase the fault.
RESET: after a sensor replacement (an SAP event) the old baseline is wrong; reset_days restarts the window.

The baselines are a TABLE (machine, day, <col>_med, <col>_mad), stored in the lake. Training and serving
both read that table, so the z-score is computed from the same numbers everywhere (no skew).
"""
import numpy as np
import pandas as pd

WINDOW_DAYS = 30
MIN_DAYS = 3


def daily_baselines(df, cols, reset_days=()):
    """df: ONE machine's running minutes. Returns one row per day with <col>_med and <col>_mad."""
    day = df.window_start.dt.floor("D")
    med = df.groupby(day)[cols].median()
    mad = df.groupby(day)[cols].agg(lambda s: (s - s.median()).abs().median())
    block = pd.Series(0, index=med.index)
    for r in reset_days:
        block[block.index >= pd.Timestamp(r, tz="UTC")] += 1
    roll = lambda t: t.groupby(block).transform(lambda s: s.shift(1).rolling(WINDOW_DAYS, min_periods=MIN_DAYS).median())  # noqa: E731
    out = pd.concat([roll(med).add_suffix("_med"), roll(mad).add_suffix("_mad")], axis=1)
    out.index.name = "day"
    return out.reset_index()


def apply_baselines(df, baselines, cols):
    """Adds <col>_z using the baseline row of each minute's day."""
    day = df.window_start.dt.floor("D")
    b = baselines.set_index("day").reindex(day)
    for c in cols:
        mad = b[f"{c}_mad"].to_numpy()
        with np.errstate(divide="ignore", invalid="ignore"):
            df[f"{c}_z"] = (df[c].to_numpy() - b[f"{c}_med"].to_numpy()) / (1.4826 * np.where(mad > 0, mad, np.nan))
    return df
