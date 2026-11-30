"""Registry rules (Module 10.2-10.4): stage flow, champion/challenger, rollback. Uses a temporary registry file
and fake model folders, so it runs in seconds without TensorFlow.   Run:  python -m pytest tests/mlops -q"""
import json

import pytest

from ml.registry import registry as R
from schemas.features.contract import load_contract

C = load_contract("pump")


def fake_model(tmp, version, pr_auc):
    d = tmp / "models" / "pump" / "ae" / version
    d.mkdir(parents=True)
    meta = {"family": "pump", "kind": "autoencoder", "version": version, "created_at": "2026-01-01T00:00:00",
            "contract_version": C.version, "order_hash": C.order_hash, "features": list(C.feature_order),
            "threshold_quantile": 0.99, "data": {}}
    ev = {"kind": "autoencoder", "family": "pump", "model_version": version, "order_hash": C.order_hash,
          "rows": {"pr_auc": pr_auc}, "baseline_robust_z": {"pr_auc": 0.80},
          "events": {"detection_rate": 1.0, "false_alarms_per_machine_week": 0.1}}
    (d / "meta.json").write_text(json.dumps(meta))
    (d / "evaluation.json").write_text(json.dumps(ev))
    return d


@pytest.fixture
def reg(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "REGISTRY", tmp_path / "registry.json")
    return tmp_path


def test_release_flow_and_rollback(reg):
    a = fake_model(reg, "v1", 0.95)
    assert R.register(a)[0] == "challenger"
    R.promote("pump", "autoencoder", "v1", "bootstrap")
    b = fake_model(reg, "v2", 0.96)
    assert R.register(b)[0] == "challenger"
    with pytest.raises(ValueError):                       # cannot skip shadow and canary
        R.set_stage("pump", "autoencoder", "v2", "champion", "skip")
    R.set_stage("pump", "autoencoder", "v2", "shadow", "")
    R.set_stage("pump", "autoencoder", "v2", "canary", "")
    R.promote("pump", "autoencoder", "v2", "canary ok")
    assert str(R.champion_path("pump", "autoencoder")).endswith("v2")
    assert R.rollback("pump", "autoencoder", "incident") == "v1"
    assert str(R.champion_path("pump", "autoencoder")).endswith("v1")


def test_gate_failure_and_worse_than_champion_are_rejected(reg):
    R.register(fake_model(reg, "v1", 0.95))
    R.promote("pump", "autoencoder", "v1", "bootstrap")
    assert R.register(fake_model(reg, "v2", 0.70))[0] == "rejected"      # fails PR-AUC >= 0.80
    assert R.register(fake_model(reg, "v3", 0.85))[0] == "rejected"      # passes gates, >5% worse than v1
