"""Lesson 12.2: the training pipeline of Module 10 as a SageMaker Pipeline (one per family and kind).
Needs an AWS account, the `sagemaker` SDK (pip install sagemaker) and Module 12's Terraform (role, buckets,
model package groups). NOT runnable on the laptop; ml.pipelines.train_pipeline is the local twin, with the
same steps and the same scripts:

  Train      TrainingStep     ml/training/train_ae.py | train_lstm.py in script mode (SM_MODEL_DIR ...)
  Evaluate   ProcessingStep   ml/evaluation/evaluate.py -> evaluation.json, declared as a PropertyFile
  Gate       ConditionStep    reads evaluation.json; the SAME thresholds as ml/evaluation/gates.py (GATES)
  Register   ModelStep        model package group pdm-<env>-<family>-<kind>, PendingManualApproval
  (else)     FailStep         the pipeline ends red with the reason; nothing is registered
Approval stays human (the pipeline role is denied UpdateModelPackage in Terraform); the EventBridge rule
"model package Approved" makes the API reload (modules/eventbridge).

Run:  python -m ml.pipelines.sagemaker_pipeline --family pump --kind ae --role <arn> --bucket <artifacts bucket> --env dev
"""
import argparse

from ml.evaluation.gates import GATES


def build(family, kind, role, bucket, env, instance="ml.m5.xlarge"):
    from sagemaker.processing import ProcessingInput, ProcessingOutput, ScriptProcessor
    from sagemaker.tensorflow import TensorFlow
    from sagemaker.workflow.condition_step import ConditionStep
    from sagemaker.workflow.conditions import ConditionGreaterThanOrEqualTo, ConditionLessThanOrEqualTo
    from sagemaker.workflow.fail_step import FailStep
    from sagemaker.workflow.functions import JsonGet
    from sagemaker.workflow.model_step import ModelStep
    from sagemaker.workflow.pipeline import Pipeline
    from sagemaker.workflow.pipeline_context import PipelineSession
    from sagemaker.workflow.properties import PropertyFile
    from sagemaker.workflow.steps import ProcessingStep, TrainingStep
    from sagemaker.tensorflow import TensorFlowModel

    sess = PipelineSession()
    name = f"pdm-{env}-{family}-{kind}".replace("_", "-")
    est = TensorFlow(entry_point=f"ml/training/train_{kind}.py", source_dir=".", role=role, instance_count=1,
                     instance_type=instance, framework_version="2.16", py_version="py310",
                     hyperparameters={"family": family}, output_path=f"s3://{bucket}/models/{family}/{kind}/",
                     use_spot_instances=True, max_run=2 * 3600, max_wait=4 * 3600, sagemaker_session=sess)
    train = TrainingStep(name="Train", step_args=est.fit({"train": f"s3://{bucket}/datasets/{family}/"}))

    report = PropertyFile(name="Evaluation", output_name="evaluation", path="evaluation.json")
    proc = ScriptProcessor(image_uri=est.training_image_uri(), command=["python3"], role=role, instance_count=1,
                           instance_type="ml.m5.large", sagemaker_session=sess)
    evaluate = ProcessingStep(
        name="Evaluate", property_files=[report],
        step_args=proc.run(code="ml/evaluation/evaluate.py",
                           inputs=[ProcessingInput(source=train.properties.ModelArtifacts.S3ModelArtifacts,
                                                   destination="/opt/ml/processing/model")],
                           outputs=[ProcessingOutput(output_name="evaluation", source="/opt/ml/processing/evaluation")]))

    if kind == "ae":
        conds = [ConditionGreaterThanOrEqualTo(left=JsonGet(step_name="Evaluate", property_file=report, json_path="rows.pr_auc"),
                                               right=GATES["ae_pr_auc_min"]),
                 ConditionLessThanOrEqualTo(left=JsonGet(step_name="Evaluate", property_file=report,
                                                         json_path="events.false_alarms_per_machine_week"),
                                            right=GATES["ae_fa_per_week_max"])]
    else:
        conds = [ConditionLessThanOrEqualTo(left=JsonGet(step_name="Evaluate", property_file=report, json_path="metrics.mae_le48"),
                                            right=GATES["lstm_mae48_max"]),
                 ConditionLessThanOrEqualTo(left=JsonGet(step_name="Evaluate", property_file=report, json_path="metrics.late_rate"),
                                            right=GATES["lstm_late_max"])]
    model = TensorFlowModel(model_data=train.properties.ModelArtifacts.S3ModelArtifacts, role=role,
                            framework_version="2.16", sagemaker_session=sess)
    register = ModelStep(name="Register", step_args=model.register(
        content_types=["application/json"], response_types=["application/json"],
        inference_instances=["ml.m5.large"], transform_instances=["ml.m5.large"],
        model_package_group_name=f"{name.replace('-ae', '-autoencoder').replace('-lstm', '-lstm-rul')}",
        approval_status="PendingManualApproval"))
    fail = FailStep(name="GatesFailed", error_message="release gates failed: see evaluation.json")
    gate = ConditionStep(name="Gates", conditions=conds, if_steps=[register], else_steps=[fail])
    return Pipeline(name=name, steps=[train, evaluate, gate], sagemaker_session=sess)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for a in ("--family", "--kind", "--role", "--bucket", "--env"):
        ap.add_argument(a, required=True)
    a = ap.parse_args()
    p = build(a.family, a.kind, a.role, a.bucket, a.env)
    p.upsert(role_arn=a.role)
    print("started", p.start().arn)
