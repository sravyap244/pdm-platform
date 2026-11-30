"""Lesson 7.10: the SERVING side of feature building. Given what serving has at time T:
  - the machine's last Gold minutes (from Redis, Lesson 3.7), oldest first
  - the machine's baseline row for today (from the baselines table, Lesson 7.7)
build the same feature dict the training table has, then vectorize it with the contract.
tests/parity/test_feature_parity.py proves this equals the offline training row (no training/serving skew).
"""
from ml.features.build import TREND_WINDOW
from ml.features.missing import fill_missing
from ml.features.trends import MAX_GAP_S, trend_slope


def online_features(family, last_minutes, baseline_row, z_cols):
    """last_minutes: list of Gold feature dicts (oldest first). Returns the feature dict for the newest minute."""
    # gap rule (7.4): only the minutes after the last hole > 90 s count, same as training
    seg = list(last_minutes)
    for i in range(len(seg) - 1, 0, -1):
        if "window_start" in seg[i] and (seg[i]["window_start"] - seg[i - 1]["window_start"]).total_seconds() > MAX_GAP_S:
            seg = seg[i:]
            break
    newest = dict(seg[-1])
    temps = [m.get("temperature_mean") for m in seg]
    newest[f"temperature_slope_{TREND_WINDOW}m"] = trend_slope(temps, TREND_WINDOW)
    for c in z_cols:
        med, mad = baseline_row.get(f"{c}_med"), baseline_row.get(f"{c}_mad")
        x = newest.get(c)
        newest[f"{c}_z"] = None if None in (x, med, mad) or mad != mad or mad <= 0 else (x - med) / (1.4826 * mad)
    filled, _ = fill_missing(family, newest)          # same neutral defaults as Gold (4.2)
    return filled
