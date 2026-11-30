"""Lesson 5.6: the daily labels DAG (Airflow). Every night at 23:00 UTC, after the SAP extract:

  sap_ingest -> failure_timeline -> rul_labels -> lstm_sequences --\
                               \-> prediction_outcomes ------------+-> label_checks -> (Sunday?) -> retrain

Design choices (the same as the PDF's DAG, adapted to run locally):
  - max_active_runs=1   two runs never write the same label tables at the same time
  - catchup=False       deploying the DAG does not trigger hundreds of runs for past days
  - retries=2, 15 min   SAP extracts and S3 hiccups are usually temporary
  - sla=3 h             labels must be ready before the morning planner meeting; a late run alerts
  - label_checks gates the retrain: a failed check (exit code 1) stops the DAG, no training on bad labels
  - the weekly retrain (Sunday) triggers the retrain DAG (Module 10, dag_retrain.py)
Locally each task is `python -m ...` in the project folder (BashOperator). On AWS each task becomes an
EMR step / ECS task running the same module, so the code is identical.

Use: copy this file into your Airflow dags/ folder (or point AIRFLOW__CORE__DAGS_FOLDER here) and set the
Airflow Variable pdm_project_dir = /mnt/c/Users/DELL/Documents/projects/pdm-platform
"""
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.operators.python import ShortCircuitOperator
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

PROJECT = "{{ var.value.get('pdm_project_dir', '/mnt/c/Users/DELL/Documents/projects/pdm-platform') }}"


def task(task_id, module):
    return BashOperator(task_id=task_id,
                        bash_command=f"cd {PROJECT} && source .venv/bin/activate && python -m {module}")


with DAG("daily_labels", schedule="0 23 * * *", start_date=datetime(2026, 1, 1), catchup=False,
         max_active_runs=1, tags=["labels", "pdm"],
         default_args={"owner": "data-eng", "retries": 2, "retry_delay": timedelta(minutes=15),
                       "sla": timedelta(hours=3), "email_on_failure": True}) as dag:
    sap = task("sap_ingest", "batch.labels.sap_ingest")
    timeline = task("failure_timeline", "batch.labels.build_failure_timeline")
    rul = task("rul_labels", "batch.labels.build_rul_labels")
    seqs = task("lstm_sequences", "batch.labels.build_lstm_sequences")
    outcomes = task("prediction_outcomes", "batch.labels.build_prediction_outcomes")
    checks = task("label_checks", "batch.quality.label_checks")
    is_sunday = ShortCircuitOperator(task_id="is_weekly_retrain_day",
                                     python_callable=lambda ds, **_: datetime.fromisoformat(ds).weekday() == 6)
    retrain = TriggerDagRunOperator(task_id="start_retrain", trigger_dag_id="retrain")

    sap >> timeline >> rul >> seqs
    timeline >> outcomes
    [seqs, outcomes] >> checks >> is_sunday >> retrain
