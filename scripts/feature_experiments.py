"""Module 7 experiments (pump unless stated, ~3-5 minutes). Needs history + labels (Module 5).

Measuring tool: XGBoost predicting RUL, walk-forward 4 x 7 days, MAE in hours (lower = better), and for
the anomaly side a PCA reconstruction detector (a linear preview of the AutoEncoder), PR-AUC for
"RUL < 24 h" (higher = better). The tools are fixed; only the FEATURES change.

X8   feature set: channel means only | all ~39 candidates | the selected contract
X9   machine offsets, on machines NEVER seen in training: raw | global z | per-machine baseline z
X10  idle nights (injected): no filter | running-only filter
X11  vibration bands: PDF-style FFT on 1 Hz data | edge-computed 1x/2x bands
X12  trend window for the temperature slope: 5 | 10 | 30 minutes
X13  scaler fitted on: all data | train only            X28 scaler kind: standard | robust | minmax
X27  XGBoost history features: lags | rolling stats | both
"""
import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.metrics import average_precision_score, mean_absolute_error, roc_auc_score

from ml.data.splits import machine_split, walk_forward_folds
from ml.features.build import build_family_table, z_columns
from ml.features.scaling import Scaler
from ml.features.selection import xgb
from ml.features.trends import add_lags, add_rolling
from schemas.features.contract import load_contract

df, CANDIDATES = build_family_table("pump", trend_windows=(5, 10, 30))
df = df[df.rul_hours.notna()].reset_index(drop=True)
SELECTED = list(load_contract("pump").feature_order)


def wf_mae(data, cols):
    s = [mean_absolute_error(v.rul_hours, xgb().fit(t[cols], t.rul_hours).predict(v[cols]))
         for t, v in walk_forward_folds(data)]
    return np.mean(s), np.std(s)


print(f"pump rows {len(df):,} (every 5th running, labelled minute)\n")
print("X8: feature set -> walk-forward MAE")
means = [c for c in CANDIDATES if c.endswith("_mean") and not c.startswith("vib_")]
base = [c for c in CANDIDATES if "_slope_" not in c or c.endswith("_10m")]
for name, cols in (("channel means only", means), (f"all candidates ({len(base)})", base),
                   (f"selected contract ({len(SELECTED)})", SELECTED)):
    m, s = wf_mae(df, cols)
    print(f"  {name:26s} MAE {m:5.1f} h (+/- {s:.1f})")

print("\nX9: machine offsets, tested on machines never seen in training (3 folds of 2 pumps)")
raw = [f"{c}" for c in z_columns("pump")]
glob_z = [f"{c}_g" for c in raw]
for c in raw:
    df[f"{c}_g"] = (df[c] - df[c].mean()) / df[c].std()
machines = sorted(df.equipment_id.unique())
for name, cols in (("raw values", raw), ("global z-score", glob_z), ("per-machine baseline z", [f"{c}_z" for c in raw])):
    maes = [mean_absolute_error(b.rul_hours, xgb().fit(a[cols], a.rul_hours).predict(b[cols]))
            for a, b in (machine_split(df, machines[i:i + 2]) for i in (0, 2, 4))]
    print(f"  {name:24s} MAE on unseen machines {np.mean(maes):5.1f} h")

print("\nX10: idle nights injected into the TEST period (22:00-06:00: rpm 0, current 5%, cooling to 30 degC)")
cut = df.window_start.quantile(0.7)
train, test = df[df.window_start < cut], df[df.window_start >= cut].copy()
night = test.window_start.dt.hour.isin([22, 23, 0, 1, 2, 3, 4, 5])
idle = test.copy()
idle.loc[night, ["rpm_mean", "motor_current_mean", "temperature_mean", "vib_rms", "vibration_mean"]] = [0, 0.6, 30, 0.05, 0.05]
cols = ["temperature_mean", "vibration_mean", "motor_current_mean", "rpm_mean", "vib_rms"]
sc = Scaler("standard").fit(train[train.rul_hours >= 168], cols)
pca = PCA(n_components=3).fit(np.nan_to_num(sc.transform(train[train.rul_hours >= 168])))
def recon(d):
    X = np.nan_to_num(sc.transform(d))
    return ((X - pca.inverse_transform(pca.transform(X))) ** 2).mean(1)
thr = np.quantile(recon(train[train.rul_hours >= 168]), 0.99)
healthy_idle = night & (idle.rul_hours >= 168)
print(f"  no filter:     healthy idle minutes flagged as anomalies {np.mean(recon(idle[healthy_idle]) > thr):6.1%}"
      f" ({int((recon(idle[healthy_idle]) > thr).sum()):,} false alarms)")
print(f"  running-only:  idle minutes are not scored (status 'not running') -> 0 false alarms;"
      f" running minutes keep PR-AUC {average_precision_score(idle[~night].rul_hours < 24, recon(idle[~night])):.3f}")

print("\nX11: vibration bands for LOOSENESS (die_loose / joint_wear) vs bearing faults, welding arm + press")
from ml.data.load import family_frame  # noqa: E402
rows = []
for fam in ("robotic_welding_arm", "press_machine"):
    d, _ = family_frame(fam, every=5)
    rows.append(d[d.phase == "degrading"])
d = pd.concat(rows)
d["loose"] = d["mode"].isin(["die_loose", "joint_wear"]) if "mode" in d else False
print("  PDF FFT on 1 Hz samples: shaft speed 15-50 Hz is far above Nyquist (0.5 Hz) -> the band is ~0 always")
for f in ("vib_rms", "vib_kurtosis", "band_2x_1x"):
    if f in d and d["loose"].nunique() == 2:
        print(f"  {f:14s} separates looseness from other faults: AUC {roc_auc_score(d.loose, d[f].fillna(0)):.2f}")

print("\nX12: temperature slope window -> walk-forward MAE (selected contract, slope swapped)")
for w in (5, 10, 30):
    cols = [c for c in SELECTED if "_slope_" not in c] + [f"temperature_slope_{w}m"]
    m, s = wf_mae(df, cols)
    print(f"  {w:2d} min  MAE {m:5.1f} h (+/- {s:.1f})")

print("\nX13 / X28: scaler for the anomaly detector (PCA preview of the AE), PR-AUC for RUL < 24 h")
healthy = train[train.rul_hours >= 168]
for name, kind, fit_on in (("standard, fit on ALL data", "standard", df), ("standard, fit on TRAIN", "standard", healthy),
                           ("robust,   fit on TRAIN", "robust", healthy), ("minmax,   fit on TRAIN", "minmax", healthy)):
    s = Scaler(kind).fit(fit_on, SELECTED)
    Xtr, Xte = np.nan_to_num(s.transform(healthy)), np.nan_to_num(s.transform(test))
    p = PCA(n_components=4).fit(Xtr)
    err = ((Xte - p.inverse_transform(p.transform(Xte))) ** 2).mean(1)
    print(f"  {name:28s} PR-AUC {average_precision_score(test.rul_hours < 24, err):.3f}")

print("\nX27: history features for XGBoost (temperature, vibration, pressure means) -> walk-forward MAE")
key = ["temperature_mean", "vibration_mean", "pressure_mean"]
parts = []
for _, g in df.groupby("equipment_id"):
    g = g.sort_values("window_start").copy()
    g = add_rolling(add_lags(g, key, lags=(1, 3, 12)), key, windows=(3, 12))   # rows are 5 min apart
    parts.append(g)
h = pd.concat(parts)
lag_cols = [c for c in h.columns if "_lag" in c]
roll_cols = [c for c in h.columns if "_roll" in c]
for name, cols in (("minute features only", SELECTED), ("+ lags (5/15/60 min)", SELECTED + lag_cols),
                   ("+ rolling mean/std (15/60 min)", SELECTED + roll_cols), ("+ both", SELECTED + lag_cols + roll_cols)):
    m, s = wf_mae(h, cols)
    print(f"  {name:32s} MAE {m:5.1f} h (+/- {s:.1f})")
