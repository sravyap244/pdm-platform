"""Lesson 9.2: choose the alert threshold by COST, not by habit (experiment X19).

The AE threshold was p99 of healthy validation errors. Why p99 and not p95 or p99.5? It's a business trade:
  lower threshold  -> more failures caught, earlier, but more false alarms
  higher threshold -> fewer false alarms, more missed failures
total cost = missed failures x COST_MISS + false alarm episodes x COST_FA
COST_MISS = 100 units (an unplanned breakdown: lost production, rush parts, possible damage)
COST_FA   = 5 / 10 / 20 / 50 units (a technician's visit; depends on the plant) -> we sweep it.
Units are relative: ask the plant for real numbers; the method stays the same.
"""
import numpy as np

from ml.evaluation.events import alert_episodes, event_metrics

QUANTILES = (0.95, 0.97, 0.98, 0.99, 0.995)
COST_MISS = 100
COST_FA = (5, 10, 20, 50)


def sweep(val_errors, test, failures, period, n_machines, quantiles=QUANTILES, cost_fa=COST_FA):
    """val_errors: healthy validation reconstruction errors. test: equipment_id, window_start, err."""
    rows = []
    for q in quantiles:
        thr = float(np.quantile(val_errors, q))
        ev = event_metrics(alert_episodes(test.assign(score=test.err / thr)), failures, *period, n_machines)
        missed = ev["failures"] - ev["detected"]
        costs = {c: missed * COST_MISS + ev["false_alarm_episodes"] * c for c in cost_fa}
        rows.append({"quantile": q, "threshold": thr, **ev, "missed": missed, "cost": costs})
    # ties (same cost) -> prefer the longer lead time (earlier warning), then the higher quantile (fewer alerts)
    best = {c: min(rows, key=lambda r: (r["cost"][c], -(r["median_lead_h"] or 0), -r["quantile"]))["quantile"]
            for c in cost_fa}
    return rows, best
