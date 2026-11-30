"""Lesson 12.3: the SMOKE TEST run by cd-prod.yml right after a deploy (dev, then prod). If it fails, the
pipeline stops and the ECS deployment is rolled back. It checks what a user would notice first:
  /health 200 | /ready 200 (every family has a model) | /models names a version per family |
  one anomaly score per family comes back as a number | p95 latency of 20 calls < 500 ms
Run:  python -m scripts.smoke_test https://pdm-dev-api.example.com      (PDM_API_KEY in the environment)
      python -m scripts.smoke_test http://localhost:8000
"""
import os
import statistics
import sys
import time

import httpx

from schemas.features.contract import load_contract

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
h = {"X-API-Key": os.environ.get("PDM_API_KEY", "")}
fails = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        fails.append(name)


with httpx.Client(base_url=base, headers=h, timeout=10) as c:
    check("/health", c.get("/health").status_code == 200)
    r = c.get("/ready")
    check("/ready", r.status_code == 200, "" if r.status_code == 200 else r.text[:200])
    fams = c.get("/models").json()["families"]
    for fam, m in fams.items():
        check(f"model {fam}", bool(m["anomaly"]), f"{m['anomaly']} | rul {m['rul'] and m['rul']['version']}")
        feats = {f: v for f, v in load_contract(fam).neutral_defaults.items()}
        s = c.post("/v1/score/anomaly", json={"equipment_id": f"{fam}_999", "features": feats})
        check(f"score {fam}", s.status_code == 200 and isinstance(s.json().get("anomaly_score"), float))
    t = []
    for _ in range(20):
        s = time.perf_counter()
        c.post("/v1/score/anomaly", json={"equipment_id": "pump_999", "features": {}})
        t.append((time.perf_counter() - s) * 1000)
    p95 = statistics.quantiles(t, n=20)[-1]
    check("p95 latency < 500 ms", p95 < 500, f"{p95:.0f} ms")
print("SMOKE TEST", "PASSED" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
