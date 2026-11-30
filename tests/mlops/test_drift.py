"""Unit tests for drift detection (Module 10.5). Run:  python -m pytest tests/mlops -q"""
import numpy as np
import pandas as pd

from ml.monitoring.drift import build_reference, drift_report, psi_kl, status


def _df(x):
    return pd.DataFrame({"f": x})


def test_same_distribution_is_stable():
    rng = np.random.default_rng(0)
    ref = build_reference(_df(rng.normal(0, 1, 20000)), ["f"])
    rep = drift_report(ref, _df(rng.normal(0, 1, 5000)), ["f"])
    assert rep.psi[0] < 0.02 and rep.status[0] == "ok"


def test_shift_is_detected():
    rng = np.random.default_rng(1)
    ref = build_reference(_df(rng.normal(0, 1, 20000)), ["f"])
    rep = drift_report(ref, _df(rng.normal(1.0, 1, 5000)), ["f"])
    assert rep.psi[0] > 0.25 and rep.status[0] == "act"


def test_calibrated_limit_wins_over_textbook():
    assert status(0.4, 0.0) == "act"
    assert status(0.4, 0.0, limit=0.9) == "ok"
    assert status(1.0, 0.0, limit=0.9) == "act"


def test_constant_feature_and_nans_do_not_crash():
    ref = build_reference(_df(np.full(1000, 0.3)), ["f"])
    psi, kl = psi_kl(ref["f"], np.array([0.3] * 50 + [np.nan] * 10))
    assert psi < 0.01
