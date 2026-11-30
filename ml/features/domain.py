"""Lesson 7.1: DOMAIN features = what a maintenance engineer looks at, built from the minute statistics.

Generic stats (mean, std, ...) describe numbers; domain features describe PHYSICS, so a model needs far
less data to find the pattern:
  current_per_load   amps needed per % of load: a machine working harder for the same job (friction,
                     winding damage, a blunt tool). Families with motor_current + load.
  pressure_cv        pressure std / mean: a leak makes pressure jumpy, not just lower. Families with pressure.
  belt_cv            belt_speed std / mean: a slipping belt jitters. Conveyor.
  vib_crest          vibration max / RMS: short impacts (bearing knocks) raise the peak far above the average.
  band_2x_1x         vib_2x / vib_1x (raw.v2): looseness / misalignment raises 2x much more than 1x, bearing
                     wear doesn't -> tells the KIND of fault apart.
Written with numpy so the same function works on one minute (Gold stream) and on arrays of minutes
(history generator): one formula, two callers, no skew.
"""
import numpy as np

from schemas.raw_contract import FAMILY_CHANNELS


def _get(f, name):
    v = f.get(name)
    return np.asarray(np.nan if v is None else v, dtype=float)


def _ratio(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.abs(b) > 1e-9, a / b, np.nan)


def domain_features(family, f):
    chans = FAMILY_CHANNELS[family]
    out = {}
    if "motor_current" in chans and "load" in chans:
        out["current_per_load"] = _ratio(_get(f, "motor_current_mean"), _get(f, "load_mean"))
    if "pressure" in chans:
        out["pressure_cv"] = _ratio(_get(f, "pressure_std"), _get(f, "pressure_mean"))
    if "belt_speed" in chans:
        out["belt_cv"] = _ratio(_get(f, "belt_speed_std"), _get(f, "belt_speed_mean"))
    if "vibration" in chans:
        out["vib_crest"] = _ratio(_get(f, "vibration_max"), _get(f, "vib_rms"))
        out["band_2x_1x"] = _ratio(_get(f, "vib_2x_mean"), _get(f, "vib_1x_mean"))
    return out
