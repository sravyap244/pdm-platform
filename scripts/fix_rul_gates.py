"""Lesson 9.4: what to do when a model FAILS a gate. The LSTMs of 5 families fail mainly on the late rate.
Diagnosis (evaluation.json, by_true_rul): bias is small, but errors are big in BOTH directions, so about half
of all predictions are > 6 h too optimistic. Two fixes, both trained and gated the same way:
  late2     the loss costs late errors 2x (X39): shifts every prediction earlier
  quantile  predict p10 / p50 / p90 and PUBLISH p10, "plan the repair before this" (X34): the model itself
            says how sure it is, and late predictions become rare by construction
For each failing family, train both, evaluate, keep whichever passes (prefer the lower MAE<=48h).
Run:  python -m scripts.fix_rul_gates          (about 15 minutes)
"""
import shutil
from pathlib import Path

from ml.evaluation.evaluate import evaluate
from ml.evaluation.gates import check, latest_evaluations
from ml.training import train_lstm

latest = {}
for path, ev in latest_evaluations():
    if ev["kind"] == "lstm_rul":
        latest[ev["family"]] = ev
failing = sorted(f for f, ev in latest.items() if not check(ev)[0])
print("failing LSTM gates:", failing)
REJECTED = Path("models/_rejected")
for family in failing:
    tried = []
    for objective in ("late2", "quantile"):
        meta = train_lstm.main(family, objective=objective)
        path = Path("models") / family / "lstm" / meta["version"]
        ev = evaluate(path)
        ok, res = check(ev)
        m = ev["metrics"]
        tried.append((ok, m["mae_le48"], path))
        print(f"  {family:20s} {objective:9s} published MAE<=48h {m['mae_le48']:5.1f} late {m['late_rate']:.1%}"
              + (f" | coverage 80% {ev['coverage_80']}" if "coverage_80" in ev else "")
              + f" -> {'PASS' if ok else 'FAIL: ' + '; '.join(n for n, p in res if not p)}")
    # keep the best passing candidate as the newest version; park the others (never delete evidence)
    keep = min(tried, key=lambda t: (not t[0], t[1]))
    for ok, _, path in tried:
        if path != keep[2]:
            dest = REJECTED / family / path.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), dest)
