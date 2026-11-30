"""API contract tests (11.1) with fake models: no TensorFlow, no data needed. Run:  python -m pytest tests/serving -q"""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from serving import app as api
from serving.model_store import Loaded
from schemas.features.contract import load_contract


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PDM_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setattr("alerts.dispatch.OUTBOX", tmp_path / "outbox")
    c = load_contract("pump")
    n = len(c.feature_order)

    def fake_load():
        api.STORE.families = ["pump"]
        api.STORE.contracts = {"pump": c}
        api.STORE.anomaly = {"pump": Loaded("pump", "robust_z", "test", "baseline", None,
                                            np.zeros(n, "float32"), np.ones(n, "float32"), 10.0)}
        api.STORE.rul, api.STORE.errors = {}, {}
    monkeypatch.setattr(api.STORE, "load", fake_load)
    monkeypatch.setattr(api, "flush_events", lambda: 0)
    with TestClient(api.app) as cl:
        yield cl, c


def test_health_ready_models(client):
    cl, _ = client
    assert cl.get("/health").json() == {"status": "ok"}
    assert cl.get("/ready").status_code == 200
    assert cl.get("/models").json()["families"]["pump"]["mode"] == "anomaly-only"


def test_score_and_missing_features(client):
    cl, c = client
    r = cl.post("/v1/score/anomaly", json={"equipment_id": "pump_007", "features": {}}).json()
    assert len(r["imputed"]) == len(c.feature_order)       # all missing -> neutral defaults, no crash
    assert cl.post("/v1/score/anomaly", json={"equipment_id": "toaster_001", "features": {}}).status_code == 404


def test_rul_without_model_is_anomaly_only(client):
    cl, c = client
    seq = [{f: 0.0 for f in c.feature_order}] * 60
    assert cl.post("/v1/predict/rul", json={"equipment_id": "pump_007", "minutes": seq}).json()["mode"] == "anomaly-only"
    assert cl.post("/v1/predict/rul", json={"equipment_id": "pump_007", "minutes": seq[:5]}).status_code == 422


def test_ingest_alert_and_feedback(client):
    cl, c = client
    hot = {f: 1000.0 for f in c.feature_order}
    out = [cl.post("/v1/ingest", json={"equipment_id": "pump_007", "ts": f"2026-02-01T00:{i:02d}:00+00:00",
                                      "features": hot}).json() for i in range(0, 15, 5)]
    alerts = out[-1]["new_alerts"]
    assert alerts and alerts[0]["severity"] == "HIGH" and "sap_work_order" in alerts[0]["sent_to"]
    fb = cl.post(f"/v1/alerts/{alerts[0]['alert_id']}/feedback", json={"verdict": "no_fault_found", "technician": "t1"})
    assert fb.json()["status"] == "CLOSED"
    assert cl.get("/v1/machines/pump_007/status").json()["open_alerts"] == []


def test_api_key(client, monkeypatch):
    cl, _ = client
    monkeypatch.setenv("PDM_API_KEY", "secret")
    assert cl.get("/v1/alerts").status_code == 401
    assert cl.get("/v1/alerts", headers={"X-API-Key": "secret"}).status_code == 200
