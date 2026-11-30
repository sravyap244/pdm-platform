"""Lesson 13.5: build docs/interview_cheatsheet.md from the decision log, so every number you quote in an
interview is one you measured (and you can say which script measured it). Re-run after any experiment.

For each decision: the question, what was tried (with numbers), the choice, the reason, the script.
Grouped by the part of the platform an interviewer will ask about.
Run:  python -m scripts.interview_cheatsheet
"""
import json
from pathlib import Path

LOG = Path("docs/decisions/decisions.jsonl")
OUT = Path("docs/interview_cheatsheet.md")
GROUPS = [
    ("Edge and ingestion", ["X25", "X26", "X3"]),
    ("Gold, data quality", ["X1", "X2", "X4", "X5", "X6", "X7"]),
    ("Labels and splits", ["X31", "X30", "X14", "X32"]),
    ("Features", ["X8", "X9", "X10", "X11", "X12", "X13", "X27", "X28", "X29"]),
    ("Models and evaluation", ["X15", "X16", "X17", "X18", "X19", "X20", "X21", "X22/X40", "X33", "X34", "X35", "X36",
                               "X37", "X38", "X39"]),
    ("MLOps", ["X43", "X44", "X45"]),
    ("Serving", ["X41", "X42"]),
]


def main():
    entries = {e["id"]: e for e in map(json.loads, LOG.read_text().splitlines())}
    lines = ["# Interview cheat sheet (generated from docs/decisions/decisions.jsonl)", "",
             "Every line: what I tested -> what I chose -> why. Numbers are from the scripts named, on the simulated",
             "fleet (36 machines, 60 days). Say \"in my simulation\" when you quote them.", ""]
    used = set()
    for title, ids in GROUPS:
        rows = [entries[i] for i in ids if i in entries]
        if not rows:
            continue
        lines += [f"## {title}", ""]
        for e in rows:
            used.add(e["id"])
            res = "; ".join(f"{k}: {v}" for k, v in e["results"].items())
            lines += [f"**{e['id']} {e['question']}** -> {e['choice']}",
                      f"- tried: {res}", f"- why: {e['reason']} ({e['data']})", ""]
    rest = [e for i, e in entries.items() if i not in used]
    if rest:
        lines += ["## Other", ""]
        for e in rest:
            lines += [f"**{e['id']} {e['question']}** -> {e['choice']} ({e['reason']})", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"{OUT}: {len(entries)} decisions")


if __name__ == "__main__":
    main()
