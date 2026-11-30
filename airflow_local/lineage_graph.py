"""Phase 6b: draw the LINEAGE graph from the OpenLineage events Airflow wrote (airflow_local/lineage/events.jsonl).
Each COMPLETE event says: job X read datasets A, B and wrote datasets C, D. Joined together that is the graph
"where does this table come from / what breaks if it is wrong". In a company the same events go to Marquez or
Amazon DataZone, which draw this graph for you.
Run (laptop, project folder):  python airflow_local/lineage_graph.py   -> opens airflow_local/lineage/lineage.html
"""
import json
import webbrowser
from pathlib import Path

HERE = Path(__file__).parent / "lineage"


def short(ds):
    ns = ds["namespace"].replace("s3://", "").replace("-ACCOUNT", "")
    return f"{ns}/{ds['name']}"


def main():
    jobs = {}
    for line in (HERE / "events.jsonl").read_text().splitlines():
        e = json.loads(line)
        if e.get("eventType") != "COMPLETE" or "." not in e["job"]["name"]:
            continue
        task = e["job"]["name"].split(".", 1)[1]
        jobs[task] = ([short(d) for d in e.get("inputs", [])], [short(d) for d in e.get("outputs", [])], e["eventTime"])
    ids, lines = {}, ["flowchart LR"]

    def node(name, kind):
        if name not in ids:
            ids[name] = f"n{len(ids)}"
            lines.append(f'  {ids[name]}{"[(" if kind == "data" else "[["}"{name}"{")]" if kind == "data" else "]]"}')
            lines.append(f"  class {ids[name]} {kind}")
        return ids[name]

    for task, (ins, outs, _) in jobs.items():
        if not ins and not outs:
            continue
        j = node(task, "job")
        for d in ins:
            lines.append(f"  {node(d, 'data')} --> {j}")
        for d in outs:
            lines.append(f"  {j} --> {node(d, 'data')}")
    lines += ["  classDef job fill:#1d4e89,color:#fff,stroke:#1d4e89", "  classDef data fill:#eef3f9,stroke:#6b7785"]
    last = max((t for _, _, t in jobs.values()), default="")
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>PdM lineage</title>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script></head>
<body style="font-family:Segoe UI,Arial;margin:24px"><h2>PdM nightly lineage (OpenLineage events from Airflow)</h2>
<p>Dark boxes = Airflow tasks, light cylinders = datasets. {len(jobs)} tasks, last event {last}.</p>
<pre class="mermaid">{chr(10).join(lines)}</pre><script>mermaid.initialize({{startOnLoad:true}});</script></body></html>"""
    out = HERE / "lineage.html"
    out.write_text(html, encoding="utf-8")
    print(f"{len(jobs)} tasks, {len(ids)} nodes -> {out}")
    webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()