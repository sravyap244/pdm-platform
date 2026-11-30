"""Lesson 10.2: the training PIPELINE: train -> evaluate -> gate -> model card -> register. One command, the same
steps every time, no copy-pasted notebook numbers. A model that fails a gate is still saved and registered as
"rejected" (evidence), but it can never be promoted.

  step       local (here)                         on AWS (SageMaker Pipelines, same scripts in script mode)
  train      ml.training.train_ae / train_lstm    TrainingStep  (SM_MODEL_DIR, SM_CHANNEL_TRAIN)
  evaluate   ml.evaluation.evaluate               ProcessingStep -> evaluation.json as a PropertyFile
  gate       ml.evaluation.gates.check            ConditionStep (reads the PropertyFile)
  register   ml.registry.registry.register        RegisterModel  (model package group per family + kind,
                                                                   status PendingManualApproval)
Promotion (shadow -> canary -> champion) is NOT in this pipeline: it needs days of live data and a person's
approval. scripts/release_demo.py walks through it.

Run:  python -m ml.pipelines.train_pipeline --family pump --kind ae
      python -m ml.pipelines.train_pipeline --family pump --kind lstm --objective quantile
Exit code 0 = registered as challenger, 1 = rejected (Airflow / CI marks the task red).
"""
import argparse
import sys
from pathlib import Path


def run(family, kind, objective="mae", **train_args):
    from ml.evaluation.evaluate import evaluate
    from ml.registry.registry import register
    if kind == "ae":
        from ml.training import train_ae
        meta = train_ae.main(family, **train_args)
    else:
        from ml.training import train_lstm
        meta = train_lstm.main(family, objective=objective, **train_args)
    path = Path("models") / family / kind / meta["version"]
    evaluate(path)
    stage, results = register(path, reason=f"train_pipeline {kind} objective={objective}")
    print(f"\n{family} {kind} {meta['version']} -> {stage.upper()}")
    for name, ok in results:
        print(f"   {'ok  ' if ok else 'FAIL'} {name}")
    print(f"   model card: {path / 'MODEL_CARD.md'}")
    return stage, path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", required=True)
    ap.add_argument("--kind", choices=["ae", "lstm"], required=True)
    ap.add_argument("--objective", default="mae", choices=["mae", "late2", "quantile"])
    a = ap.parse_args()
    stage, _ = run(a.family, a.kind, a.objective)
    sys.exit(0 if stage == "challenger" else 1)
