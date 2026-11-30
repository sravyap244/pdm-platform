"""Lesson 9.1: EVENT metrics: what the maintenance team actually experiences.

Row metrics (PR-AUC) score every minute. But a planner doesn't care about minutes; they care about:
  detected failures    of the real failures in the period, how many had an alert BEFORE they happened
                       (within 7 days before, so the alert could be acted on)
  lead time            hours between the first alert and the failure (enough time to order a part?)
  false alarm events   alert episodes NOT followed by a failure within 7 days (a technician sent for nothing)
  false alarms / machine-week   the number a plant manager tolerates (or not)
An ALERT EPISODE = the score stays above the threshold for PERSIST consecutive rows (3 rows = 15 minutes
here, rows are 5 min apart). Single blips are ignored (Module 4: 3-in-a-row rule). After an episode, a new
one can only start after the score has dropped below the threshold again.
"""
import numpy as np
import pandas as pd

PERSIST = 3
HORIZON = pd.Timedelta(days=7)


def alert_episodes(df, threshold=1.0, persist=PERSIST):
    """df: equipment_id, window_start, score (score/threshold > 1 = above). Returns the start of each episode."""
    out = []
    for eq, g in df.sort_values("window_start").groupby("equipment_id"):
        above = (g.score.to_numpy() > threshold).astype(int)
        run = np.zeros_like(above)
        for i in range(len(above)):
            run[i] = run[i - 1] + 1 if (above[i] and i) else above[i]
        starts = g.window_start.to_numpy()[run == persist]          # the row where the run reaches `persist`
        out += [(eq, pd.Timestamp(s)) for s in starts]
    return pd.DataFrame(out, columns=["equipment_id", "alert_ts"])


def event_metrics(alerts, failures, period_start, period_end, n_machines):
    f = failures[(failures.failure_ts >= period_start + HORIZON) & (failures.failure_ts <= period_end)]
    detected, leads = 0, []
    for _, r in f.iterrows():
        a = alerts[(alerts.equipment_id == r.equipment_id) & (alerts.alert_ts < r.failure_ts) &
                   (alerts.alert_ts >= r.failure_ts - HORIZON)]
        if len(a):
            detected += 1
            leads.append((r.failure_ts - a.alert_ts.min()).total_seconds() / 3600)
    true_alert = []
    for _, a in alerts.iterrows():
        nxt = failures[(failures.equipment_id == a.equipment_id) & (failures.failure_ts > a.alert_ts) &
                       (failures.failure_ts <= a.alert_ts + HORIZON)]
        true_alert.append(len(nxt) > 0)
    fa = int((~np.array(true_alert, bool)).sum()) if len(alerts) else 0
    weeks = max((period_end - period_start).total_seconds() / (7 * 86400), 1e-9)
    return {"failures": int(len(f)), "detected": detected,
            "detection_rate": round(detected / len(f), 3) if len(f) else None,
            "median_lead_h": round(float(np.median(leads)), 1) if leads else None,
            "alert_episodes": int(len(alerts)), "false_alarm_episodes": fa,
            "alert_precision": round(1 - fa / len(alerts), 3) if len(alerts) else None,
            "false_alarms_per_machine_week": round(fa / (n_machines * weeks), 3)}
