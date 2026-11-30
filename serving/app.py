"""Lesson 11.1: the prediction API (FastAPI). The 12 endpoints:

  ops      GET  /health                    process alive (the load balancer's liveness check)
           GET  /ready                     models loaded for every family (readiness: send traffic?)
           GET  /models                    which version serves each family, and from where (champion ...)
           POST /admin/reload              re-read the registry after promote / rollback, swap atomically
           GET  /metrics                   Prometheus counters + latency (CloudWatch / Grafana scrape it)
  predict  POST /v1/score/anomaly          one machine minute -> anomaly score (pure, no side effects)
           POST /v1/predict/rul            60 minutes -> RUL p10 / p50 (pure)
           POST /v1/score/batch            many machines at once (dashboards, backfills)
  operate  POST /v1/ingest                 the STREAM path: score + RUL + rules + dispatch + prediction event
           GET  /v1/machines/{id}/status   latest score, RUL, open alerts of one machine (the dashboard tile)
           GET  /v1/alerts                 open / acked / closed alerts, filter by severity, family
           POST /v1/alerts/{id}/feedback   the technician's answer: confirmed | no_fault_found | inconclusive,
                                           and "repaired" when the work order is closed (SAP sends it)

Design choices:
  - pure endpoints vs /v1/ingest: scoring never has side effects, so it is safe to retry and to call from
    anywhere; only ingest creates alerts and messages (idempotent per alert + channel, 11.3).
  - API key header (X-API-Key, from PDM_API_KEY) on /v1 and /admin; on AWS: API Gateway / ALB + IAM in front.
  - every answer names the model versions used: an alert must be traceable to the exact model (audit, 10.3).
  - prediction events (every alert) go to data/lake/gold/prediction_events (Delta), where Module 5's outcome
    job joins them to work orders and failures -> precision in production.
Run:  uvicorn serving.app:app --port 8000            then open http://localhost:8000/docs
"""
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from alerts.dispatch import Dispatcher
from alerts.rule_engine import RuleEngine
from serving.model_store import SEQ_LEN, ModelStore, family_of

EVENTS = "data/lake/gold/prediction_events"
STORE, ENGINE, DISPATCH = ModelStore(), None, None
LATEST, METRICS, PENDING_EVENTS = {}, defaultdict(float), []


@asynccontextmanager
async def lifespan(_app):
    """Start-up: load models (compiled + warmed up), rules, the outbox. Shutdown: write pending events."""
    global ENGINE, DISPATCH
    STORE.load()
    ENGINE, DISPATCH = RuleEngine(), Dispatcher()
    yield
    flush_events()


app = FastAPI(title="PdM prediction API", version="1.0", lifespan=lifespan)


def require_key(x_api_key: Optional[str] = Header(default=None)):
    key = os.environ.get("PDM_API_KEY")
    if key and x_api_key != key:
        raise HTTPException(401, "missing or wrong X-API-Key")


@app.middleware("http")
async def timing(request, call_next):
    t = time.perf_counter()
    resp = await call_next(request)
    path = request.scope.get("route").path if request.scope.get("route") else request.url.path
    METRICS[f'requests_total{{path="{path}",status="{resp.status_code}"}}'] += 1
    METRICS[f'latency_ms_sum{{path="{path}"}}'] += (time.perf_counter() - t) * 1000
    return resp


# ---- request / response shapes ---------------------------------------------------------------------------
class Minute(BaseModel):
    equipment_id: str
    ts: Optional[datetime] = None
    features: dict[str, Optional[float]]


class Sequence(BaseModel):
    equipment_id: str
    minutes: list[dict[str, Optional[float]]] = Field(..., description=f"exactly {SEQ_LEN} minutes, oldest first")


class Ingest(Minute):
    sequence: Optional[list[dict[str, Optional[float]]]] = None
    machine_state: Literal["running", "idle"] = "running"
    in_planned_maintenance: bool = False


class Feedback(BaseModel):
    verdict: Literal["confirmed", "no_fault_found", "inconclusive", "repaired"]
    technician: str
    note: str = ""


# ---- ops ---------------------------------------------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    missing = [f for f in STORE.families if f not in STORE.anomaly]
    if missing:
        raise HTTPException(503, {"not_ready": missing, "errors": STORE.errors})
    return {"ready": True, "rules_version": ENGINE.version}


@app.get("/models")
def models():
    return STORE.summary()


@app.post("/admin/reload", dependencies=[Depends(require_key)])
def reload():
    return STORE.load()


@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    lines = [f"pdm_{k} {v:.3f}" for k, v in sorted(METRICS.items())]
    lines += [f'pdm_alerts_total{{stat="{k}"}} {v}' for k, v in ENGINE.stats.items()]
    return "\n".join(lines) + "\n"


# ---- predict (pure) ---------------------------------------------------------------------------------------
def _family(eq):
    try:
        return family_of(eq)
    except KeyError as e:
        raise HTTPException(404, str(e))


def _anomaly(eq, features):
    fam = _family(eq)
    if fam not in STORE.anomaly:
        raise HTTPException(503, f"no anomaly model loaded for {fam}")
    s, imputed, m = STORE.score_anomaly(fam, [features])
    return fam, {"equipment_id": eq, "anomaly_score": round(float(s[0]), 4), "above_threshold": bool(s[0] > 1),
                 "imputed": imputed[0], "model": f"{m.kind}:{m.version}"}


@app.post("/v1/score/anomaly", dependencies=[Depends(require_key)])
def score_anomaly(req: Minute):
    return _anomaly(req.equipment_id, req.features)[1]


@app.post("/v1/predict/rul", dependencies=[Depends(require_key)])
def predict_rul(req: Sequence):
    fam = _family(req.equipment_id)
    if len(req.minutes) != SEQ_LEN:
        raise HTTPException(422, f"need exactly {SEQ_LEN} minutes, got {len(req.minutes)}")
    p10, p50, m = STORE.predict_rul(fam, [req.minutes])
    if m is None:
        return {"equipment_id": req.equipment_id, "mode": "anomaly-only", "rul_p10_h": None,
                "reason": "no RUL model has passed the release gates for this family"}
    return {"equipment_id": req.equipment_id, "rul_p10_h": round(float(p10[0]), 1),
            "rul_p50_h": None if p50 is None else round(float(p50[0]), 1), "capped_at_h": 168,
            "model": f"lstm:{m.version}"}


@app.post("/v1/score/batch", dependencies=[Depends(require_key)])
def score_batch(reqs: list[Minute]):
    by_fam = defaultdict(list)
    for r in reqs:
        by_fam[_family(r.equipment_id)].append(r)
    out = []
    for fam, rs in by_fam.items():                      # one model call per family, not per machine
        s, imputed, m = STORE.score_anomaly(fam, [r.features for r in rs])
        out += [{"equipment_id": r.equipment_id, "anomaly_score": round(float(x), 4), "above_threshold": bool(x > 1),
                 "imputed": im, "model": f"{m.kind}:{m.version}"} for r, x, im in zip(rs, s, imputed)]
    return out


# ---- operate (side effects) -------------------------------------------------------------------------------
def ingest_minute(req: Ingest):
    ts = req.ts or datetime.now(timezone.utc)
    fam, a = _anomaly(req.equipment_id, req.features)
    p10 = p50 = None
    versions = {"anomaly": a["model"]}
    if req.sequence and len(req.sequence) == SEQ_LEN:
        r10, r50, m = STORE.predict_rul(fam, [req.sequence])
        if m is not None:
            p10, p50 = float(r10[0]), (None if r50 is None else float(r50[0]))
            versions["rul"] = f"lstm:{m.version}"
    n_feat = len(STORE.contracts[fam].feature_order)
    ev = {"equipment_id": req.equipment_id, "family": fam, "ts": ts, "anomaly_score": a["anomaly_score"],
          "rul_p10": p10, "rul_p50": p50, "imputed_share": len(a["imputed"]) / n_feat, "machine_state": req.machine_state,
          "in_planned_maintenance": req.in_planned_maintenance, "model_versions": versions}
    new = ENGINE.evaluate(ev)
    sent = {}
    for al in new:
        sent[al.alert_id] = DISPATCH.send(al, ENGINE.channels(al.severity))
        PENDING_EVENTS.append(al)
    LATEST[req.equipment_id] = {**ev, "ts": ts.isoformat(), "imputed": a["imputed"]}
    return {**LATEST[req.equipment_id], "new_alerts": [{**x.to_dict(), "sent_to": sent[x.alert_id]} for x in new]}


@app.post("/v1/ingest", dependencies=[Depends(require_key)])
def ingest(req: Ingest):
    return ingest_minute(req)


@app.get("/v1/machines/{equipment_id}/status", dependencies=[Depends(require_key)])
def machine_status(equipment_id: str):
    if equipment_id not in LATEST:
        raise HTTPException(404, f"no data for {equipment_id} yet")
    open_alerts = [a.to_dict() for a in ENGINE.alerts.values() if a.equipment_id == equipment_id and a.status != "CLOSED"]
    return {**LATEST[equipment_id], "open_alerts": open_alerts}


@app.get("/v1/alerts", dependencies=[Depends(require_key)])
def list_alerts(status: Optional[str] = "OPEN", severity: Optional[str] = None, family: Optional[str] = None):
    out = [a.to_dict() for a in ENGINE.alerts.values()
           if (status is None or a.status == status) and (severity is None or a.severity == severity)
           and (family is None or a.family == family)]
    return sorted(out, key=lambda a: a["prediction_time"], reverse=True)


@app.post("/v1/alerts/{alert_id}/feedback", dependencies=[Depends(require_key)])
def feedback(alert_id: str, fb: Feedback):
    if alert_id not in ENGINE.alerts:
        raise HTTPException(404, "unknown alert")
    last = LATEST.get(ENGINE.alerts[alert_id].equipment_id, {}).get("ts")      # replay: the machine's clock
    a = ENGINE.feedback(alert_id, fb.verdict, datetime.fromisoformat(last) if last else datetime.now(timezone.utc))
    METRICS[f'feedback_total{{verdict="{fb.verdict}"}}'] += 1
    PENDING_EVENTS.append(a)
    return a.to_dict()


def flush_events():
    """Write alerts (new + changed) to the Delta table prediction_events (merge on alert_id: idempotent)."""
    if not PENDING_EVENTS:
        return 0
    import pandas as pd
    from batch import lake_io
    rows = {a.alert_id: a.to_dict() for a in PENDING_EVENTS}
    df = pd.DataFrame(rows.values())
    for c in ("prediction_time", "last_seen"):
        df[c] = pd.to_datetime(df[c], utc=True)
    df["model_versions"] = df.model_versions.map(lambda d: ";".join(f"{k}={v}" for k, v in d.items()))
    df["rules_version"] = ENGINE.version
    for c in ("anomaly_score", "rul_p10"):
        df[c] = df[c].astype(float)
    if os.environ.get("PDM_DISPATCH", "dry-run") != "live":
        df["work_order_id"] = None       # dry run: SAP never saw these numbers, so outcomes use failures (5.5)
    for c in ("work_order_id", "feedback"):
        df[c] = df[c].astype("string")
    lake_io.merge(EVENTS, df, ["alert_id"], update=True)
    PENDING_EVENTS.clear()
    return len(df)
