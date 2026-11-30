"""Phase 6b: the NIGHTLY DAG. Airflow (Docker on your laptop) conducts the real AWS jobs in the right order:

  sap_export -> build_labels -> label_checks -> drift_check -> decide --> retrain_pump  (SageMaker Pipeline)
                                                                      |-> investigate_drift
                                                                      '-> no_retrain
Each step starts only if the one before succeeded; AWS steps retry once. Airflow never APPROVES a model:
the SageMaker Pipeline only registers it as pending; a person approves (Lesson 10.3).
Retraining policy (Lesson 10.6): drift -> investigate first, never retrain blindly; retrain when asked
(trigger with {"force_retrain": true}) or when enough NEW failures arrived since the champion was trained.
Lineage: every task declares what it reads (inlets) and writes (outlets); the OpenLineage provider turns them
into lineage events (here written to lineage/events.jsonl, in a company sent to Marquez / DataZone).
In production this DAG REPLACES the separate EventBridge / Glue triggers; here it runs on demand.
"""
import time
from datetime import datetime, timedelta, timezone

import boto3
from airflow import DAG
from airflow.lineage.entities import File
from airflow.models.param import Param
from airflow.operators.empty import EmptyOperator
from airflow.operators.python import BranchPythonOperator, PythonOperator

REGION = "ap-south-1"
FAMILIES = ["pump", "conveyor", "motor", "cnc_machine", "press_machine", "robotic_welding_arm"]
MIN_NEW_FAILURES = 3


def aws(name):
    return boto3.client(name, region_name=REGION)


def acct():
    return aws("sts").get_caller_identity()["Account"]


def lake(path=""):
    return File(url=f"s3://pdm-lake-ACCOUNT/{path}")              # lineage names; the account is masked


def athena(sql):
    ath = aws("athena")
    q = ath.start_query_execution(QueryString=sql, WorkGroup="primary", ResultConfiguration={
        "OutputLocation": f"s3://pdm-athena-{acct()}/results/"})["QueryExecutionId"]
    while True:
        st = ath.get_query_execution(QueryExecutionId=q)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(2)
    if st["State"] != "SUCCEEDED":
        raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason', '')} | {sql}")
    rows = ath.get_query_results(QueryExecutionId=q)["ResultSet"]["Rows"]
    return [[c.get("VarCharValue") for c in r["Data"]] for r in rows][1:]


def glue_run(job):
    glue = aws("glue")
    rid = glue.start_job_run(JobName=job)["JobRunId"]
    print(f"Glue {job} run {rid}")
    while True:
        jr = glue.get_job_run(JobName=job, RunId=rid)["JobRun"]
        if jr["JobRunState"] in ("SUCCEEDED", "FAILED", "STOPPED", "TIMEOUT", "ERROR"):
            break
        time.sleep(20)
    if jr["JobRunState"] != "SUCCEEDED":
        raise RuntimeError(f"Glue {job}: {jr['JobRunState']} {jr.get('ErrorMessage', '')}")
    print(f"Glue {job}: SUCCEEDED in {jr.get('ExecutionTime')} s")


# ---------------------------------------------------------------- the tasks
def sap_export():
    import json
    r = aws("lambda").invoke(FunctionName="pdm-sap-mock", Payload=json.dumps({"action": "export"}).encode())
    out = json.loads(r["Payload"].read())
    if "FunctionError" in r:
        raise RuntimeError(out)
    print("SAP export:", out)
    return out.get("exported", 0)


def build_labels():
    glue_run("pdm-labels")


def label_checks():
    """The gate before anything trains (Lesson 5.6): stop the night if the labels look wrong."""
    checks = {
        "work orders exist": ("SELECT count(*) FROM pdm_silver.work_orders", lambda v: v > 0),
        "failures exist": ("SELECT count(*) FROM pdm_gold.failures", lambda v: v > 0),
        "RUL within 0-168 h": ("SELECT count(*) FROM pdm_gold.rul_labels WHERE rul_hours < 0 OR rul_hours > 168", lambda v: v == 0),
        "no duplicate failures": ("SELECT count(*) - count(DISTINCT equipment_id || cast(failure_ts AS varchar)) FROM pdm_gold.failures",
                                  lambda v: v == 0),
        "labels for every machine": ("SELECT count(DISTINCT equipment_id) FROM pdm_gold.rul_labels", lambda v: v >= 30),
    }
    bad = []
    for name, (sql, ok) in checks.items():
        v = int(float(athena(sql)[0][0]))
        print(f"  {'PASS' if ok(v) else 'FAIL'}  {name:26s} value {v}")
        if not ok(v):
            bad.append(name)
    if bad:
        raise RuntimeError(f"label checks failed: {bad} -> nothing downstream runs tonight")


def drift_check():
    import json
    glue_run("pdm-drift")
    s3, day = aws("s3"), datetime.now(timezone.utc).strftime("%Y-%m-%d")
    levels = {}
    for fam in FAMILIES:
        r = json.loads(s3.get_object(Bucket=f"pdm-lake-{acct()}", Key=f"gold/drift_reports/dt={day}/{fam}.json")["Body"].read())
        levels[fam] = r["level"]
        print(f"  {fam:20s} {r['level']:6s} max PSI {r['max_psi']:.3f}  over limit: {r['features_over_limit'] or '-'}")
    return levels


def decide(ti, params):
    levels = ti.xcom_pull(task_ids="drift_check") or {}
    drifting = [f for f, lvl in levels.items() if lvl == "act"]
    new_failures = int(athena("SELECT count(*) FROM pdm_bronze.sap_work_orders WHERE source_file NOT LIKE '%dt=history%' "
                              "AND order_type = 'PM01' AND regexp_like(close_code, '^F[0-9]{2}$')")[0][0])
    print(f"drifting families: {drifting or 'none'} | new real failures since the training data: {new_failures}"
          f" | force_retrain: {params['force_retrain']}")
    nxt = []
    if drifting:
        nxt.append("investigate_drift")                     # Lesson 10.6: drift -> investigate, not retrain
    if params["force_retrain"] or new_failures >= MIN_NEW_FAILURES:
        nxt.append("retrain_pump")
    return nxt or ["no_retrain"]


def investigate_drift(ti):
    levels = ti.xcom_pull(task_ids="drift_check") or {}
    for fam in [f for f, lvl in levels.items() if lvl == "act"]:
        print(f"TICKET for the data team: {fam} drifted. Check sensors / process changes / pipeline bugs before any retrain."
              f" Report: s3://pdm-lake-<account>/gold/drift_reports/")


def retrain_pump():
    sm = aws("sagemaker")
    arn = sm.start_pipeline_execution(PipelineName="pdm-pump-ae",
                                      PipelineExecutionDescription="started by Airflow pdm_nightly")["PipelineExecutionArn"]
    print("SageMaker Pipeline started:", arn)
    while True:
        st = sm.describe_pipeline_execution(PipelineExecutionArn=arn)["PipelineExecutionStatus"]
        if st in ("Succeeded", "Failed", "Stopped"):
            break
        time.sleep(30)
    for s in sm.list_pipeline_execution_steps(PipelineExecutionArn=arn)["PipelineExecutionSteps"]:
        print(f"  {s['StepName']:10s} {s['StepStatus']}")
    if st != "Succeeded":
        raise RuntimeError(f"pipeline {st}")
    print("New version registered as PendingManualApproval: a person reviews and approves it (never Airflow).")


# ---------------------------------------------------------------- the DAG
with DAG(
    dag_id="pdm_nightly",
    description="SAP export -> labels -> checks -> drift -> retrain decision (real AWS jobs)",
    start_date=datetime(2026, 11, 1),
    schedule=None,                                          # on demand here; "0 23 * * *" in production
    catchup=False,
    params={"force_retrain": Param(False, type="boolean", description="start the SageMaker Pipeline tonight")},
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2), "owner": "data-platform"},
    tags=["pdm", "aws", "nightly"],
) as dag:
    t_export = PythonOperator(task_id="sap_export", python_callable=sap_export,
                              inlets=[File(url="lambda://pdm-sap-mock/orders")], outlets=[lake("sap/exports")])
    t_labels = PythonOperator(task_id="build_labels", python_callable=build_labels,
                              inlets=[lake("sap/exports")],
                              outlets=[lake("bronze/sap_work_orders"), lake("silver/work_orders"),
                                       lake("gold/failures"), lake("gold/rul_labels")])
    t_checks = PythonOperator(task_id="label_checks", python_callable=label_checks,
                              inlets=[lake("silver/work_orders"), lake("gold/failures"), lake("gold/rul_labels")])
    t_drift = PythonOperator(task_id="drift_check", python_callable=drift_check,
                             inlets=[lake("gold/drift_current"), File(url="s3://pdm-artifacts-ACCOUNT/drift/reference")],
                             outlets=[lake("gold/drift_reports")])
    t_decide = BranchPythonOperator(task_id="decide", python_callable=decide)
    t_retrain = PythonOperator(task_id="retrain_pump", python_callable=retrain_pump, retries=0,
                               inlets=[File(url="s3://pdm-artifacts-ACCOUNT/sagemaker/datasets/pump")],
                               outlets=[File(url="sagemaker://model-registry/pdm-pump-ae")])
    t_invest = PythonOperator(task_id="investigate_drift", python_callable=investigate_drift)
    t_none = EmptyOperator(task_id="no_retrain")
    t_done = EmptyOperator(task_id="done", trigger_rule="none_failed_min_one_success")

    t_export >> t_labels >> t_checks >> t_drift >> t_decide >> [t_retrain, t_invest, t_none] >> t_done