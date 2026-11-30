"""Experiment X25: a 10-minute internet outage, with an edge reboot in the middle of it.

Timeline (simulated seconds, no real waiting):
  0 ......... 300   link up
  300 ....... 900   link DOWN (10 minutes)
  600               the edge box reboots (power blip) -> RAM is wiped
  900 ...... 1800   link up again
"""
import os
import shutil

from edge.greengrass.buffer import DiskBuffer, MemoryBuffer, NoBuffer, SeqCounter, Uplink
from edge.greengrass.collector import make_envelope
from edge.simulator.machines import build_fleet

TICKS, OUT_START, OUT_END, REBOOT = 1800, 300, 900, 600
WORK = "data/edge_experiment"


def make_strategy(name, uplink):
    if name == "none":
        return NoBuffer(uplink), SeqCounter()
    if name == "memory":
        return MemoryBuffer(uplink), SeqCounter()
    return (DiskBuffer(uplink, f"{WORK}/buffer.jsonl"),
            SeqCounter(f"{WORK}/seq.json"))


def run(name):
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    fleet = build_fleet()
    uplink = Uplink()
    buf, seq = make_strategy(name, uplink)
    generated, max_backlog = 0, 0
    for t in range(TICKS):
        uplink.is_up = not (OUT_START <= t < OUT_END)
        if t == REBOOT:                           # reboot: build everything again from scratch
            buf, seq = make_strategy(name, uplink)
        batch = [make_envelope(m, m.step(dt=1.0), seq=seq.take(m.equipment_id)) for m in fleet]
        seq.save()
        generated += len(batch)
        buf.publish(batch)
        max_backlog = max(max_backlog, buf.backlog())

    got = uplink.received
    keys = [(e["equipment_id"], e["seq"]) for e in got]
    clash = len(keys) - len(set(keys))             # same (machine, seq) used twice = seq reset
    last, out_of_order = {}, 0
    for e in got:
        if e["seq"] <= last.get(e["equipment_id"], -1):
            out_of_order += 1
        last[e["equipment_id"]] = e["seq"]
    print(f"{name:7s} | generated {generated} | delivered {len(got)} | lost {generated - len(got):6d}"
          f" | seq clashes {clash:5d} | out of order {out_of_order:5d} | max backlog {max_backlog}")


if __name__ == "__main__":
    for name in ("none", "memory", "disk"):
        run(name)
    shutil.rmtree(WORK, ignore_errors=True)
