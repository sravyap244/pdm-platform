"""Lessons 10.2-10.4 end to end, on the pump AutoEncoder (~3-5 minutes):

  1  bootstrap   the current pump AE becomes the first champion (gates passed, nothing to compare with)
  2  challenger  the training pipeline trains a new version (different seeds, wider network) -> evaluate ->
                 gates -> champion/challenger rule -> registered as challenger (or rejected)
  3  shadow      both score the same live rows; only the champion's alerts are used
  4  canary      the challenger's alerts go to ~20% of pumps; compare on those pumps only
  5  decision    promote (old champion archived) or reject
  6  rollback    an incident is reported -> the previous champion is back in seconds
Every step is an event in models/registry.json (who, when, why). Model cards: MODEL_CARD.md in each folder.
Run:  python -m scripts.release_demo
"""
import json
from pathlib import Path

from ml.evaluation.evaluate import evaluate, latest
from ml.pipelines.train_pipeline import run
from ml.registry import registry as R
from ml.registry.rollout import canary_ae, shadow_ae

FAM, KIND = "pump", "autoencoder"


def say(title):
    print(f"\n=== {title}")


say("1 bootstrap: the current pump AE becomes champion")
reg = R.load()
champ = R.champion(reg, FAM, KIND)
if champ is None:
    first = latest(FAM, "ae")
    if not (first / "evaluation.json").exists():
        evaluate(first)
    stage, _ = R.register(first, reason="first model of the family")
    print(f"  {first.name} registered -> {stage}")
    if stage != "challenger":
        raise SystemExit("the current pump AE fails the gates; fix that first (Module 9)")
    R.promote(FAM, KIND, first.name, "bootstrap: first champion, gates passed")
    champ = first.name
champ_path = Path(R.load()["models"][R.key_of(FAM, KIND)][champ]["path"])
print(f"  champion: {champ}")

say("2 challenger: train -> evaluate -> gates -> register")
stage, chall_path = run(FAM, "ae", seeds=(3, 4), hidden=48)
if stage != "challenger":
    print("  rejected at registration (gates or worse than champion): the release stops here, champion unchanged.")
    R.show()
    raise SystemExit(0)

say("3 shadow: same rows, only the champion acts")
sh = shadow_ae(champ_path, chall_path, FAM)
print("  " + json.dumps(sh))
R.set_stage(FAM, KIND, chall_path.name, "shadow", "start shadow")

say("4 canary: challenger alerts on a fixed ~20% of pumps")
if not sh["ok"]:
    R.set_stage(FAM, KIND, chall_path.name, "rejected", f"shadow: {sh}")
    print("  shadow failed -> rejected")
else:
    R.set_stage(FAM, KIND, chall_path.name, "canary", f"shadow ok: agreement {sh['agreement']}")
    ca = canary_ae(champ_path, chall_path, FAM)
    print(f"  canary machines {ca['machines']}")
    for who in ("champion", "challenger"):
        e = ca[who]
        print(f"  {who:10s} detected {e['detected']}/{e['failures']} | false alarms/machine-week "
              f"{e['false_alarms_per_machine_week']} | median lead {e['median_lead_h']} h")

    say("5 decision")
    if ca["ok"]:
        R.promote(FAM, KIND, chall_path.name, "canary passed: no more false alarms, no fewer detections")
        print(f"  PROMOTED {chall_path.name}; {champ} archived")

        say("6 rollback drill: 'false alarms doubled on line 2' reported by the maintenance lead")
        back = R.rollback(FAM, KIND, "drill: false alarms reported on line 2")
        print(f"  champion is {back} again, in seconds, no retraining. Investigate, then re-release.")
    else:
        R.set_stage(FAM, KIND, chall_path.name, "rejected", f"canary worse: {ca}")
        print("  canary worse than champion -> rejected; champion unchanged")

say("registry now")
R.show()
reg = R.load()
for e in reg["events"][-6:]:
    print(f"  {e['at']} {e['by']:8s} {e['model']} {e['version']} {e['action']} | {e['reason'][:60]}")
