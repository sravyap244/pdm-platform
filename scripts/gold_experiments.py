"""Experiments X1 and X2 for Gold (Lesson 3.5). Pure pandas: no Spark, no Kafka needed (runs in ~1 min).

We simulate 3 hours of the fleet at 1 Hz (388,800 readings), with the machine's TRUE phase kept aside.

X1  Which aggregation WINDOW?  30 s | 1 min | 5 min
    - rows per day in Gold (cost)
    - noise: how much the temperature mean jumps between neighbouring windows on a HEALTHY machine
      (noisy features -> more false alarms)
    - alert delay floor: a window can only be scored after it closes

X2  How many readings make a TRUSTWORTHY minute?  min rows = 1 | 30 | 50
    We damage 5% of machine-minutes (edge hiccup: only 3-40 of the 60 readings arrive),
    then compare each minute's VIBRATION STD with the TRUE std of all 60 readings.
    (std is the feature that breaks first with few readings; means are more forgiving.)
    - minutes kept
    - minutes whose std is wrong by more than 30% (a fake "anomaly" or a hidden real one)
"""
import numpy as np
import pandas as pd

from edge.simulator.machines import build_fleet

HOURS = 3
rng = np.random.default_rng(0)


def simulate():
    fleet = build_fleet()
    rows = []
    for s in range(HOURS * 3600):
        for m in fleet:
            r = m.step(dt=1.0)
            rows.append((m.equipment_id, m.family, s, m.phase, r.get("temperature"), r.get("vibration")))
    return pd.DataFrame(rows, columns=["equipment_id", "family", "t", "phase", "temperature", "vibration"])


def x1(df):
    print("\nX1: aggregation window")
    healthy = df[df.phase == "healthy"]
    for w in (30, 60, 300):
        g = (healthy.assign(win=healthy.t // w)
             .groupby(["equipment_id", "win"])["temperature"].mean().reset_index())
        jumps = g.groupby("equipment_id")["temperature"].diff().abs()
        rows_day = 36 * 86400 // w
        print(f"  window {w:3d} s | Gold rows/day {rows_day:7,d} | noise (median jump of temp mean) "
              f"{jumps.median():.3f} degC | alert delay floor {w} s")


def x2(df):
    print("\nX2: minimum readings per minute (5% of minutes damaged), checked on vibration std")
    df = df[df.vibration.notna()].assign(minute=lambda d: d.t // 60)
    truth = df.groupby(["equipment_id", "minute"])["vibration"].std(ddof=0).rename("true_std")
    keys = truth.index.to_frame(index=False)
    damaged = keys.sample(frac=0.05, random_state=0).assign(keep=lambda k: rng.integers(3, 41, len(k)))
    df = df.merge(damaged, on=["equipment_id", "minute"], how="left")
    df["rank"] = df.groupby(["equipment_id", "minute"]).cumcount()
    df = df[df["keep"].isna() | (df["rank"] < df["keep"])]           # damaged minutes lose readings
    got = df.groupby(["equipment_id", "minute"]).agg(n=("vibration", "size"),
                                                     std=("vibration", lambda v: v.std(ddof=0)))
    got = got.join(truth)
    got["rel_err"] = (got["std"] - got["true_std"]).abs() / got["true_std"]
    total = len(got)
    for k in (1, 30, 50):
        kept = got[got.n >= k]
        bad = (kept["rel_err"] > 0.30).sum()                         # std wrong by more than 30%
        print(f"  min rows {k:2d} | minutes kept {len(kept):5d}/{total} ({len(kept) / total:6.1%})"
              f" | worst std error {kept['rel_err'].max():5.0%} | minutes with std off by > 30%: {bad}")


if __name__ == "__main__":
    data = simulate()
    print(f"simulated {len(data):,} readings")
    x1(data)
    x2(data)
