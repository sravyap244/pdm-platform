"""Rule 2 check: the vectorised history features must equal ml/features/core.py on the same readings.
Run:  python -m pytest tests/parity -q      (or: python -m tests.parity.test_history_parity)"""
import numpy as np
import pandas as pd

from edge.simulator.history import band_minutes, features_minutes, fault_minutes
from edge.simulator.machines import SENSORS
from ml.features.core import minute_features


def test_history_features_match_core():
    rng = np.random.default_rng(0)
    for family in SENSORS:
        n = 20
        r = {ch: normal + rng.normal(0, wobble, (n, 60)) for ch, (normal, wobble) in SENSORS[family].items()}
        mode = np.array(["bearing_wear" if "vibration" in r else "overheating"] * n)
        sev = np.linspace(0, 1, n)
        r = fault_minutes(r, mode, sev, rng)
        if "vibration" in r:
            r |= band_minutes(SENSORS[family]["vibration"][0], np.array(["degrading"] * n), mode, sev, rng)
        vec = features_minutes(family, r)
        for i in range(n):
            rows = pd.DataFrame({ch: r[ch][i] for ch in r} | {"ts_device": range(60), "dq_issues": [[]] * 60})
            one = minute_features(family, rows)
            for name, value in one.items():
                assert value is not None and np.isclose(value, vec[name][i], rtol=1e-9, atol=1e-9), (family, name)


if __name__ == "__main__":
    test_history_features_match_core()
    print("history features == core.minute_features for every family: OK")
