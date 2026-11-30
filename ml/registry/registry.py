"""Lessons 10.2-10.4: the MODEL REGISTRY. One place that answers "which model is live for pumps, since when,
who approved it, and what was it before?" Serving (Module 11) loads whatever the registry says is champion,
never "the newest folder".

Life of a model version (one key per family + kind, e.g. "pump/autoencoder"):

  candidate --gates fail--> rejected            (kept as evidence, never deleted)
      |
   gates pass
      v
  challenger --> shadow --> canary --> champion --> archived
                  |           |                       ^
                  +-- fail ---+--> rejected           +-- rollback brings it back

  shadow   the challenger scores the same live data as the champion; its output is LOGGED, nobody acts on it
  canary   the challenger's alerts go to a small, fixed share of machines (e.g. 1 pump in 6); the rest stay on
           the champion; compare false alarms and detections on the canary machines
  champion promotion needs: gates passed + not worse than the champion by more than 5% on the primary metric
           (PR-AUC for anomaly, MAE<=48h for RUL) + late rate not worse + shadow and canary passed

Every change is an EVENT with time, user and reason (the audit trail an auditor or an interviewer asks for).
The registry is a JSON file here (models/registry.json); on AWS the same calls map to the SageMaker Model
Registry (model package groups, approval status) or the MLflow registry (versions, aliases "champion").

Run:  python -m ml.registry.registry list
      python -m ml.registry.registry register models/pump/ae/20261126T090653
      python -m ml.registry.registry stage pump autoencoder 20261126T090653 shadow "start shadow week"
      python -m ml.registry.registry promote pump autoencoder 20261126T090653 "canary 7 days clean"
      python -m ml.registry.registry rollback pump autoencoder "false alarms doubled on line 2"
"""
import getpass
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from ml.evaluation.gates import check

REGISTRY = Path(os.environ.get("PDM_REGISTRY", "models/registry.json"))
FLOW = {"challenger": {"shadow", "rejected"}, "shadow": {"canary", "rejected"}, "canary": {"champion", "rejected"},
        "champion": {"archived"}, "archived": {"champion"}, "rejected": set()}
NOT_WORSE = 0.05


def load():
    return json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {"models": {}, "events": []}


def save(reg):
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2, default=str))
    tmp.replace(REGISTRY)                        # atomic: a crash never leaves half a registry


def _event(reg, key, version, action, reason, **extra):
    reg["events"].append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by": getpass.getuser(),
                          "model": key, "version": version, "action": action, "reason": reason, **extra})


def key_of(family, kind):
    return f"{family}/{kind}"


def versions(reg, family, kind):
    return reg["models"].setdefault(key_of(family, kind), {})


def champion(reg, family, kind):
    v = [ver for ver, m in versions(reg, family, kind).items() if m["stage"] == "champion"]
    return v[0] if v else None


def champion_path(family, kind):
    reg = load()
    v = champion(reg, family, kind)
    return Path(reg["models"][key_of(family, kind)][v]["path"]) if v else None


def primary(ev):
    """(metric value, higher_is_better, late rate) used to compare two versions of the same family + kind."""
    if ev["kind"] == "autoencoder":
        return ev["rows"]["pr_auc"], True, None
    return ev["metrics"]["mae_le48"], False, ev["metrics"]["late_rate"]


def compare(champ_ev, chall_ev, not_worse=NOT_WORSE):
    """Champion / challenger rule. Returns (ok, reasons). Same test period for both (evaluate.py)."""
    c, higher, c_late = primary(champ_ev)
    n, _, n_late = primary(chall_ev)
    worse = (c - n) / c if higher else (n - c) / c          # > 0 means the challenger is worse
    reasons = [(f"primary {n:.3f} vs champion {c:.3f} ({-worse:+.1%})", worse <= not_worse)]
    if c_late is not None:
        reasons.append((f"late rate {n_late:.1%} vs {c_late:.1%}", n_late <= c_late + 0.02))
    return all(ok for _, ok in reasons), reasons


def register(path, reason="trained by pipeline"):
    """A new version enters as challenger only if its evaluation passes the gates; otherwise rejected."""
    from ml.registry.model_card import write_model_card
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    ev = json.loads((path / "evaluation.json").read_text())
    ok, res = check(ev)
    reg = load()
    vers = versions(reg, meta["family"], meta["kind"])
    champ = champion(reg, meta["family"], meta["kind"])
    cmp_ok, cmp_res = True, []
    if ok and champ and champ != meta["version"]:
        champ_ev = json.loads((Path(vers[champ]["path"]) / "evaluation.json").read_text())
        cmp_ok, cmp_res = compare(champ_ev, ev)
    stage = "challenger" if ok and cmp_ok else "rejected"
    vers[meta["version"]] = {"path": str(path).replace("\\", "/"), "stage": stage, "created_at": meta["created_at"],
                             "contract": meta["contract_version"], "order_hash": meta["order_hash"],
                             "gates": {n: bool(p) for n, p in res}, "vs_champion": {n: bool(p) for n, p in cmp_res}}
    _event(reg, key_of(meta["family"], meta["kind"]), meta["version"], f"register -> {stage}", reason)
    save(reg)
    write_model_card(path, stage=stage, gate_results=res, compare_results=cmp_res, champion=champ)
    return stage, res + cmp_res


def set_stage(family, kind, version, stage, reason):
    reg = load()
    vers = versions(reg, family, kind)
    cur = vers[version]["stage"]
    if stage not in FLOW[cur]:
        raise ValueError(f"{key_of(family, kind)} {version}: {cur} -> {stage} is not allowed (allowed: {sorted(FLOW[cur])})")
    if stage == "champion":
        old = champion(reg, family, kind)
        if old:
            vers[old]["stage"] = "archived"
            _event(reg, key_of(family, kind), old, "champion -> archived", f"replaced by {version}")
    vers[version]["stage"] = stage
    _event(reg, key_of(family, kind), version, f"{cur} -> {stage}", reason)
    save(reg)


def promote(family, kind, version, reason):
    """canary -> champion. The very first model of a family has nothing to compare with: 'bootstrap' lets a
    challenger that passed the gates become champion directly (logged as such)."""
    reg = load()
    m = versions(reg, family, kind)[version]
    if m["stage"] == "challenger" and champion(reg, family, kind) is None:
        m["stage"] = "canary"
        _event(reg, key_of(family, kind), version, "challenger -> canary", "bootstrap: no champion yet")
        save(reg)
    set_stage(family, kind, version, "champion", reason)


def rollback(family, kind, reason):
    """Put the most recent archived champion back; the current one is archived. Takes seconds, no retraining:
    that is why old versions are never deleted."""
    reg = load()
    vers = versions(reg, family, kind)
    cur = champion(reg, family, kind)
    prev = [e["version"] for e in reg["events"] if e["model"] == key_of(family, kind) and e["action"] == "champion -> archived"]
    if not cur or not prev:
        raise ValueError("nothing to roll back to")
    prev = [v for v in prev if v != cur]
    if not prev:
        raise ValueError("nothing to roll back to")
    back = prev[-1]
    vers[cur]["stage"], vers[back]["stage"] = "archived", "champion"
    _event(reg, key_of(family, kind), cur, "rollback: champion -> archived", reason)
    _event(reg, key_of(family, kind), back, "rollback: archived -> champion", reason)
    save(reg)
    return back


def show():
    reg = load()
    for key, vers in sorted(reg["models"].items()):
        for v, m in sorted(vers.items()):
            print(f"  {key:32s} {v}  {m['stage']:10s} {m['contract']}")
    print(f"  ({len(reg['events'])} events in the audit trail)")


if __name__ == "__main__":
    cmd, *a = sys.argv[1:] or ["list"]
    if cmd == "list":
        show()
    elif cmd == "register":
        stage, res = register(a[0])
        print(f"{a[0]} -> {stage}")
        for n, p in res:
            print(f"   {'ok ' if p else 'FAIL'} {n}")
        sys.exit(0 if stage == "challenger" else 1)
    elif cmd == "stage":
        set_stage(a[0], a[1], a[2], a[3], a[4] if len(a) > 4 else "")
    elif cmd == "promote":
        promote(a[0], a[1], a[2], a[3] if len(a) > 3 else "")
    elif cmd == "rollback":
        print("champion is now", rollback(a[0], a[1], a[2] if len(a) > 2 else ""))
    else:
        sys.exit(__doc__)
