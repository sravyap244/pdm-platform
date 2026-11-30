"""Lesson 10.6: the RETRAIN DAG (Airflow). Triggered by the daily labels DAG on Sundays (scheduled safety net)
and runnable by hand after a drift investigation decided "the world changed -> retrain" (X44).

  drift_check (report only, never blocks) -> label gate passed (upstream) ->
  for each family: train_pipeline ae / lstm   (train -> evaluate -> gates -> model card -> register)
  -> registry_report

What this DAG does NOT do: promote. A registered challenger goes to shadow and canary (days of live data),
then a person approves the champion change (ml.registry.registry promote ...). Automatic promotion of a model
that decides maintenance work is a risk no plant manager signs off.

Design: max_active_runs=1 (two retrains never race to register), retries=1 (training failures are rarely
transient), pool "training" with 2 slots (the laptop / the training budget), each family is its own task so
one failing family does not block the others (trigger_rule all_done on the report).
On AWS: this DAG starts a SageMaker Pipeline per family instead of running python locally (same steps).
"""
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator

PROJECT = "{{ var.value.get('pdm_project_dir', '/mnt/c/Users/DELL/Documents/projects/pdm-platform') }}"
FAMILIES = ["pump", "conveyor", "robotic_welding_arm", "cnc_machine", "press_machine", "motor"]


def sh(task_id, cmd, **kw):
    return BashOperator(task_id=task_id, bash_command=f"cd {PROJECT} && source .venv/bin/activate && {cmd}", **kw)


with DAG("retrain", schedule=None, start_date=datetime(2026, 1, 1), catchup=False, max_active_runs=1,
         tags=["mlops", "pdm"],
         default_args={"owner": "ml-platform", "retries": 1, "retry_delay": timedelta(minutes=10),
                       "email_on_failure": True}) as dag:
    drift = sh("drift_check", "python -m ml.monitoring.drift all || true")      # report, not a blocker
    report = sh("registry_report", "python -m ml.registry.registry list", trigger_rule="all_done")
    for fam in FAMILIES:
        ae = sh(f"{fam}_ae", f"python -m ml.pipelines.train_pipeline --family {fam} --kind ae", pool="training")
        lstm = sh(f"{fam}_lstm", f"python -m ml.pipelines.train_pipeline --family {fam} --kind lstm --objective quantile",
                  pool="training")
        drift >> [ae, lstm] >> report
