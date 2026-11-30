"""Lessons 7.11-7.12: the feature SELECTION funnel, per family. From ~40 candidates to the few that matter.

Why select at all: fewer features = less data needed, a smaller model for the edge, fewer things that can
drift or break, and an easier story for the maintenance team. Each step removes a different kind of
useless feature; later steps are more expensive, so cheap filters go first:
  1  variance       constant or near-constant columns carry no information
  2  mutual info    MI with the target (RUL): catches any relationship, not only straight lines
  3  redundancy     Spearman |rho| > 0.95: of two near-copies keep the one with higher MI (EDA found many)
  4  permutation importance with XGBoost, walk-forward (4 folds x 7 days, 168 h purge): shuffle one
     feature and measure how much the validation MAE gets worse. Kept if it helps in >= 3 of 4 folds
     (STABILITY: a feature that helps in one lucky week is noise)
  5  domain veto    engineers' must-keep list (physically required even if the data is quiet), must-drop list
  6  AE proxy       the RUL model's ranking isn't automatically right for the anomaly model: check that a
                    simple reconstruction detector (PCA) doesn't get worse with the selected set
Run:  python -m ml.features.selection pump      (or: all)  -> data/features/selection_<family>.json
                                                              + schemas/features/contracts.lock.json
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.feature_selection import mutual_info_regression
from sklearn.inspection import permutation_importance
from sklearn.metrics import average_precision_score
from xgboost import XGBRegressor

from ml.data.splits import walk_forward_folds
from ml.features.build import build_family_table
from ml.features.missing import neutral_defaults
from schemas.features.contract import write_contract
from schemas.raw_contract import FAMILY_CHANNELS

OUT = Path("data/features")
RHO_MAX, MI_MIN, STABLE_FOLDS = 0.95, 0.01, 3
MUST_KEEP = {"vib_kurtosis", "temperature_slope_10m", "band_2x_1x"}      # domain veto: keep
MUST_DROP = set()                                                      # domain veto: drop


def xgb():
    return XGBRegressor(n_estimators=200, max_depth=5, learning_rate=0.1, subsample=0.8,
                        n_jobs=4, random_state=0)


def funnel(df, candidates, target="rul_hours", log=print):
    d = df[df[target].notna()]
    X = d[candidates]
    keep = [c for c in candidates if X[c].std(skipna=True) > 1e-9 and X[c].nunique() > 2]
    log(f"  1 variance      {len(candidates)} -> {len(keep)}")

    sample = d.sample(min(20000, len(d)), random_state=0)
    mi = pd.Series(mutual_info_regression(sample[keep].fillna(sample[keep].median()), sample[target],
                                          random_state=0), index=keep)
    keep = [c for c in keep if mi[c] >= MI_MIN or c in MUST_KEEP]
    log(f"  2 mutual info   -> {len(keep)}  (top: {', '.join(mi.sort_values(ascending=False).index[:4])})")

    rho = sample[keep].corr(method="spearman").abs()
    dropped = set()
    for a in sorted(keep, key=lambda c: -mi[c]):
        if a in dropped:
            continue
        for b in keep:
            if b != a and b not in dropped and rho.loc[a, b] > RHO_MAX and b not in MUST_KEEP:
                dropped.add(b)
    keep = [c for c in keep if c not in dropped]
    log(f"  3 redundancy    -> {len(keep)}  (removed {len(dropped)} near-copies)")

    votes = pd.Series(0, index=keep)
    for train, val in walk_forward_folds(d):
        model = xgb().fit(train[keep], train[target])
        v = val.sample(min(4000, len(val)), random_state=0)
        imp = permutation_importance(model, v[keep], v[target], scoring="neg_mean_absolute_error",
                                     n_repeats=3, random_state=0, n_jobs=1)
        votes += (pd.Series(imp.importances_mean, index=keep) > 0.05).astype(int)   # > 3 minutes of MAE
    stable = [c for c in keep if votes[c] >= STABLE_FOLDS]
    log(f"  4 permutation   -> {len(stable)} stable in >= {STABLE_FOLDS}/4 folds")

    final = [c for c in candidates if (c in stable or c in MUST_KEEP) and c in df.columns and c not in MUST_DROP]
    log(f"  5 domain veto   -> {len(final)}  (kept by veto: {sorted(set(final) - set(stable)) or 'none'})")
    return final, {"mi": mi.round(4).to_dict(), "votes": votes.to_dict()}


def ae_proxy(df, features, all_features):
    """PR-AUC of a PCA reconstruction detector (near failure = RUL < 24 h). A preview of the AutoEncoder."""
    d = df[df.rul_hours.notna()]
    cut = d.window_start.quantile(0.7)
    train, test = d[(d.window_start < cut) & (d.rul_hours >= 168)], d[d.window_start >= cut]
    out = {}
    for name, cols in (("all", all_features), ("selected", features)):
        med = train[cols].median()
        mu, sd = train[cols].fillna(med).mean(), train[cols].fillna(med).std().replace(0, 1)
        Xtr, Xte = ((train[cols].fillna(med) - mu) / sd).to_numpy(), ((test[cols].fillna(med) - mu) / sd).to_numpy()
        pca = PCA(n_components=min(4, len(cols) - 1)).fit(Xtr)
        err = ((Xte - pca.inverse_transform(pca.transform(Xte))) ** 2).mean(1)
        out[name] = round(float(average_precision_score(test.rul_hours < 24, err)), 3)
    return out


def run(family):
    print(f"\n{family}")
    df, candidates = build_family_table(family)
    final, info = funnel(df, candidates)
    proxy = ae_proxy(df, final, [c for c in candidates if df[c].std(skipna=True) > 1e-9])
    print(f"  6 AE proxy      PR-AUC all {proxy['all']} vs selected {proxy['selected']}")
    defaults = neutral_defaults(family) | {c: 0.0 for c in candidates if c.endswith("_z") or "_slope_" in c}
    contract = write_contract(family, final, defaults)
    print(f"  -> {contract.version}: {', '.join(final)}  (hash {contract.order_hash})")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"selection_{family}.json").write_text(json.dumps(
        {"family": family, "candidates": candidates, "selected": final, "ae_proxy": proxy, **info}, indent=2))
    return final


if __name__ == "__main__":
    for fam in (list(FAMILY_CHANNELS) if sys.argv[1] == "all" else [sys.argv[1]]):
        run(fam)
