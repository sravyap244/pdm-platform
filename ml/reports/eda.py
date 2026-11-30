"""Lesson 6.1-6.2: the EDA report, per family, on Gold features. Not a one-off notebook: it runs on a schedule
and writes a durable report (JSON + charts) so a reviewer can see what the data looked like at training time.

Questions it answers BEFORE any modelling, and why each matters:
  rows per machine / plant / day      ingestion gaps, imbalance between plants
  missing % per feature (imputed)     imputation and exclusion decisions (Lesson 4.2)
  distributions + skew                scaling choice (Lesson 7.9), physical sanity
  Spearman correlation > 0.9 pairs    redundancy -> feature selection (Lesson 7.11)
  class balance (RUL < 24 h)          metric choice: PR-AUC, not accuracy (Module 9)
  RUL distribution + censoring        is the LSTM trainable at all? (Module 5 labels)
  hourly profile                      shift patterns / idle nights -> regime features (Lesson 7.6)
  per-plant and per-machine shift     plant normalisation / per-machine baselines (Lesson 7.7)

Run:  python -m ml.reports.eda pump        -> data/reports/eda/pump/report.json + 4 PNG charts
      python -m ml.reports.eda all
The report path + git commit go into the model card (Module 10): "what did the training data look like?"
is answered with a link, not a memory.
"""
import json
import subprocess
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
from scipy import stats

from ml.data.load import family_frame
from schemas.raw_contract import FAMILY_CHANNELS

matplotlib.use("Agg")                     # write PNG files, no screen needed
import matplotlib.pyplot as plt  # noqa: E402

OUT = Path("data/reports/eda")


def eda_report(df, family, features):
    X = df[features]
    rep = {"family": family, "rows": int(len(df)), "machines": int(df.equipment_id.nunique()),
           "date_range": [str(df.window_start.min()), str(df.window_start.max())]}
    rep["rows_per_machine_day"] = (df.groupby(["equipment_id", df.window_start.dt.date]).size()
                                   .describe().round(1).to_dict())
    rep["missing_pct"] = (df["imputed"].explode().dropna().value_counts() / len(df) * 100).round(2).to_dict()
    rep["describe"] = X.describe(percentiles=[.01, .5, .99]).round(3).to_dict()
    rep["skew_top"] = X.skew().abs().sort_values(ascending=False).head(5).round(2).to_dict()
    corr = X.corr(method="spearman")
    rep["high_corr_pairs"] = [(a, b, round(float(corr.loc[a, b]), 3))
                              for i, a in enumerate(features) for b in features[i + 1:]
                              if abs(corr.loc[a, b]) > 0.9]
    lab = df.rul_hours.dropna()
    rep["labelled_share"] = round(float(df.rul_hours.notna().mean()), 3)
    rep["positives_rul_lt_24h_pct"] = round(float((lab < 24).mean() * 100), 2)
    rep["rul_hist"] = dict(zip(["0-6", "6-12", "12-24", "24-48", "48-72", "72-120", "120-168"],
                               np.histogram(lab, bins=[0, 6, 12, 24, 48, 72, 120, 168.01])[0].tolist()))
    temp = f"{FAMILY_CHANNELS[family][0]}_mean"
    hourly = df.groupby(df.window_start.dt.hour)[temp].mean()
    rep["hourly_range_" + temp] = round(float(hourly.max() - hourly.min()), 3)
    healthy = df[df.phase == "healthy"] if "phase" in df else df
    rep["plant_ks"] = {p: round(float(stats.ks_2samp(g[temp], healthy[temp]).statistic), 3)
                       for p, g in healthy.groupby("plant_id")}
    per_machine = healthy.groupby("equipment_id")[temp].median()
    rep["machine_offset_" + temp] = {"min": round(float(per_machine.min()), 2),
                                     "max": round(float(per_machine.max()), 2),
                                     "spread_vs_wobble": round(float((per_machine.max() - per_machine.min())
                                                                     / healthy[temp].std()), 1)}
    return rep, corr, hourly


def charts(df, family, features, corr, hourly, out):
    fig, axes = plt.subplots(2, 3, figsize=(13, 7))
    for ax, f in zip(axes.flat, features[:6]):
        ax.hist(df[f].dropna(), bins=60)
        ax.set_title(f, fontsize=9)
    fig.suptitle(f"{family}: feature distributions")
    fig.tight_layout()
    fig.savefig(out / "distributions.png", dpi=90)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 8))
    im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(features)), features, rotation=90, fontsize=6)
    ax.set_yticks(range(len(features)), features, fontsize=6)
    fig.colorbar(im)
    ax.set_title(f"{family}: Spearman correlation")
    fig.tight_layout()
    fig.savefig(out / "correlation.png", dpi=90)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 4))
    ax.hist(df.rul_hours.dropna(), bins=56)
    ax.set_xlabel("RUL (hours, capped at 168)")
    ax.set_title(f"{family}: RUL label distribution")
    fig.tight_layout()
    fig.savefig(out / "rul_hist.png", dpi=90)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 4))
    hourly.plot(ax=ax, marker="o")
    ax.set_xlabel("hour of day (UTC)")
    ax.set_title(f"{family}: hourly profile of {hourly.name}")
    fig.tight_layout()
    fig.savefig(out / "hourly_profile.png", dpi=90)
    plt.close(fig)


def run(family):
    df, features = family_frame(family, every=5)
    rep, corr, hourly = eda_report(df, family, features)
    try:
        rep["git_commit"] = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                           text=True).stdout.strip() or None
    except OSError:
        rep["git_commit"] = None
    out = OUT / family
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rep, indent=2, default=str))
    charts(df, family, features, corr, hourly, out)
    print(f"{family:20s} rows {rep['rows']:7,d} | features {len(features)} | high-corr pairs "
          f"{len(rep['high_corr_pairs']):2d} | RUL<24h {rep['positives_rul_lt_24h_pct']:5.2f}% | "
          f"plant KS {rep['plant_ks']} | machine spread {rep[next(k for k in rep if k.startswith('machine_offset'))]['spread_vs_wobble']}x wobble")
    return rep


if __name__ == "__main__":
    fams = list(FAMILY_CHANNELS) if sys.argv[1] == "all" else [sys.argv[1]]
    for fam in fams:
        run(fam)
