"""Lesson 4.2: what to do when a feature has NO data (a sensor died, a channel went silent).

Decision from experiment X5 (scripts/dq_experiments.py): NEUTRAL DEFAULT + IMPUTED FLAG.
  - the value is replaced by what a HEALTHY machine of that family shows (so the model sees
    "nothing unusual on this channel" instead of a hole that breaks the math)
  - the feature's name goes into `imputed`, so nobody mistakes a default for a real measurement:
      * the dashboard shows "vibration sensor silent" (a data-quality alert for maintenance)
      * training can drop or down-weight imputed rows (Module 7)
Why not forward-fill: a frozen last value looks perfectly healthy while the machine may be failing,
and nobody can tell it was invented.

Neutral values come from the family's healthy normals (the same numbers the simulator uses).
In Module 7 they are re-computed from REAL healthy training data and stored in the feature contract.
"""
from edge.simulator.machines import SENSORS


def neutral_defaults(family):
    d = {}
    for ch, (normal, wobble) in SENSORS[family].items():
        for stat in ("mean", "min", "max", "last"):
            d[f"{ch}_{stat}"] = float(normal)
        d[f"{ch}_std"] = float(wobble)
    if "vibration" in SENSORS[family]:
        d["vib_rms"] = float(SENSORS[family]["vibration"][0])
        d["vib_kurtosis"] = 3.0                                       # what pure noise gives
        d["vib_1x_mean"] = 0.6 * float(SENSORS[family]["vibration"][0])   # healthy band levels (7.3)
        d["vib_2x_mean"] = 0.2 * float(SENSORS[family]["vibration"][0])
        d["vib_crest"] = 2.0                                          # healthy peak / RMS, roughly
        d["band_2x_1x"] = 0.2 / 0.6
    normals = {ch: n for ch, (n, w) in SENSORS[family].items()}
    if "motor_current" in normals and "load" in normals:
        d["current_per_load"] = normals["motor_current"] / normals["load"]
    if "pressure" in normals:
        d["pressure_cv"] = SENSORS[family]["pressure"][1] / normals["pressure"]
    if "belt_speed" in normals:
        d["belt_cv"] = SENSORS[family]["belt_speed"][1] / normals["belt_speed"]
    return d


def fill_missing(family, features):
    """Returns (filled_features, imputed_names). Counters (n_rows, n_bad) are never imputed."""
    defaults = neutral_defaults(family)
    filled, imputed = dict(features), []
    for name, value in features.items():
        if value is None and name in defaults:
            filled[name] = defaults[name]
            imputed.append(name)
    return filled, sorted(imputed)
