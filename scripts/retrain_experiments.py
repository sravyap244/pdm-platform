"""Lesson 10.6 / X44: WHEN to retrain? (pump RUL with XGBoost as the stand-in model, ~3-6 minutes)

Timeline: 60 days of pump minutes. The first model is trained on day 30. On day 38 every pump gets a new,
more sensitive vibration sensor (x1.15, ml/monitoring/inject.py "vib_gain") and nobody tells the data team.
We replay days 30-60 day by day under four policies and score each day's predictions against the truth:

  never        train once on day 30, keep it
  weekly       retrain every 7 days (days 30, 37, 44, 51, 58), whatever happens
  drift        retrain when the fleet drift check (10.5, 7-day window, calibrated limits) says "act";
               then wait 7 days (cool-down) so new labels can arrive
  performance  retrain when last week's MAE (on labels that have ARRIVED) is > 25% worse than at training
  fix data     drift check says "act" -> a person investigates, finds the sensor swap, applies the new
               sensor's calibration from the next day; the model is NOT retrained

LABEL DELAY: a minute's RUL is only known once the failure has happened (up to 168 h = 7 days later). So a
model trained on day D only sees minutes up to D - 7 days, and the performance policy is always a week late.
Run:  python -m scripts.retrain_experiments
"""
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error

from ml.features.build import build_family_table
from ml.features.selection import xgb
from ml.monitoring.drift import build_reference, calibrate, drift_report
from ml.monitoring.inject import inject, stds_for
from schemas.features.contract import load_contract

FEATS = list(load_contract("pump").feature_order)
DELAY = pd.Timedelta(days=7)
raw, _ = build_family_table("pump", every=5)
t0 = raw.window_start.min().floor("D")
day = lambda n: t0 + pd.Timedelta(days=n)
STDS = stds_for(raw[raw.window_start < day(30)].assign(split="train", rul_hours=lambda d: d.rul_hours.fillna(168)))
df = inject(raw, "vib_gain", start=day(38), stds=STDS)
DAYS = list(range(30, 60))


def train(on_day):
    tr = df[(df.window_start < day(on_day) - DELAY) & df.rul_hours.notna()]
    model = xgb().fit(tr[FEATS], tr.rul_hours)
    recent = tr[tr.window_start >= day(on_day) - DELAY - pd.Timedelta(days=7)]
    base = mean_absolute_error(recent.rul_hours, model.predict(recent[FEATS]))      # in-sample-ish reference
    ref_rows = df[df.window_start < day(on_day) - DELAY]
    prof = build_reference(ref_rows, FEATS)
    return {"model": model, "day": on_day, "base_mae": base, "prof": prof,
            "limits": calibrate(prof, ref_rows[ref_rows.window_start >= ref_rows.window_start.max() - pd.Timedelta(days=21)], FEATS)}


def replay(policy):
    data = raw if policy == "no change" else df
    cur, retrains, daily, fixed = train(30), [30], [], None
    for d in DAYS:
        if d > 30:
            if policy == "fix data" and fixed is None:
                w = data[(data.window_start >= day(d) - pd.Timedelta(days=7)) & (data.window_start < day(d))]
                if (drift_report(cur["prof"], w, FEATS, cur["limits"]).status == "act").any():
                    if d < 38:                                 # investigated: nothing found (false alarm)
                        retrains.append(f"checked day {d}: nothing")
                    else:
                        fixed = d                              # from tomorrow: corrected readings
                        data = pd.concat([df[df.window_start < day(d + 1)], raw[raw.window_start >= day(d + 1)]])
                        retrains.append(f"fix on day {d}")
            if policy == "weekly" and (d - 30) % 7 == 0:
                cur = train(d); retrains.append(d)
            elif policy == "drift" and d - cur["day"] >= 7:
                w = df[(df.window_start >= day(d) - pd.Timedelta(days=7)) & (df.window_start < day(d))]
                if (drift_report(cur["prof"], w, FEATS, cur["limits"]).status == "act").any():
                    cur = train(d); retrains.append(d)
            elif policy == "performance" and d - cur["day"] >= 7:
                known = df[(df.window_start >= day(d) - DELAY - pd.Timedelta(days=7)) & (df.window_start < day(d) - DELAY)
                           & df.rul_hours.notna()]
                if len(known) and mean_absolute_error(known.rul_hours, cur["model"].predict(known[FEATS])) > 1.25 * cur["base_mae"]:
                    cur = train(d); retrains.append(d)
        today = data[(data.window_start >= day(d)) & (data.window_start < day(d + 1)) & data.rul_hours.notna()]
        if len(today):
            daily.append((d, mean_absolute_error(today.rul_hours, cur["model"].predict(today[FEATS]))))
    return retrains, pd.DataFrame(daily, columns=["day", "mae"])


print("X44: retraining policy. Sensor change on day 38; MAE in hours per day, averaged\n")
print(f"  {'policy':12s} | days 30-37 | days 38-47 | days 48-59 | all | retrains / actions")
res = {}
for policy in ("no change", "never", "weekly", "drift", "performance", "fix data"):
    rt, m = replay(policy)
    seg = lambda a, b: m[(m.day >= a) & (m.day <= b)].mae.mean()
    res[policy] = (seg(30, 37), seg(38, 47), seg(48, 59), m.mae.mean(), rt)
    print(f"  {policy:12s} |   {seg(30, 37):5.1f}    |   {seg(38, 47):5.1f}    |   {seg(48, 59):5.1f}    | {m.mae.mean():4.1f} | {rt}")
print("  ('no change' = the same model if the sensors had never been swapped: the best any policy can do)")
print("\n  Read it: retraining did NOT fix the sensor change; it made days 38-47 worse. Because of the label delay,")
print("  the retrained models learn from a MIX of old-sensor and new-sensor minutes with nothing telling them")
print("  apart. Weekly retraining is the worst here: 4 extra releases, each through gates, shadow and canary.")
print("  Fixing the DATA (the drift alert -> a person finds the cause -> the readings are corrected) is the only")
print("  policy that brings the error back without touching the model.")
print("  Choice: drift 'act' opens an INVESTIGATION, not a retrain. Data cause (sensor, pipeline, unit) -> fix")
print("  the data. The world really changed (new product, new machines, a process change) -> retrain, then the")
print("  release path (gates -> shadow -> canary -> champion). Plus a monthly scheduled retrain so the model")
print("  keeps learning new failures, and performance from prediction outcomes (Module 11) as the final judge.")
