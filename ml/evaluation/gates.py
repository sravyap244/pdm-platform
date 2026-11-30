"""Lesson 9.4: the evaluation GATES. A model is promoted only if it passes ALL of them; each gate exists because
of a way a model can look fine and still hurt the plant. The thresholds are a business agreement, written
here (and reviewed like code), not decided per model by whoever trained it.

AutoEncoder
  contract     order_hash == the family's current contract          (a reordered vector = garbage scores)
  quality      PR-AUC >= 0.80
  vs baseline  PR-AUC >= robust-z baseline - 0.01                    (complexity must earn its place)
  detection    >= 60% of failures alerted within 7 days before
  noise        <= 0.5 false-alarm episodes per machine per week    (more = technicians stop trusting it)
LSTM (RUL)
  contract     order_hash == contract
  near failure MAE in the last 48 h <= 12 h
  safety       late rate (>6 h too optimistic) <= 25%               (late = breakdown before the planned repair)
  vs baseline  MAE<=48h better than XGBoost's
Both (Module 10 adds): not worse than the current champion by more than 5%, shadow and canary results.
Run:  python -m ml.evaluation.gates          (latest evaluation of every family; exit 1 if any fails)
"""
import json
import sys
from pathlib import Path

from schemas.features.contract import load_contract

GATES = {"ae_pr_auc_min": 0.80, "ae_vs_baseline_margin": 0.01, "ae_detection_min": 0.60, "ae_fa_per_week_max": 0.5,
         "lstm_mae48_max": 12.0, "lstm_late_max": 0.25}


def check(ev):
    g, res = GATES, []
    res.append(("contract", ev["order_hash"] == load_contract(ev["family"]).order_hash))
    if ev["kind"] == "autoencoder":
        pr, base, e = ev["rows"]["pr_auc"], (ev.get("baseline_robust_z") or {}).get("pr_auc", 0), ev["events"]
        res += [("PR-AUC >= 0.80", pr >= g["ae_pr_auc_min"]),
                (f"vs robust z ({base:.3f})", pr >= base - g["ae_vs_baseline_margin"]),
                (f"detection {e['detection_rate']}", (e["detection_rate"] or 0) >= g["ae_detection_min"]),
                (f"false alarms/machine-week {e['false_alarms_per_machine_week']}", e["false_alarms_per_machine_week"] <= g["ae_fa_per_week_max"])]
    else:
        m, base = ev["metrics"], (ev.get("baseline_xgboost") or {}).get("mae_le48", 1e9)
        res += [(f"MAE<=48h {m['mae_le48']} <= 12", m["mae_le48"] <= g["lstm_mae48_max"]),
                (f"late {m['late_rate']:.1%} <= 25%", m["late_rate"] <= g["lstm_late_max"]),
                (f"beats XGBoost near failure ({base})", m["mae_le48"] < base)]
    return all(ok for _, ok in res), res


def latest_evaluations():
    for meta in sorted(p for p in Path("models").glob("*/*/*/evaluation.json") if "_rejected" not in p.parts):
        yield meta.parent, json.loads(meta.read_text())


if __name__ == "__main__":
    best = {}
    for path, ev in latest_evaluations():
        best[(ev["family"], ev["kind"])] = (path, ev)              # sorted -> the newest version wins
    all_ok = True
    for (fam, kind), (path, ev) in sorted(best.items()):
        ok, res = check(ev)
        all_ok &= ok
        failed = [n for n, passed in res if not passed]
        print(f"{'PASS' if ok else 'FAIL'}  {fam:20s} {kind:12s} {path.name}" + (f"  <- {'; '.join(failed)}" if failed else ""))
    sys.exit(0 if all_ok else 1)
