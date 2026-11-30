"""Module 5 experiments (pandas, ~30 s). Needs the history + label jobs:
    python -m edge.simulator.history --days 60   then   python -m scripts.run_daily_labels

X31  failure merge window: 0 h (no merge) | 12 h | 24 h | 48 h
X30  censored episodes (planned maintenance PM02 before failure):
       drop (our rule) | treat the PM02 as a failure | ignore the PM02 (label from the next real failure)
X21a RUL cap: what the labels look like with and without the 168 h cap
5.4  LSTM window stride: 1 | 5 | 15
"""
import numpy as np
import pandas as pd

from batch import lake_io
from batch.labels.build_failure_timeline import failure_timeline
from batch.labels.build_lstm_sequences import sequences_for_machine
from batch.labels.build_rul_labels import rul_for_machine

WO = lake_io.read("data/lake/silver/work_orders")
GOLD = "data/lake/gold/history_machine_minute"


def x31():
    print("\nX31: merge window for repeated tickets (breakdowns with real failure codes)")
    real = WO[WO.is_breakdown & WO.is_real_failure]
    for h in (0, 12, 24, 48):
        f = failure_timeline(WO, merge_hours=h) if h else real.assign(n_tickets=1)
        merged_dups = int((f.n_tickets > 1).sum()) if h else 0
        print(f"  {h:2d} h | failures {len(f):3d} | tickets merged into one failure {merged_dups:2d}")
    gaps = (real.sort_values("malfunction_start").groupby("equipment_id").malfunction_start.diff()
            .dropna().dt.total_seconds() / 3600)
    print(f"  time between tickets on the same machine: shortest {gaps.min():.1f} h,"
          f" then {np.sort(gaps.unique())[1:4].round(1)} h ...  (duplicates are ~2 h apart, real refailures days)")


def x30():
    print("\nX30: censored episodes (part replaced during degradation, PM02)")
    failures = failure_timeline(WO)
    pm = WO[WO.is_preventive]
    rows = {"drop (our rule)": 0, "PM02 counted as a failure": 0, "ignore PM02": 0}
    wrong = {k: 0 for k in rows}
    fake = len(pm)
    for eq in sorted(WO.equipment_id.unique()):
        minutes = lake_io.read(GOLD, columns=["window_start"], filters=[("equipment_id", "=", eq)]).window_start
        end = minutes.max() + pd.Timedelta(minutes=1)
        f_eq, pm_eq = failures[failures.equipment_id == eq], pm[pm.equipment_id == eq]
        ours = rul_for_machine(minutes, f_eq, pm_eq.completed_ts, end)
        as_fail = rul_for_machine(minutes, pd.concat([f_eq, pd.DataFrame({
            "failure_ts": pm_eq.completed_ts, "repaired_ts": pm_eq.completed_ts})]), pm_eq.completed_ts.iloc[0:0], end)
        ignore = rul_for_machine(minutes, f_eq, pm_eq.completed_ts.iloc[0:0], end)
        rows["drop (our rule)"] += len(ours)
        rows["PM02 counted as a failure"] += len(as_fail)
        rows["ignore PM02"] += len(ignore)
        # minutes whose label differs from ours = minutes before a PM02 that got an invented answer
        for k, other in (("PM02 counted as a failure", as_fail), ("ignore PM02", ignore)):
            m = other.merge(ours[["window_start"]], on="window_start", how="left", indicator=True)
            wrong[k] += int((m["_merge"] == "left_only").sum())
    for k in rows:
        extra = f" | fake failures {fake}" if k.startswith("PM02") else ""
        print(f"  {k:26s} | labelled minutes {rows[k]:9,d} | minutes with an invented RUL {wrong[k]:7,d}{extra}")


def x21a():
    print("\nX21a: RUL cap (labels only; the model effect is tested in Module 8)")
    failures = failure_timeline(WO)
    raw = []
    for eq in sorted(WO.equipment_id.unique())[:12]:
        minutes = lake_io.read(GOLD, columns=["window_start"], filters=[("equipment_id", "=", eq)]).window_start
        r = rul_for_machine(minutes, failures[failures.equipment_id == eq], WO.completed_ts.iloc[0:0],
                            minutes.max() + pd.Timedelta(minutes=1), cap_h=10**6)
        raw.append(r.rul_raw_hours.dropna())
    raw = pd.concat(raw)
    capped = raw.clip(upper=168)
    print(f"  uncapped: max {raw.max():.0f} h, mean {raw.mean():.0f} h | rows above 168 h {np.mean(raw > 168):.1%}")
    print(f"  capped:   max {capped.max():.0f} h, mean {capped.mean():.0f} h")
    sq = (raw - raw.mean()) ** 2
    print(f"  share of the squared error (vs. predicting the mean) coming from rows > 168 h, uncapped:"
          f" {sq[raw > 168].sum() / sq.sum():.0%}  <- the loss would be dominated by far-from-failure rows")


def stride():
    print("\n5.4: LSTM window stride")
    rul = lake_io.read("data/lake/gold/labels/rul", columns=["equipment_id", "window_start", "rul_hours"],
                       filters=[("equipment_id", "in", ["pump_007", "motor_016", "cnc_machine_010"])])
    for s in (1, 5, 15):
        n = sum(len(sequences_for_machine(g, stride=s)) for _, g in rul.groupby("equipment_id"))
        gb = n * 12 * 60 * 30 * 4 / 1e9                           # 36 machines, 60 x ~30 floats
        print(f"  stride {s:2d} | windows (3 machines) {n:7,d} | overlap with the next window {1 - s / 60:4.0%}"
              f" | if stored as numbers, fleet ~{gb:5.1f} GB")


if __name__ == "__main__":
    x31()
    x30()
    x21a()
    stride()
