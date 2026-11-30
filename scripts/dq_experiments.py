"""Module 4 experiments (pure pandas, ~1 minute): X4 duplicates, X5 missing values, X6 outliers, X7 impossible values.

All use the simulator (6 hours of the fleet at 1 Hz) and a simple STAND-IN alarm (we have no model yet):
  per machine, learn healthy median + MAD of each minute feature from the first 2 hours,
  alarm when any feature's robust z-score > 4.  (The AutoEncoder replaces this in Module 8;
  the data-quality conclusions carry over, because the model sees the same features.)

  python -m scripts.dq_experiments
"""
import numpy as np
import pandas as pd

from edge.simulator.machines import build_fleet

HOURS, TRAIN_H = 6, 2
rng = np.random.default_rng(0)


def simulate():
    rows = []
    fleet = build_fleet()
    for s in range(HOURS * 3600):
        for m in fleet:
            r = m.step(dt=1.0)
            rows.append((m.equipment_id, m.family, s, m.phase, r.get("temperature"), r.get("vibration")))
    df = pd.DataFrame(rows, columns=["machine", "family", "t", "phase", "temperature", "vibration"])
    df["minute"] = df.t // 60
    return df


def minute_table(df):
    return (df.groupby(["machine", "minute"])
              .agg(phase=("phase", "last"), temp_mean=("temperature", "mean"),
                   vib_mean=("vibration", "mean"), vib_max=("vibration", "max"), n=("t", "size"))
              .reset_index())


def robust_z(train, test, cols):
    """Per machine: z = |x - median| / (1.4826 * MAD) using healthy TRAIN minutes."""
    base = train[train.phase == "healthy"].groupby("machine")[cols].agg(["median", lambda s: (s - s.median()).abs().median()])
    z = pd.DataFrame(index=test.index)
    for c in cols:
        med = test.machine.map(base[(c, "median")])
        mad = test.machine.map(base[(c, "<lambda_0>")]).replace(0, np.nan) * 1.4826
        z[c] = ((test[c] - med).abs() / mad)
    return z.max(axis=1)


# ---------------------------------------------------------------- X4 duplicates
def x4():
    print("\nX4: which dedup key? (10,000 genuine readings of one machine)")
    n = 10_000
    base = pd.DataFrame({"machine": "pump_007", "ts": np.arange(n), "seq": np.arange(n), "event_id": [f"e{i}" for i in range(n)]})
    base.loc[5000:, "seq"] = np.arange(n - 5000)        # edge rebooted WITHOUT saving seq: seq restarts at 0
    retry = base.sample(200, random_state=1)                                 # bridge retry: identical copy
    resend = base.sample(100, random_state=2).assign(event_id=lambda d: "new_" + d.event_id)  # re-sent after crash: new id
    all_rows = pd.concat([base, retry, resend], ignore_index=True)
    for name, keys in (("none", None), ("event_id", ["event_id"]), ("(eq, seq)", ["machine", "seq"]),
                       ("(eq, ts, seq)", ["machine", "ts", "seq"])):
        out = all_rows if keys is None else all_rows.drop_duplicates(keys)
        genuine_kept = out.drop_duplicates(["machine", "ts"]).shape[0]
        print(f"  {name:14s} | rows {len(out):6d} | duplicates left {len(out) - genuine_kept:4d}"
              f" | genuine readings wrongly removed {n - genuine_kept:5d}")


def alarms(m, z_or_flag):
    """Alarm rule used everywhere here: above threshold for 3 consecutive minutes (single glitches ignored)."""
    m = m.assign(above=z_or_flag).sort_values(["machine", "minute"])
    return m.assign(alarm=m.groupby("machine").above.transform(lambda s: s.rolling(3).sum() >= 3))


# ---------------------------------------------------------------- X5 missing values
def x5(df):
    print("\nX5: a vibration sensor goes silent")
    v = df[df.family != "conveyor"].copy()
    train = minute_table(v[v.t < TRAIN_H * 3600])
    test = v[v.t >= TRAIN_H * 3600].copy()
    # A: dies for 30 min on HEALTHY machines (minutes 150-180) | B: dies from degradation start until failure
    a_dead = (test.phase == "healthy") & test.minute.between(150, 179)
    b_dead = test.phase == "degrading"
    test.loc[a_dead | b_dead, "vibration"] = np.nan
    for name in ("drop minute", "forward-fill", "machine mean", "neutral + flag"):
        d = test.copy()
        flagged = False
        if name == "forward-fill":
            d["vibration"] = d.groupby("machine")["vibration"].ffill()
        elif name == "machine mean":
            d["vibration"] = d["vibration"].fillna(d.machine.map(train.groupby("machine").vib_mean.mean()))
        elif name == "neutral + flag":
            flagged = bool(d["vibration"].isna().any())          # imputed list -> "sensor silent" alert
            d["vibration"] = d["vibration"].fillna(d.machine.map(train.groupby("machine").vib_mean.median()))
        m = minute_table(d)
        if name == "drop minute":
            m = m[m.vib_mean.notna()]
        m = alarms(m, robust_z(train, m, ["temp_mean", "vib_mean"]) > 4)
        fake = m[(m.phase == "healthy") & m.minute.between(150, 182) & m.alarm].shape[0]
        deg = m[m.phase == "degrading"].groupby("machine").alarm.any()
        n_deg = test[test.phase == "degrading"].machine.nunique()
        print(f"  {name:15s} | A: fake alarm minutes {fake:4d} | B: degrading machines alarmed {int(deg.sum()):2d}/{n_deg}"
              f" | dead sensor visible: {'yes, imputed flag' if flagged else ('only as missing minutes' if name == 'drop minute' else 'NO')}")


# ---------------------------------------------------------------- X6 outliers in TRAINING data
def x6(df):
    print("\nX6: electrical glitch spikes (0.3% of readings, x4, inside physical limits) -> AE-style threshold")
    print("    threshold = p99 of healthy minute vib_max per machine, learned on the first 2 h")
    v = df[df.vibration.notna()].copy()
    glitch = (v.phase == "healthy") & (rng.random(len(v)) < 0.003)
    v.loc[glitch, "vibration"] = v.loc[glitch, "vibration"] * 4
    train, test = v[v.t < TRAIN_H * 3600], v[v.t >= TRAIN_H * 3600]
    test_min = minute_table(test)
    for name in ("keep all", "clip at p99.5", "remove robust z > 3.5 (per machine)"):
        tr = train.copy()
        if name.startswith("clip"):
            tr["vibration"] = tr["vibration"].clip(upper=tr.groupby("machine").vibration.transform(lambda s: s.quantile(0.995)))
        elif name.startswith("remove"):
            med = tr.groupby("machine").vibration.transform("median")
            mad = tr.groupby("machine").vibration.transform(lambda s: (s - s.median()).abs().median()) * 1.4826
            tr = tr[((tr.vibration - med).abs() / mad) <= 3.5]
        thr = minute_table(tr).query("phase == 'healthy'").groupby("machine").vib_max.quantile(0.99)
        m = alarms(test_min, test_min.vib_max > test_min.machine.map(thr))
        caught = m[m.phase == "degrading"].groupby("machine").alarm.any()
        healthy_alarm = m[m.phase == "healthy"].alarm.mean()
        print(f"  {name:36s} | threshold = x{thr.mean() / 2.0:4.2f} normal | degrading machines caught "
              f"{int(caught.sum()):2d}/{len(caught)} | healthy minutes in alarm {healthy_alarm:5.2%}")

    print("  Outlier rule on CLEAN healthy pump data: share of readings wrongly flagged")
    h = df[(df.phase == "healthy") & (df.family == "pump")]
    for name in ("global robust z > 3.5 (all pumps pooled)", "per-machine IQR (1.5x)", "per-machine robust z > 3.5"):
        if name.startswith("global"):
            dev = (h.vibration - h.vibration.median()).abs()
            flag = dev / (dev.median() * 1.4826) > 3.5
        elif "IQR" in name:
            q1 = h.groupby("machine").vibration.transform(lambda s: s.quantile(0.25))
            q3 = h.groupby("machine").vibration.transform(lambda s: s.quantile(0.75))
            flag = (h.vibration < q1 - 1.5 * (q3 - q1)) | (h.vibration > q3 + 1.5 * (q3 - q1))
        else:
            med = h.groupby("machine").vibration.transform("median")
            mad = h.groupby("machine").vibration.transform(lambda s: (s - s.median()).abs().median()) * 1.4826
            flag = (h.vibration - med).abs() / mad > 3.5
        print(f"    {name:42s} | flagged {flag.mean():6.2%} | worst machine {flag.groupby(h.machine).mean().max():6.2%}")


# ---------------------------------------------------------------- X7 impossible values
def x7(df):
    print("\nX7: sensor faults (0.1% of temperature readings = 999 degC) on healthy minutes")
    h = df[df.phase == "healthy"].copy()
    fault = rng.random(len(h)) < 0.001
    train = minute_table(h[h.t < TRAIN_H * 3600])
    for name in ("keep", "NULL + reason (that channel only)", "drop whole reading"):
        d = h.copy()
        d.loc[fault, "temperature"] = 999.0
        lost_other = 0
        if name.startswith("NULL"):
            d.loc[fault, "temperature"] = np.nan
        elif name.startswith("drop"):
            lost_other = int(d.loc[fault, "vibration"].notna().sum())
            d = d[~fault]
        m = minute_table(d[d.t >= TRAIN_H * 3600])
        m["z"] = robust_z(train, m, ["temp_mean"])
        print(f"  {name:34s} | fake temperature alarms {(m.z > 4).sum():5d}"
              f" | valid vibration values thrown away {lost_other:4d}")


if __name__ == "__main__":
    x4()
    data = simulate()
    print(f"\nsimulated {len(data):,} readings ({HOURS} h of the fleet)")
    x5(data)
    x6(data)
    x7(data)
