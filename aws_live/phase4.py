"""Phase 4 driver (laptop): SageMaker training pipeline -> gates -> Model Registry -> serverless endpoint.
  python -m aws_live.phase4 quota                    can this account run an ml.m5.large training job?
  python -m aws_live.phase4 prepare  --family pump   build the training data from YOUR laptop dataset + upload it and the code
  python -m aws_live.phase4 pipeline --family pump   create/update the SageMaker Pipeline and run it, print each step
  python -m aws_live.phase4 approve  --family pump   approve the newest registered model (the human decision)
  python -m aws_live.phase4 endpoint --family pump   deploy it as a serverless endpoint, score 6 minutes, delete it
  python -m aws_live.phase4 cleanup  --family pump   delete its model packages (needed before 'down 4')
Only boto3 is used (no SageMaker SDK): the pipeline definition below is the JSON SageMaker itself reads.
"""
import argparse
import io
import json
import tarfile
import time

import numpy as np

from aws_live.common import session

S = session()
REGION = S.region_name or "ap-south-1"
ACCT = S.client("sts").get_caller_identity()["Account"]
ART = f"pdm-artifacts-{ACCT}"
ROLE = f"arn:aws:iam::{ACCT}:role/pdm-sagemaker-exec"
TRAIN_IMAGE = f"763104351884.dkr.ecr.{REGION}.amazonaws.com/tensorflow-training:2.13-cpu-py310"
SERVE_IMAGE = f"763104351884.dkr.ecr.{REGION}.amazonaws.com/tensorflow-inference:2.13-cpu"
GATE_PR_AUC = 0.80          # same AE gates as ml/evaluation/gates.py
GATE_GAP = -0.01            # PR-AUC must be >= baseline - 0.01
METRICS = ["pr_auc", "baseline_pr_auc", "gap_vs_baseline", "alert_rate_healthy_test", "positive_rate"]
sm = S.client("sagemaker")


def names(family):
    short = family.replace("_", "-")                 # SageMaker names allow letters, digits and '-' only
    return {"pipeline": f"pdm-{short}-ae", "group": f"pdm-{short}-ae",
            "data": f"s3://{ART}/sagemaker/datasets/{family}/", "code": f"s3://{ART}/sagemaker/code/sm_ae.tar.gz",
            "models": f"s3://{ART}/sagemaker/models/{family}-ae", "endpoint": f"pdm-{short}-ae"}


def quota():
    sq = S.client("service-quotas")
    for page in sq.get_paginator("list_service_quotas").paginate(ServiceCode="sagemaker"):
        for q in page["Quotas"]:
            if q["QuotaName"] in ("ml.m5.large for training job usage", "ml.m5.large for spot training job usage",
                                  "Maximum total concurrency that can be allocated across all serverless endpoints"):
                print(f"{q['QuotaName']:85s} {q['Value']:g}")
    print("You need at least 1 for 'ml.m5.large for training job usage'.")


def prepare(family):
    from ml.data.datasets import family_dataset, healthy_train_val
    from schemas.features.contract import load_contract
    rows, _, feats = family_dataset(family)
    healthy, val_h = healthy_train_val(rows, feats)
    test = rows[rows.split == "test"]
    buf = io.BytesIO()
    np.savez_compressed(buf, features=np.array(feats), healthy_train=healthy[feats].to_numpy("float32"),
                        healthy_val=val_h[feats].to_numpy("float32"), test=test[feats].to_numpy("float32"),
                        y_test=(test.rul_hours < 24).to_numpy(), healthy_test=(test.rul_hours >= 168).to_numpy(),
                        order_hash=np.array(load_contract(family).order_hash))
    s3, n = S.client("s3"), names(family)
    s3.put_object(Bucket=ART, Key=n["data"].split(ART + "/")[1] + "data.npz", Body=buf.getvalue())
    code = io.BytesIO()
    with tarfile.open(fileobj=code, mode="w:gz") as tar:
        tar.add("aws_live/sm/train_ae.py", arcname="train_ae.py")
    s3.put_object(Bucket=ART, Key=n["code"].split(ART + "/")[1], Body=code.getvalue())
    print(f"{family}: {len(feats)} features | healthy train {len(healthy):,} | healthy val {len(val_h):,} | test {len(test):,}")
    print(f"uploaded {n['data']}data.npz ({len(buf.getvalue()) / 1e6:.1f} MB) and {n['code']}")


def definition(family, instance):
    n = names(family)
    train = {
        "Name": "Train", "Type": "Training",
        "Arguments": {
            "AlgorithmSpecification": {
                "TrainingInputMode": "File", "TrainingImage": TRAIN_IMAGE,
                "MetricDefinitions": [{"Name": m, "Regex": f"METRIC {m}=([-0-9.]+)"} for m in METRICS]},
            "OutputDataConfig": {"S3OutputPath": n["models"]},
            "StoppingCondition": {"MaxRuntimeInSeconds": 1800},
            "ResourceConfig": {"VolumeSizeInGB": 30, "InstanceCount": 1, "InstanceType": instance},
            "RoleArn": ROLE,
            "InputDataConfig": [{"ChannelName": "train", "DataSource": {"S3DataSource": {
                "S3DataType": "S3Prefix", "S3Uri": n["data"], "S3DataDistributionType": "FullyReplicated"}}}],
            "HyperParameters": {"family": json.dumps(family), "sagemaker_program": json.dumps("train_ae.py"),
                                "sagemaker_submit_directory": json.dumps(n["code"]),
                                "sagemaker_container_log_level": "20", "sagemaker_region": json.dumps(REGION)},
            "ProfilerConfig": {"DisableProfiler": True}}}
    register = {
        "Name": "Register", "Type": "RegisterModel",
        "Arguments": {
            "ModelPackageGroupName": n["group"],
            "ModelPackageDescription": f"{family} AutoEncoder, passed the gates",
            "InferenceSpecification": {
                "Containers": [{"Image": SERVE_IMAGE, "Environment": {},
                                "ModelDataUrl": {"Get": "Steps.Train.ModelArtifacts.S3ModelArtifacts"},
                                "Framework": "TENSORFLOW", "FrameworkVersion": "2.13"}],
                "SupportedContentTypes": ["application/json"], "SupportedResponseMIMETypes": ["application/json"],
                "SupportedRealtimeInferenceInstanceTypes": ["ml.m5.large"],
                "SupportedTransformInstanceTypes": ["ml.m5.large"]},
            "ModelApprovalStatus": "PendingManualApproval"}}
    fail = {"Name": "GateFailed", "Type": "Fail",
            "Arguments": {"ErrorMessage": f"{family} AE did not pass the gates (PR-AUC >= {GATE_PR_AUC} and >= baseline - 0.01)"}}
    gates = {
        "Name": "Gates", "Type": "Condition",
        "Arguments": {
            "Conditions": [
                {"Type": "GreaterThanOrEqualTo", "LeftValue": {"Get": "Steps.Train.FinalMetricDataList['pr_auc'].Value"},
                 "RightValue": GATE_PR_AUC},
                {"Type": "GreaterThanOrEqualTo",
                 "LeftValue": {"Get": "Steps.Train.FinalMetricDataList['gap_vs_baseline'].Value"},
                 "RightValue": GATE_GAP}],
            "IfSteps": [register], "ElseSteps": [fail]}}
    return json.dumps({"Version": "2020-12-01", "Metadata": {}, "Parameters": [], "Steps": [train, gates]})


def pipeline(family, instance):
    n = names(family)
    body = dict(PipelineName=n["pipeline"], PipelineDefinition=definition(family, instance), RoleArn=ROLE,
                PipelineDescription=f"PdM {family} AutoEncoder: train -> gates -> register")
    try:
        sm.update_pipeline(**body)
        print("pipeline updated:", n["pipeline"])
    except sm.exceptions.ResourceNotFound:
        sm.create_pipeline(**body)
        print("pipeline created:", n["pipeline"])
    arn = sm.start_pipeline_execution(PipelineName=n["pipeline"])["PipelineExecutionArn"]
    print("execution started (about 6-10 minutes; watch it in SageMaker -> Pipelines too)")
    seen = {}
    while True:
        status = sm.describe_pipeline_execution(PipelineExecutionArn=arn)["PipelineExecutionStatus"]
        steps = sm.list_pipeline_execution_steps(PipelineExecutionArn=arn)["PipelineExecutionSteps"]
        for s in reversed(steps):
            if seen.get(s["StepName"]) != s["StepStatus"]:
                seen[s["StepName"]] = s["StepStatus"]
                print(f"  {time.strftime('%H:%M:%S')}  {s['StepName']:12s} {s['StepStatus']}  {s.get('FailureReason', '')[:200]}")
        if status in ("Succeeded", "Failed", "Stopped"):
            break
        time.sleep(30)
    print("pipeline:", status)
    for s in steps:
        job = s.get("Metadata", {}).get("TrainingJob", {}).get("Arn")
        if job:
            d = sm.describe_training_job(TrainingJobName=job.split("/")[-1])
            print("training job:", d["TrainingJobName"], "|", d["TrainingJobStatus"],
                  "| billable seconds:", d.get("BillableTimeInSeconds"))
            for m in d.get("FinalMetricDataList", []):
                print(f"   {m['MetricName']:25s} {m['Value']:.4f}")
            if d.get("FailureReason"):
                print("   failure:", d["FailureReason"][:400])
        pkg = s.get("Metadata", {}).get("RegisterModel", {}).get("Arn")
        if pkg:
            print("registered:", pkg)


def latest_package(family):
    pk = sm.list_model_packages(ModelPackageGroupName=names(family)["group"], SortBy="CreationTime",
                                SortOrder="Descending", MaxResults=1)["ModelPackageSummaryList"]
    if not pk:
        raise SystemExit("no registered model yet: run 'pipeline' first")
    return pk[0]


def approve(family):
    p = latest_package(family)
    sm.update_model_package(ModelPackageArn=p["ModelPackageArn"], ModelApprovalStatus="Approved",
                            ApprovalDescription="approved by sravya-admin after reviewing the gates")
    print("approved:", p["ModelPackageArn"])


def endpoint(family):
    n, p = names(family), latest_package(family)
    if p["ModelApprovalStatus"] != "Approved":
        raise SystemExit(f"newest model is {p['ModelApprovalStatus']}: run 'approve' first")
    name = n["endpoint"]
    sm.create_model(ModelName=name, ExecutionRoleArn=ROLE, Containers=[{"ModelPackageName": p["ModelPackageArn"]}])
    sm.create_endpoint_config(EndpointConfigName=name, ProductionVariants=[{
        "VariantName": "AllTraffic", "ModelName": name,
        "ServerlessConfig": {"MemorySizeInMB": 2048, "MaxConcurrency": 1}}])
    sm.create_endpoint(EndpointName=name, EndpointConfigName=name)
    print("creating serverless endpoint", name, "(3-6 minutes)...")
    try:
        sm.get_waiter("endpoint_in_service").wait(EndpointName=name, WaiterConfig={"Delay": 30, "MaxAttempts": 30})
        print("endpoint InService")
        body = S.client("s3").get_object(Bucket=ART, Key=n["data"].split(ART + "/")[1] + "data.npz")["Body"].read()
        d = np.load(io.BytesIO(body))
        healthy, failing = np.where(d["healthy_test"])[0][:3], np.where(d["y_test"])[0][-3:]
        rows = d["test"][np.r_[healthy, failing]]
        rt = S.client("sagemaker-runtime")
        out = json.loads(rt.invoke_endpoint(EndpointName=name, ContentType="application/json",
                                            Body=json.dumps({"instances": rows.tolist()}))["Body"].read())
        preds = out["predictions"]
        for kind, pr in zip(["healthy"] * 3 + ["<24 h before failure"] * 3, preds):
            score = pr["anomaly_score"] if isinstance(pr, dict) else pr
            print(f"  {kind:22s} anomaly score {score:8.2f}  -> {'ALERT' if score > 1 else 'ok'}")
    finally:
        for f, k in ((sm.delete_endpoint, "EndpointName"), (sm.delete_endpoint_config, "EndpointConfigName"),
                     (sm.delete_model, "ModelName")):
            try:
                f(**{k: name})
            except Exception as e:                       # noqa: BLE001 - keep deleting the rest
                print("  cleanup:", str(e)[:120])
        print("endpoint, endpoint config and model deleted (nothing left running)")


def cleanup(family):
    group = names(family)["group"]
    for p in sm.list_model_packages(ModelPackageGroupName=group, MaxResults=100)["ModelPackageSummaryList"]:
        sm.delete_model_package(ModelPackageName=p["ModelPackageArn"])
        print("deleted", p["ModelPackageArn"])
    print("model packages removed; 'down 4' can now delete the groups")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["quota", "prepare", "pipeline", "approve", "endpoint", "cleanup"])
    ap.add_argument("--family", default="pump")
    ap.add_argument("--instance", default="ml.m5.large")
    a = ap.parse_args()
    {"quota": quota, "prepare": lambda: prepare(a.family), "pipeline": lambda: pipeline(a.family, a.instance),
     "approve": lambda: approve(a.family), "endpoint": lambda: endpoint(a.family),
     "cleanup": lambda: cleanup(a.family)}[a.action]()