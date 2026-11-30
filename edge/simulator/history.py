"""Lesson 5.0: build a long HISTORY for labels and training (weeks of Gold, plus the SAP orders).

Why: the live pipeline only has the minutes you streamed today. Labels need weeks: failures are rare,
and the RUL cap is 168 h (7 days), so the history must be much longer than one machine's lifetime.
Running the 1 Hz simulator for 60 days x 36 machines would take hours, so this generator:
  1) moves each machine through its life one MINUTE at a time (same Machine class, realistic lifetimes
     time_scale=24, planned maintenance on 15% of degradations -> censored episodes),
  2) draws that minute's 60 one-second readings at once with numpy (same normals, wobble, offsets,
     and fault formulas as the simulator),
  3) computes the SAME features as ml/features/core.py, vectorised over all minutes.
Step 3 is a second implementation of the feature math, which is exactly what Rule 2 warns about,
so tests/parity/test_history_parity.py checks it against core.minute_features on random minutes.

Output (Delta tables, written with the `deltalake` package, no Spark needed):
  data/lake/gold/history_machine_minute   same columns as Gold (features map, imputed list)
  data/sap/history_work_orders.jsonl      the SAP export for the same 60 days

Run:  python -m edge.simulator.history --days 60     (about 2-4 minutes)
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
from deltalake import write_deltalake

from edge.simulator.machines import BAND_FAULT, BAND_SHARE, SENSORS, build_fleet
from ml.features.domain import domain_features
from schemas.raw_contract import FAMILY_CHANNELS

GOLD_HISTORY = "data/lake/gold/history_machine_minute"
SAP_HISTORY = "data/sap/history_work_orders.jsonl"
CHUNK_MIN = 1440 * 5                       # build 5 days at a time (keeps memory small)
SCHEMA = pa.schema([
    ("equipment_id", pa.string()), ("family", pa.string()), ("plant_id", pa.string()),
    ("window_start", pa.timestamp("us", tz="UTC")), ("window_end", pa.timestamp("us", tz="UTC")),
    ("n_rows", pa.int32()), ("features", pa.map_(pa.string(), pa.float64())),
    ("imputed", pa.list_(pa.string())), ("event_date", pa.date32()),
    ("phase", pa.string()), ("mode", pa.string()),             # TRUTH, kept for evaluation only, never a feature
])


def fault_minutes(r, mode, s, rng):
    """Vectorised apply_fault(): r = {channel: array (minutes, 60)}, mode/s = per-minute arrays."""
    s2 = s * s
    S, S2 = s[:, None], s2[:, None]
    shape = next(iter(r.values())).shape
    for name in ("bearing_wear", "spindle_bearing", "joint_wear", "die_loose"):
        k = (mode == name)[:, None]
        if not k.any():
            continue
        knock = rng.random(shape) < (0.02 + 0.25 * S2)
        r["vibration"] = np.where(k, r["vibration"] * (1 + 1.5 * S2) + knock * rng.uniform(2, 6, shape) * S,
                                  r["vibration"])
        r["temperature"] = np.where(k, r["temperature"] + 6 * S2, r["temperature"])
    for name in ("overheating", "winding_overheat", "motor_overload"):
        k = (mode == name)[:, None]
        if not k.any():
            continue
        r["temperature"] = np.where(k, r["temperature"] + 15 * S, r["temperature"])
        r["motor_current"] = np.where(k, r["motor_current"] * (1 + 0.25 * S2), r["motor_current"])
        if "load" in r:
            r["load"] = np.where(k, r["load"] * (1 + 0.3 * S2), r["load"])
    for name in ("seal_leak", "gas_leak", "hydraulic_leak"):
        k = (mode == name)[:, None]
        if not k.any():
            continue
        p = r["pressure"] * (1 - 0.25 * S2)
        r["pressure"] = np.where(k, p + rng.normal(0, 1, shape) * 0.06 * p * S, r["pressure"])
    k = (mode == "tool_wear")[:, None]
    if k.any():
        r["load"] = np.where(k, r["load"] * (1 + 0.5 * S2) + rng.normal(0, 1, shape) * 8 * S, r["load"])
        r["vibration"] = np.where(k, r["vibration"] * (1 + 0.8 * S2), r["vibration"])
    k = (mode == "belt_slip")[:, None]
    if k.any():
        r["belt_speed"] = np.where(k, r["belt_speed"] * (1 - 0.15 * S2) + rng.normal(0, 1, shape) * 0.08 * S,
                                   r["belt_speed"])
        r["motor_current"] = np.where(k, r["motor_current"] + rng.normal(0, 1, shape) * 1.2 * S, r["motor_current"])
    return r


def band_minutes(normal_vib, phase, mode, sev, rng):
    """Vectorised vibration_bands() for every second of every minute (raw.v2 fleet, Lesson 7.3)."""
    n = len(phase)
    out = {}
    for band, share in BAND_SHARE.items():
        k = np.array([BAND_FAULT.get(m, {}).get(band, 0.0) for m in mode])[:, None]
        x = share * normal_vib * (1 + k * (sev ** 2)[:, None]) + rng.normal(0, 0.05 * share * normal_vib, (n, 60))
        out[band] = np.where((phase == "failed")[:, None], 0.0, x)
    return out


def features_minutes(family, r):
    """Vectorised core.minute_features() for full minutes (60 valid values, no dq issues)."""
    n = 60
    f = {"n_rows": np.full(len(next(iter(r.values()))), 60.0), "n_bad": np.zeros(len(next(iter(r.values()))))}
    for ch in FAMILY_CHANNELS[family]:
        x = r[ch]
        f[f"{ch}_mean"], f[f"{ch}_std"] = x.mean(1), x.std(1)
        f[f"{ch}_min"], f[f"{ch}_max"], f[f"{ch}_last"] = x.min(1), x.max(1), x[:, -1]
    if "vibration" in FAMILY_CHANNELS[family]:
        v = r["vibration"]
        f["vib_rms"] = np.sqrt((v ** 2).mean(1))
        d = v - v.mean(1, keepdims=True)
        s = v.std(1, ddof=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            g2 = (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3)) * (d ** 4).sum(1) / s ** 4
                  - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3)))      # pandas' bias-corrected excess kurtosis
        f["vib_kurtosis"] = np.where(s > 0, g2 + 3, np.nan)
    for band in ("vib_1x", "vib_2x"):
        if band in r:
            f[f"{band}_mean"] = r[band].mean(1)
    f.update(domain_features(family, f))
    return f


def machine_history(m, days, rng, band_rng):
    total = days * 1440
    for start in range(0, total, CHUNK_MIN):
        n = min(CHUNK_MIN, total - start)
        ws, phase, mode, sev = [], [], [], []
        for _ in range(n):
            ws.append(m.clock)
            m.step(dt=60)                                   # life moves one minute
            phase.append(m.phase)
            mode.append(m.mode or "")
            sev.append(m.severity)
        phase, mode, sev = np.array(phase), np.array(mode), np.array(sev)
        r = {ch: normal + m.offset[ch] + rng.normal(0, wobble, (n, 60))
             for ch, (normal, wobble) in SENSORS[m.family].items()}
        r = fault_minutes(r, mode, sev, rng)
        failed = (phase == "failed")[:, None]
        r = {ch: np.round(np.maximum(np.where(failed, 28.0 if ch == "temperature" else 0.0, x), 0.0), 3)
             for ch, x in r.items()}
        if "vibration" in SENSORS[m.family]:                # the fleet sends raw.v2 bands (Lesson 7.3)
            normal_vib = SENSORS[m.family]["vibration"][0] + m.offset["vibration"]
            r |= {b: np.round(np.maximum(x, 0.0), 3) for b, x in band_minutes(normal_vib, phase, mode, sev, band_rng).items()}
        f = features_minutes(m.family, r)
        names = list(f)
        feats = [{k: (None if np.isnan(f[k][i]) else float(f[k][i])) for k in names} for i in range(n)]
        ws = pd.to_datetime(pd.Series(ws), utc=True)
        yield pd.DataFrame({
            "equipment_id": m.equipment_id, "family": m.family, "plant_id": m.plant_id,
            "window_start": ws, "window_end": ws + pd.Timedelta(minutes=1), "n_rows": 60,
            "features": feats, "imputed": [[] for _ in range(n)], "event_date": ws.dt.date,
            "phase": phase, "mode": mode})


def main(days):
    fleet = build_fleet(time_scale=24, planned_maintenance=0.15)
    rng = np.random.default_rng(42)
    band_rng = np.random.default_rng(7)              # separate dice: the other features stay identical
    first = True
    for m in fleet:
        for chunk in machine_history(m, days, rng, band_rng):
            chunk["features"] = [[(k, v) for k, v in d.items() if v is not None] for d in chunk["features"]]
            write_deltalake(GOLD_HISTORY, pa.Table.from_pandas(chunk, schema=SCHEMA, preserve_index=False),
                            mode="overwrite" if first else "append", partition_by=["equipment_id"])
            first = False
        print(f"{m.equipment_id:24s} done | work orders so far {len(m.work_orders)}")
    orders = [o for m in fleet for o in m.work_orders]
    Path(SAP_HISTORY).parent.mkdir(parents=True, exist_ok=True)
    Path(SAP_HISTORY).write_text("".join(json.dumps(o) + "\n" for o in orders))
    print(f"history: {days} days x {len(fleet)} machines = {days * 1440 * len(fleet):,} Gold minutes"
          f" | SAP orders {len(orders)} -> {SAP_HISTORY}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    main(ap.parse_args().days)
