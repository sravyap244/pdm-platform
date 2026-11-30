"""Lesson 10.5 helper: inject realistic DRIFT into feature rows, so drift detection and retraining policies can
be tested against a known truth (experiments X43, X44). Same idea as the simulator's faults: we decide what
went wrong, then check whether the monitoring notices.

Scenarios (each is something that really happens in plants):
  temp_offset       temperature sensor replaced / recalibrated: +2 degC on every reading
  vib_gain          vibration sensor replaced with a more sensitive one: every vibration value x1.15
  vib_wear_ramp     slow fleet-wide change (new lubricant supplier, worn couplings): vibration +0% -> +15% over 7 days
  load_shift        new product mix: motor current +6% (machines work harder, nothing is broken)
  pressure_missing  pipeline bug: the pressure field disappears for 40% of minutes -> neutral default (7.8)

The per-machine baseline z features (7.7) are computed against a 30-day baseline, so for the first weeks
after a change they move too: z shift = raw shift / that machine's baseline std. We apply that, which is
what the live system would see until the baseline catches up.
"""
import numpy as np
import pandas as pd

SCENARIOS = ("temp_offset", "vib_gain", "vib_wear_ramp", "load_shift", "pressure_missing")
VIB_COLS = ("vibration_mean", "vibration_std", "vibration_min", "vibration_max")


def baseline_std(rows, col):
    h = rows[(rows.split == "train") & (rows.rul_hours >= 120)]
    return h.groupby("equipment_id")[col].std().clip(lower=1e-6)


def _shift(df, col, delta, stds):
    if col not in df:
        return
    df[col] = df[col] + delta
    zc = f"{col}_z"
    if zc in df and stds is not None and col in stds:
        df[zc] = df[zc] + delta / df.equipment_id.map(stds[col]).to_numpy()


def inject(df, scenario, start=None, machines=None, stds=None, rng=None, neutral=None):
    """Return a copy of df with the drift applied to rows at/after `start` on `machines` (default: all)."""
    out = df.copy()
    m = np.ones(len(out), bool)
    if start is not None:
        m &= (out.window_start >= start).to_numpy()
    if machines is not None:
        m &= out.equipment_id.isin(machines).to_numpy()
    if not m.any():
        return out
    sub = out[m].copy()
    if scenario == "temp_offset":
        _shift(sub, "temperature_mean", 2.0, stds)
    elif scenario in ("vib_gain", "vib_wear_ramp"):
        if scenario == "vib_gain":
            factor = np.full(len(sub), 1.15)
        else:
            t0 = start if start is not None else sub.window_start.min()
            days = (sub.window_start - t0).dt.total_seconds().to_numpy() / 86400
            factor = 1 + 0.15 * np.clip(days / 7, 0, 1)
        for c in VIB_COLS:
            if c in sub:
                delta = sub[c].to_numpy() * (factor - 1)
                _shift(sub, c, delta, stds if c == "vibration_mean" else None)
    elif scenario == "load_shift":
        if "motor_current_mean" in sub:
            _shift(sub, "motor_current_mean", sub.motor_current_mean.to_numpy() * 0.06, stds)
    elif scenario == "pressure_missing":
        rng = rng or np.random.default_rng(0)
        hit = rng.random(len(sub)) < 0.40
        for c, v in (neutral or {}).items():
            if c.startswith("pressure") and c in sub:
                sub.loc[hit, c] = v
    else:
        raise ValueError(scenario)
    for c in sub.columns:                      # write back only the numeric feature columns
        if pd.api.types.is_float_dtype(out[c]):
            out.loc[m, c] = sub[c].to_numpy()
    return out


def stds_for(rows):
    cols = [c for c in ("temperature_mean", "vibration_mean", "motor_current_mean", "pressure_mean") if c in rows]
    return {c: baseline_std(rows, c) for c in cols}
