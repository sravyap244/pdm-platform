"""Lesson 10.5: DATA DRIFT detection. The model learned "what normal looks like" from the training period.
If the live inputs stop looking like that (a sensor replaced, a new product mix, a pipeline bug), the model's
scores become unreliable BEFORE anyone sees a missed failure. Drift monitoring is the early warning.

Three numbers per feature, reference (training data) vs current (recent live data):
  PSI  Population Stability Index. Bin the reference into 10 quantile bins, compare the shares:
       sum((cur - ref) * ln(cur / ref)).  < 0.10 stable | 0.10-0.25 watch | > 0.25 act. Industry standard
       (credit risk), symmetric, does not depend on how many rows you have -> stable thresholds.
  KS   Kolmogorov-Smirnov statistic: the biggest gap between the two cumulative distributions (0..1).
       We alert on the STATISTIC (>= 0.15), NOT the p-value: with thousands of rows per day, the p-value
       says "significant" for differences nobody cares about (experiment X43).
  KL   Kullback-Leibler divergence on the same bins: like PSI but one-directional; reported, not gated.

Why the reference is stored as a PROFILE (bin edges + shares + a 5,000-value sample for KS) in
drift_reference.json next to the model: monitoring must not need the training data, and the reference must
be exactly the period THIS model was trained on (a new champion brings a new reference).

WINDOW: compare the last 7 DAYS, not 1 day. One day of a few machines is not a random sample of "normal":
machines degrade, shifts change, one bad day moves everything. On daily windows PSI is > 0.25 almost every
day with NO drift at all (X43); on 7-day windows it is ~0.05. Drift is a slow, fleet-level question;
fast single-machine problems are what the anomaly model is for.
Per-machine check (machine_drift): a sensor swapped on ONE pump moves the fleet PSI by 1/6 only; comparing
each machine with its own reference period catches it.

Run:  python -m ml.monitoring.drift pump            (last 7 days vs the champion's training period)
      python -m ml.monitoring.drift all --days 7
Writes data/monitoring/drift_<family>.json; exit code 1 if any feature is at "act" (the retrain DAG uses it).
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

EPS = 1e-4
BINS = 10
THRESHOLDS = {"psi_watch": 0.10, "psi_act": 0.25, "ks_act": 0.15}
OUT = Path("data/monitoring")


def _clean(x):
    x = np.asarray(x, dtype=float)
    return x[~np.isnan(x)]


def profile(ref, bins=BINS):
    """Reference profile of one feature: quantile bin edges + share of reference rows per bin."""
    ref = _clean(ref)
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:                                   # (almost) constant feature: one bin around the value
        edges = np.array([ref.min() - 1e-9, ref.max() + 1e-9])
    inner = edges[1:-1]
    shares = np.bincount(np.searchsorted(inner, ref, side="right"), minlength=len(inner) + 1) / len(ref)
    return {"inner_edges": inner.tolist(), "shares": shares.tolist(), "n": int(len(ref)),
            "sample": np.random.default_rng(0).choice(ref, min(len(ref), 5000), replace=False).tolist()}


def _shares(prof, cur):
    inner = np.array(prof["inner_edges"])
    return np.bincount(np.searchsorted(inner, cur, side="right"), minlength=len(inner) + 1) / max(len(cur), 1)


def psi_kl(prof, cur):
    r = np.clip(np.array(prof["shares"]), EPS, None)
    c = np.clip(_shares(prof, _clean(cur)), EPS, None)
    return float(np.sum((c - r) * np.log(c / r))), float(np.sum(c * np.log(c / r)))


def status(psi, ks, limit=None):
    """limit = this feature's CALIBRATED PSI limit (see calibrate); without one, the textbook 0.25 / KS 0.15."""
    if limit is not None:
        return "act" if psi > limit else "watch" if psi > limit / 2 else "ok"
    if psi > THRESHOLDS["psi_act"] or ks >= THRESHOLDS["ks_act"]:
        return "act"
    return "watch" if psi > THRESHOLDS["psi_watch"] else "ok"


def calibrate(reference, rows, features, days=7, factor=1.5, step="1D"):
    """Backtest the drift check on rolling windows of a period where nothing was changed (the training
    period itself) and set each feature's limit above the worst PSI seen there: max(0.25, factor x worst).
    Same idea as the alert threshold (9.2): the number comes from data, not from a blog post. A small
    fleet (6 pumps) swings a lot week to week (which machines are wearing out), so its limits are wide."""
    t = rows.window_start
    ends = pd.date_range(t.min().floor("D") + pd.Timedelta(days=days), t.max().ceil("D"), freq=step)
    worst = {f: 0.0 for f in features}
    for end in ends:
        w = rows[(t >= end - pd.Timedelta(days=days)) & (t < end)]
        for f in features:
            worst[f] = max(worst[f], psi_kl(reference[f], _clean(w[f]))[0])
    return {f: round(max(THRESHOLDS["psi_act"], factor * v), 3) for f, v in worst.items()}


def build_reference(df, features):
    return {f: profile(df[f]) for f in features}


def drift_report(reference, current, features=None, limits=None):
    rows = []
    for f in features or list(reference):
        cur = _clean(current[f])
        psi, kl = psi_kl(reference[f], cur)
        ks = ks_2samp(np.array(reference[f]["sample"]), cur)
        rows.append({"feature": f, "psi": round(psi, 3), "ks": round(float(ks.statistic), 3),
                     "ks_p": float(ks.pvalue), "kl": round(kl, 3), "missing_share": round(float(current[f].isna().mean()), 3),
                     "limit": (limits or {}).get(f), "status": status(psi, ks.statistic, (limits or {}).get(f))})
    return pd.DataFrame(rows).sort_values("psi", ascending=False).reset_index(drop=True)


def summary(report):
    worst = report.iloc[0]
    level = "act" if (report.status == "act").any() else "watch" if (report.status == "watch").any() else "ok"
    return {"level": level, "worst_feature": worst.feature, "worst_psi": float(worst.psi),
            "n_act": int((report.status == "act").sum()), "n_watch": int((report.status == "watch").sum())}


def machine_drift(reference_rows, current_rows, features, factor=1.5):
    """Per machine: its current window vs ITS OWN reference rows, with limits calibrated on its own history."""
    out = []
    for eq, cur in current_rows.groupby("equipment_id"):
        ref = reference_rows[reference_rows.equipment_id == eq]
        if len(ref) < 200 or len(cur) < 50:
            continue
        prof = build_reference(ref, features)
        rep = drift_report(prof, cur, features, calibrate(prof, ref, features, factor=factor))
        out.append({"equipment_id": eq, **summary(rep)})
    return pd.DataFrame(out)


def check_family(family, days=7):
    from ml.data.datasets import family_dataset
    from ml.features.build import build_family_table
    from ml.registry.registry import champion_path
    path = champion_path(family, "autoencoder")
    if path is None:
        from ml.evaluation.evaluate import latest
        path = latest(family, "ae")
    rows, _, feats = family_dataset(family)
    train_end = rows[rows.split == "train"].window_start.max()
    live, _ = build_family_table(family, every=5)                 # every running minute, labelled or not
    ref_rows = live[live.window_start <= train_end]
    current = live[live.window_start > live.window_start.max() - pd.Timedelta(days=days)]
    p = Path(path) / "drift_reference.json"
    if not p.exists():
        prof = build_reference(ref_rows, feats)
        p.write_text(json.dumps({"profile": prof, "limits": calibrate(prof, ref_rows, feats)}))
    ref = json.loads(p.read_text())
    rep = drift_report(ref["profile"], current, feats, ref["limits"])
    per_machine = machine_drift(ref_rows, current, feats)
    s = {"family": family, "model": str(path), "days": days, "rows": len(current), **summary(rep),
         "machines_act": per_machine[per_machine.level == "act"].equipment_id.tolist() if len(per_machine) else [],
         "features": rep.to_dict("records")}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"drift_{family}.json").write_text(json.dumps(s, indent=2, default=str))
    return s, rep


if __name__ == "__main__":
    from schemas.raw_contract import FAMILY_CHANNELS
    args = sys.argv[1:]
    days = int(args[args.index("--days") + 1]) if "--days" in args else 7
    fams = list(FAMILY_CHANNELS) if args[0] == "all" else [args[0]]
    worst = "ok"
    for fam in fams:
        s, rep = check_family(fam, days)
        print(f"{fam:20s} {s['level']:5s} | worst {s['worst_feature']} PSI {s['worst_psi']:.3f} | act {s['n_act']} watch {s['n_watch']}"
              f" | machines to check: {s['machines_act'] or 'none'}")
        worst = "act" if s["level"] == "act" else worst
    sys.exit(1 if worst == "act" else 0)
