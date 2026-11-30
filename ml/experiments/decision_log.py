"""Lesson 8.1: the DECISION LOG. Every modelling choice is an experiment with a written result:
question, options tried, numbers, choice, reason, and which data it ran on. When an interviewer (or an
auditor, or you in 6 months) asks "why 8 units in the bottleneck?", the answer is a link, not a memory.

  docs/decisions/decisions.jsonl   one JSON per decision (machine-readable)
  docs/decisions/decision_log.md   the same as a readable table (regenerated)
Runs (parameters, metrics, files) are also tracked with MLflow in mlruns/ (see ml/training/*.py).
"""
import json
from datetime import datetime, timezone
from pathlib import Path

LOG = Path("docs/decisions/decisions.jsonl")
MD = Path("docs/decisions/decision_log.md")


def log_decision(exp_id, question, results, choice, reason, data=""):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    entries = [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []
    entries = [e for e in entries if e["id"] != exp_id]          # re-running an experiment replaces it
    entries.append({"id": exp_id, "question": question, "results": results, "choice": choice, "reason": reason,
                    "data": data, "date": datetime.now(timezone.utc).date().isoformat()})
    LOG.write_text("".join(json.dumps(e) + "\n" for e in entries))
    rows = ["| ID | Question | Results | Choice | Reason | Data | Date |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for e in sorted(entries, key=lambda e: e["id"]):
        res = "; ".join(f"{k}: {v}" for k, v in e["results"].items())
        rows.append(f"| {e['id']} | {e['question']} | {res} | {e['choice']} | {e['reason']} | {e['data']} | {e['date']} |")
    MD.write_text("# Decision log\n\n" + "\n".join(rows) + "\n")
