"""Lesson 8.7: launching the SAME training scripts on AWS SageMaker ("script mode"). Needs AWS (Module 12).

Script mode = SageMaker starts a container with TensorFlow, copies our code in, and runs our entry point.
It sets environment variables our scripts already read:
  SM_MODEL_DIR      where to save (uploaded to S3 as model.tar.gz when the job ends)
  SM_CHANNEL_TRAIN  where the input data was downloaded from S3
Why bother: big instances only while training (pay per second), every run logged, the same code locally
and in the cloud, and SageMaker Pipelines (Module 10) can chain train -> evaluate -> gate -> register.

Run (after `aws configure` and Module 12's S3 bucket + IAM role):
  python -m ml.training.sagemaker_launch --family pump --kind ae
"""
import argparse


def launch(family, kind, role_arn, bucket, instance="ml.m5.xlarge"):
    from sagemaker.tensorflow import TensorFlow
    estimator = TensorFlow(
        entry_point=f"ml/training/train_{'ae' if kind == 'ae' else 'lstm'}.py",
        source_dir=".",                                   # our repo; requirements.txt is installed
        role=role_arn, instance_count=1, instance_type=instance,
        framework_version="2.16", py_version="py310",
        hyperparameters={"family": family},
        output_path=f"s3://{bucket}/models/{family}/{kind}/",
        environment={"MLFLOW_TRACKING_URI": f"s3://{bucket}/mlruns"},
        max_run=2 * 3600,                                 # stop runaway jobs (cost control)
        tags=[{"Key": "project", "Value": "pdm"}, {"Key": "family", "Value": family}],
    )
    estimator.fit({"train": f"s3://{bucket}/datasets/{family}/"}, wait=False)
    return estimator.latest_training_job.name


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="pump")
    ap.add_argument("--kind", choices=["ae", "lstm"], default="ae")
    ap.add_argument("--role", required=True)
    ap.add_argument("--bucket", required=True)
    a = ap.parse_args()
    print("started", launch(a.family, a.kind, a.role, a.bucket))
