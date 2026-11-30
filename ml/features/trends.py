"""Lessons 7.4-7.5: features that need MORE than one minute: trends, lags, rolling statistics.

They are NOT computed inside the 1-minute Gold window (that would need a second stateful operator in the
stream, Rule 3). Instead they are computed from the last N Gold rows:
  - offline (training): add_trends() / add_lags() / add_rolling() on a machine's sorted Gold rows
  - online (serving):   trend_slope() on the last N minutes read from Redis (Lesson 3.7)
Both use the same formula and the same rules, so there is no skew:
  RIGHT-CLOSED  the value at minute t uses minutes t-N+1 .. t only, never t+1 (point-in-time, 6.5)
  GAP RULE      a gap > 90 s between minutes starts a new segment; nothing is computed across a hole
  MIN POINTS    a slope needs >= 3 minutes, else NaN (-> neutral default + imputed, 4.2)
"""
import numpy as np
import pandas as pd

MAX_GAP_S = 90


def _segments(times):
    gap = times.diff().dt.total_seconds().fillna(0) > MAX_GAP_S
    return gap.cumsum()


def _rolling_slope(y, window):
    """Least-squares slope per minute over the last `window` points (units per minute)."""
    n = y.rolling(window, min_periods=3).count()
    t = pd.Series(np.arange(len(y)), index=y.index, dtype=float).where(y.notna())
    st, sy = t.rolling(window, min_periods=3).sum(), y.rolling(window, min_periods=3).sum()
    stt, sty = (t * t).rolling(window, min_periods=3).sum(), (t * y).rolling(window, min_periods=3).sum()
    with np.errstate(divide="ignore", invalid="ignore"):
        return (n * sty - st * sy) / (n * stt - st * st)


def add_trends(df, col="temperature_mean", windows=(10,)):
    """df: ONE machine, sorted by window_start. Adds <col>_slope_<w>m per window."""
    seg = _segments(df.window_start)
    for w in windows:
        df[f"{col.replace('_mean', '')}_slope_{w}m"] = df.groupby(seg)[col].transform(lambda y: _rolling_slope(y, w))
    return df


def add_lags(df, cols, lags=(1, 5, 15, 60)):
    seg = _segments(df.window_start)
    for c in cols:
        for k in lags:
            df[f"{c}_lag{k}"] = df.groupby(seg)[c].shift(k)
    return df


def add_rolling(df, cols, windows=(15, 60)):
    seg = _segments(df.window_start)
    for c in cols:
        for w in windows:
            g = df.groupby(seg)[c]
            df[f"{c}_roll{w}_mean"] = g.transform(lambda s: s.rolling(w, min_periods=w // 2).mean())
            df[f"{c}_roll{w}_std"] = g.transform(lambda s: s.rolling(w, min_periods=w // 2).std())
    return df


def trend_slope(values, window=10):
    """ONLINE version: values = the machine's last minutes (oldest first), e.g. from Redis."""
    y = pd.Series([np.nan if v is None else v for v in values[-window:]], dtype=float)
    out = _rolling_slope(y, window).iloc[-1] if len(y) else np.nan
    return None if pd.isna(out) else float(out)
