"""Lesson 5.6: run the daily label jobs in DAG order WITHOUT Airflow (same modules, same order).
Stops at the first failing step, like Airflow would.   Run:  python -m scripts.run_daily_labels"""
import subprocess
import sys

STEPS = ["batch.labels.sap_ingest", "batch.labels.build_failure_timeline", "batch.labels.build_rul_labels",
         "batch.labels.build_lstm_sequences", "batch.labels.build_prediction_outcomes",
         "batch.quality.label_checks"]

for module in STEPS:
    print(f"\n=== {module}")
    if subprocess.run([sys.executable, "-m", module]).returncode != 0:
        sys.exit(f"STOPPED: {module} failed")
print("\nall label jobs done")
