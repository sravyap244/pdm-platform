"""Lesson 10.3: the MODEL CARD. One readable page per model version, written automatically from meta.json +
evaluation.json + the gate results, saved as MODEL_CARD.md next to the model. Maintenance managers, auditors
and the next data scientist read this, not the code. Sections follow the "Model Cards for Model Reporting"
idea (intended use, data, metrics, limits), adapted to a plant.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

USE = {
    "autoencoder": ("Flags pump/machine minutes that do not look like healthy operation (anomaly score > 1 for "
                    "3 rows in a row = an alert). Tells the maintenance team WHERE to look, not when it will fail.",
                    "Not a failure-time prediction. Not for machines of another family. Not for idle minutes."),
    "lstm_rul": ("Estimates the remaining useful life (hours, capped at 168 h) from the last 60 minutes of features, "
                 "so planners can schedule the repair before the failure.",
                 "Not reliable beyond 168 h (shown as '> 7 days'). Not for machines whose sensors changed "
                 "since training (drift check). A planning aid: a person decides the work order."),
}


def _rows(d):
    return "\n".join(f"| {k} | {v} |" for k, v in d.items())


def write_model_card(path, stage="", gate_results=(), compare_results=(), champion=None):
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    ev = json.loads((path / "evaluation.json").read_text())
    kind = meta["kind"]
    use, not_for = USE.get(kind, ("", ""))
    if kind == "autoencoder":
        metrics = {**{f"row {k}": v for k, v in ev["rows"].items()},
                   **{f"events {k}": v for k, v in ev["events"].items()},
                   "baseline robust z PR-AUC": (ev.get("baseline_robust_z") or {}).get("pr_auc"),
                   "threshold (healthy val quantile)": meta.get("threshold_quantile"),
                   "cost-optimal quantile (this plant)": ev.get("recommended_quantile")}
        noisy = sorted(ev.get("healthy_alert_rate_by_machine", {}).items(), key=lambda x: -x[1])[:3]
        limits = [f"Noisiest machines (healthy alert rate): {', '.join(f'{m} {r:.1%}' for m, r in noisy)}."]
    else:
        metrics = {**ev["metrics"], **{f"XGBoost {k}": v for k, v in (ev.get("baseline_xgboost") or {}).items()}}
        if "coverage_80" in ev:
            metrics["p10-p90 coverage (target 0.80)"] = ev["coverage_80"]
        worst = sorted(ev.get("mae_by_machine", {}).items(), key=lambda x: -x[1])[:3]
        bias = {b: round(v["bias"], 1) for b, v in ev.get("by_true_rul", {}).items()}
        limits = [f"Bias by true RUL bucket (h, + = too optimistic): {bias}.",
                  f"Worst machines (MAE h): {', '.join(f'{m} {v:.1f}' for m, v in worst)}."]
    limits += ["Trained on simulated data (36 machines, 60 days); real sensors will need recalibration and a shadow period.",
               "Drift: inputs are checked weekly against this model's drift_reference.json (Module 10.5)."]
    gates = "\n".join(f"- {'PASS' if p else 'FAIL'}: {n}" for n, p in gate_results) or "- (not run)"
    vs = "\n".join(f"- {'ok' if p else 'WORSE'}: {n}" for n, p in compare_results) or "- no champion to compare with"
    card = f"""# Model card: {meta['family']} {kind} {meta['version']}

Registry stage: **{stage or 'unregistered'}**   |   champion at registration: {champion or 'none'}
Created {meta['created_at']} | git {meta.get('git_commit') or 'n/a'} | card written {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC

## Intended use
{use}

**Not for:** {not_for}

## Inputs
Feature contract **{meta['contract_version']}** (order hash `{meta['order_hash']}`), {len(meta['features'])} features:
{', '.join(meta['features'])}.
Missing values -> the contract's neutral defaults + imputed flag. Scaler fitted on training data only (scaler.json).

## Model
{meta.get('architecture') or meta.get('hyperparameters')} | seed {meta.get('seed')} | objective {meta.get('objective', 'default')}

## Data
{json.dumps(meta.get('data', {}))}
Split: chronological with a 168 h purge (Module 6). Test period = the last 15% of time.

## Evaluation (test period, evaluate.py)
| Metric | Value |
| --- | --- |
{_rows(metrics)}

## Release gates
{gates}

## Compared with the champion
{vs}

## Known limitations
{chr(10).join('- ' + x for x in limits)}

## Owner and contacts
Owner: ML platform team (data science). Escalation: maintenance planning lead. Rollback: `python -m ml.registry.registry rollback {meta['family']} {kind} "<reason>"`.
"""
    (path / "MODEL_CARD.md").write_text(card, encoding="utf-8")
    return path / "MODEL_CARD.md"


if __name__ == "__main__":
    import sys
    print(write_model_card(sys.argv[1]))
