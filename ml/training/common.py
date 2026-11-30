"""Shared bits of the training jobs: where to save, how to describe a model (meta.json), MLflow tracking.

Every saved model folder models/<family>/<kind>/<version>/ holds:
  model.keras    the network
  scaler.json    the scaler fitted on TRAIN only (7.9); serving and the edge load this exact file
  meta.json      family, contract version + order_hash (7.10), threshold, metrics vs baseline, data range,
                 git commit, seed, creation time -> the start of the MODEL CARD (Module 10)
SageMaker "script mode" (8.7): the same script runs on AWS; SageMaker sets SM_MODEL_DIR (where to save)
and SM_CHANNEL_TRAIN (input data). Locally they default to models/ and data/.
"""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def model_dir(family, kind):
    root = Path(os.environ.get("SM_MODEL_DIR", "models"))
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    d = root / family / kind / version
    d.mkdir(parents=True, exist_ok=True)
    return d, version


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or None
    except OSError:
        return None


def write_meta(path, **meta):
    meta = {"created_at": datetime.now(timezone.utc).isoformat(), "git_commit": git_commit(), **meta}
    (path / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
    return meta


def track(run_name, params, metrics, artifacts_dir):
    """MLflow: one run per training job (local file store mlruns/; on AWS a SageMaker-managed MLflow server)."""
    try:
        import mlflow
    except ImportError:
        return
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "file:./mlruns"))
    mlflow.set_experiment("pdm-training")
    with mlflow.start_run(run_name=run_name):
        mlflow.log_params({k: str(v) for k, v in params.items()})
        mlflow.log_metrics({k: float(v) for k, v in metrics.items() if isinstance(v, (int, float)) and v is not None})
        mlflow.log_artifacts(str(artifacts_dir))
