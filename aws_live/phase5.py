"""Phase 5 driver (laptop): the API on ECS behind a load balancer, alerts -> EventBridge -> SAP + e-mail.
  python -m aws_live.phase5 prepare          robust-z baselines -> models/<family>/robust_z.json (BEFORE 'up 5')
  python -m aws_live.phase5 wait             wait until the load balancer says the API is healthy (~5 min)
  python -m aws_live.phase5 smoke            /health, /ready, /models, one anomaly score through the internet
  python -m aws_live.phase5 replay           48 h of one pump before a real failure -> alerts -> SAP + e-mail
  python -m aws_live.phase5 orders           the PM03 work orders the alerts opened in the mock SAP
  python -m aws_live.phase5 close <wo_id>    the technician closes one (close code F04)
Options: --family pump   --url http://localhost:8000 --key test  (to try the same commands against a local API)
"""
import argparse
import json
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

from aws_live.common import session

S = session()


def api_url():
    lb = S.client("elbv2").describe_load_balancers(Names=["pdm-api"])["LoadBalancers"][0]
    return f"http://{lb['DNSName']}"


def api_key():
    return S.client("secretsmanager").get_secret_value(SecretId="pdm/api-key")["SecretString"]


def call(a, method, path, body=None, timeout=60):
    req = urllib.request.Request(a.url + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-API-Key": a.key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def prepare(a):
    from ml.data.datasets import family_dataset, healthy_train_val
    from schemas.raw_contract import FAMILY_CHANNELS
    for fam in FAMILY_CHANNELS:                         # same maths as serving/model_store._robust_z
        rows, _, feats = family_dataset(fam)
        tr, va = healthy_train_val(rows, feats)
        med = np.median(tr[feats].to_numpy(float), 0)
        mad = np.median(np.abs(tr[feats].to_numpy(float) - med), 0) * 1.4826
        mad = np.where(mad > 0, mad, 1.0)
        thr = float(np.quantile(np.max(np.abs(va[feats].to_numpy(float) - med) / mad, 1), 0.99))
        out = {"family": fam, "features": feats, "median": med.tolist(), "mad": mad.tolist(), "threshold": thr}
        with open(f"models/{fam}/robust_z.json", "w") as f:
            json.dump(out, f)
        print(f"models/{fam}/robust_z.json  ({len(feats)} features, threshold {thr:.2f})")


def wait(a):
    for i in range(40):
        try:
            code, body = call(a, "GET", "/health", timeout=10)
        except Exception as e:                           # noqa: BLE001 - DNS not ready yet, connection refused ...
            code, body = None, str(e)[:80]
        print(f"  {time.strftime('%H:%M:%S')}  /health -> {code} {body if code != 200 else ''}")
        if code == 200:
            print("API is up:", a.url + "/docs")
            return
        time.sleep(30)
    print("not healthy after 20 min: look at CloudWatch -> Log groups -> /pdm/api")


def smoke(a):
    print("URL:", a.url)
    for path in ("/health", "/ready"):
        print(f"GET {path:8s} ->", *call(a, "GET", path))
    code, m = call(a, "GET", "/models")
    print("GET /models   ->", code)
    for fam, x in (m.get("families", {}) if isinstance(m, dict) else {}).items():
        an = x["anomaly"] or {}
        print(f"   {fam:20s} anomaly {an.get('kind')}:{an.get('version')} ({an.get('source')}) | mode {x['mode']}")
    if isinstance(m, dict) and m.get("errors"):
        print("   errors:", m["errors"])
    from ml.data.datasets import family_dataset
    rows, _, feats = family_dataset(a.family)
    r = rows[(rows.split == "test") & (rows.rul_hours >= 168)].iloc[0]
    body = {"equipment_id": r.equipment_id, "features": {f: float(r[f]) for f in feats}}
    print("POST /v1/score/anomaly (a healthy minute) ->", *call(a, "POST", "/v1/score/anomaly", body))
    print("same call WITHOUT the API key ->", call(argparse.Namespace(url=a.url, key="wrong"), "POST",
                                                    "/v1/score/anomaly", body)[0], "(401 = the key is enforced)")


def replay(a):
    """One machine, 48 h before a real failure until it is repaired: scored every 5th minute like the stream."""
    from batch import lake_io
    from ml.data.datasets import family_dataset
    from ml.evaluation.evaluate import FAILURES
    rows, w, feats = family_dataset(a.family, stride=5)
    test = rows[rows.split == "test"].sort_values("window_start")
    fails = lake_io.read(FAILURES)
    fails = fails[fails.equipment_id.isin(test.equipment_id.unique())
                  & (fails.failure_ts >= test.window_start.min() + pd.Timedelta(hours=48))
                  & (fails.failure_ts <= test.window_start.max())].sort_values("failure_ts")
    if fails.empty:
        raise SystemExit(f"no failure inside the {a.family} test period")
    f = fails.iloc[0]
    eq, t0, t1 = f.equipment_id, f.failure_ts - pd.Timedelta(hours=48), f.repaired_ts + pd.Timedelta(hours=2)
    m = test[(test.equipment_id == eq) & (test.window_start >= t0) & (test.window_start <= t1)]
    te = (w["split"] == "test") & (w["equipment_id"] == eq)
    order = np.argsort(w["end_ts"][te])
    ends, X = w["end_ts"][te][order], w["X"][te][order]
    print(f"replaying {eq}: {len(m)} minutes from {t0:%d %b %H:%M} to {t1:%d %b %H:%M} "
          f"(failure {f.failure_ts:%d %b %H:%M}, repaired {f.repaired_ts:%H:%M}) -> {a.url}")
    todo, n, alerts, t_start = [], 0, [], time.perf_counter()
    for k, r in enumerate(m.itertuples(index=False)):
        ts = r.window_start
        while todo and todo[0][0] <= ts:                # technician / SAP answers that are due
            _, aid, verdict = todo.pop(0)
            code, res = call(a, "POST", f"/v1/alerts/{aid}/feedback", {"verdict": verdict, "technician": "tech-07"})
            print(f"  {ts:%d %b %H:%M}  feedback {verdict:9s} on {aid} -> {code} status {res.get('status') if isinstance(res, dict) else res}")
        body = {"equipment_id": eq, "ts": ts.isoformat(), "features": {c: float(getattr(r, c)) for c in feats},
                "in_planned_maintenance": bool(f.failure_ts <= ts <= f.repaired_ts)}
        if k % 3 == 0:                                  # RUL every 15 minutes from the last 60 minutes
            i = np.searchsorted(ends, ts.value, side="right") - 1
            if i >= 0 and ts.value - ends[i] <= 10 * 60 * 10**9:
                body["sequence"] = [dict(zip(feats, map(float, row))) for row in X[i]]
        code, res = call(a, "POST", "/v1/ingest", body)
        n += 1
        if code != 200:
            print(f"  {ts:%d %b %H:%M}  ingest -> {code} {res}")
            continue
        for al in res["new_alerts"]:
            alerts.append(al)
            print(f"  {ts:%d %b %H:%M}  ALERT {al['severity']:8s} {al['rule_id']:20s} score {al['anomaly_score']} "
                  f"RUL p10 {al['rul_p10'] and round(al['rul_p10'], 1)} -> {al['sent_to']}")
            if al["severity"] in ("HIGH", "CRITICAL"):  # technician inspects 1 h later and finds the fault
                todo += [(ts + pd.Timedelta(hours=1), al["alert_id"], "confirmed"),
                         (f.repaired_ts, al["alert_id"], "repaired")]
                todo.sort(key=lambda x: x[0])
    secs = time.perf_counter() - t_start
    print(f"\n{n} requests in {secs:.0f} s ({secs / max(n, 1) * 1000:.0f} ms each over the internet) | "
          f"{len(alerts)} alerts | lead time of the first HIGH/CRITICAL: "
          + next((f"{(f.failure_ts - pd.Timestamp(x['prediction_time'])).total_seconds() / 3600:.1f} h"
                  for x in alerts if x["severity"] in ("HIGH", "CRITICAL")), "none"))
    print("Next: check your e-mail, then  python -m aws_live.phase5 orders")


def sap(payload):
    r = S.client("lambda").invoke(FunctionName="pdm-sap-mock", Payload=json.dumps(payload).encode())
    return json.loads(r["Payload"].read())


def orders(a):
    pm03 = [w for w in sap({"action": "list"})["orders"] if w["order_type"] == "PM03"]
    print(f"{len(pm03)} predictive (PM03) work orders in the mock SAP:")
    for w in pm03:
        print(f"  {w['wo_id']:38s} {w['equipment_id']:12s} {w['status']:7s} opened {w['malfunction_start']}  "
              f"{(w.get('description') or '')[:60]}")


def close(a):
    w = sap({"action": "close", "wo_id": a.wo_id, "close_code": "F04", "root_cause": "confirmed by inspection"})
    print("closed:", w.get("wo_id"), w.get("status"), w.get("close_code"), "| it goes into tonight's SAP export -> labels")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["prepare", "wait", "smoke", "replay", "orders", "close"])
    ap.add_argument("wo_id", nargs="?")
    ap.add_argument("--family", default="pump")
    ap.add_argument("--url")
    ap.add_argument("--key")
    a = ap.parse_args()
    if a.action in ("wait", "smoke", "replay"):
        a.url = a.url or api_url()
        a.key = a.key or api_key()
    {"prepare": prepare, "wait": wait, "smoke": smoke, "replay": replay, "orders": orders, "close": close}[a.action](a)