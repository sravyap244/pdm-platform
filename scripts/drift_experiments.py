"""Lesson 10.5 / X43: drift detection: which test, which window, which threshold? (pump, ~2-4 minutes)

Data: every 5th running pump minute, all 60 days (labelled or not, like live data).
Reference = the first 30 days (the training period). Monitoring = 7-day windows ending each day after that.
  A  NO drift: how often does each rule raise "act"?  window 1 / 3 / 7 days; PSI vs KS statistic vs KS p-value;
     textbook limit (0.25) vs CALIBRATED limits (backtested on the reference period)
  B  each drift scenario (ml/monitoring/inject.py) injected on ALL pumps from day 40:
     days until "act" with the calibrated limits, and which feature fired
  C  a vibration sensor swapped on ONE pump: fleet check vs per-machine check
Run:  python -m scripts.drift_experiments
"""
import numpy as np
import pandas as pd

from ml.features.build import build_family_table
from ml.monitoring.drift import THRESHOLDS, build_reference, calibrate, drift_report, machine_drift, summary
from ml.monitoring.inject import SCENARIOS, inject, stds_for
from schemas.features.contract import load_contract

contract = load_contract("pump")
FEATS = list(contract.feature_order)
df, _ = build_family_table("pump", every=5)
t0 = df.window_start.min().floor("D")
cut, start = t0 + pd.Timedelta(days=30), t0 + pd.Timedelta(days=40)
ref_rows = df[df.window_start < cut]
REF = build_reference(ref_rows, FEATS)
LIMITS = calibrate(REF, ref_rows, FEATS, factor=1.5)
STDS = stds_for(ref_rows.assign(split="train", rul_hours=ref_rows.rul_hours.fillna(168)))
ENDS = pd.date_range(cut + pd.Timedelta(days=7), df.window_start.max().floor("D"), freq="D")
print(f"pump minutes {len(df):,} | reference {len(ref_rows):,} (days 1-30) | monitoring windows {len(ENDS)}")
print("calibrated PSI limits (1.5 x worst 7-day window inside the training period, at least 0.25):")
print("  " + ", ".join(f"{f} {v}" for f, v in LIMITS.items()) + "\n")


def window(data, end, days=7):
    return data[(data.window_start >= end - pd.Timedelta(days=days)) & (data.window_start < end)]


print("A: NO drift injected. Share of windows that raise 'act' (= false alarms)")
for days in (1, 3, 7):
    r = [drift_report(REF, window(df, e, days), FEATS) for e in ENDS]
    psi = np.mean([(x.psi > THRESHOLDS["psi_act"]).any() for x in r])
    ks = np.mean([(x.ks >= THRESHOLDS["ks_act"]).any() for x in r])
    ksp = np.mean([(x.ks_p < 0.05).any() for x in r])
    line = f"  {days}-day | PSI > 0.25: {psi:4.0%} | KS stat >= 0.15: {ks:4.0%} | KS p < 0.05: {ksp:4.0%}"
    if days == 7:
        cal = np.mean([(drift_report(REF, window(df, e), FEATS, LIMITS).status == "act").any() for e in ENDS])
        line += f" | calibrated limits: {cal:4.0%}"
    print(line)
print("  -> one day of six pumps is not 'normal' in miniature: which pumps are wearing out decides the week.")
print("     Daily windows cry wolf every day; KS p-values are 'significant' every time (thousands of rows make")
print("     any difference significant). 7-day windows + limits backtested on the training period cut false")
print("     alarms several-fold. The rest goes to a person (a ticket), never straight to an automatic retrain.\n")

print("B: drift injected on ALL pumps from day 40; 7-day windows, calibrated limits")
neutral = dict(contract.neutral_defaults)
for sc in SCENARIOS:
    d = inject(df, sc, start=start, stds=STDS, neutral=neutral)
    first, feat, peak = None, None, 0.0
    for end in ENDS[ENDS > start]:
        r = drift_report(REF, window(d, end), FEATS, LIMITS)
        peak = max(peak, float((r.psi / r.limit).max()))
        if first is None and (r.status == "act").any():
            first, feat = (end - start).days, r[r.status == "act"].iloc[0].feature
    print(f"  {sc:17s} act after {('%d days' % first) if first is not None else 'never':>7s} | first feature "
          f"{feat or '-':20s} | peak PSI {peak:4.1f} x its limit")
print("  -> every injected drift is caught, in ~4-6 days: the 7-day window must fill with changed data first.")
print("     That is the price of a quiet monitor. Fast problems on one machine are the anomaly model's job.\n")

print("C: vibration sensor swapped on ONE pump (x1.15) from day 40, first 7 days after the swap")
one = sorted(df.equipment_id.unique())[0]
d = inject(df, "vib_gain", start=start, machines=[one], stds=STDS)
w = window(d, start + pd.Timedelta(days=7))
fleet = summary(drift_report(REF, w, FEATS, LIMITS))
print(f"  fleet check        {fleet['level']:5s} | worst {fleet['worst_feature']} PSI {fleet['worst_psi']:.2f}")
for _, m in machine_drift(ref_rows, w, FEATS).iterrows():
    print(f"  {m.equipment_id:18s} {m.level:5s} | worst {m.worst_feature} PSI {m.worst_psi:.2f}"
          + ("   <- the swapped one" if m.equipment_id == one else ""))
print("  -> one pump in six hardly moves the fleet distribution ('watch' only). Comparing each machine with its")
print("     OWN history finds it, by far the biggest PSI. But pumps that are simply WEARING OUT also move against")
print("     their own history: a per-machine drift check cannot tell a swapped sensor from a failing bearing.")
print("     So: fleet 'act' -> retraining review; machine 'act' -> a ticket to check the sensor (and the anomaly")
print("     model is probably already alerting on that machine). Never retrain because one machine moved.")
