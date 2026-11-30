"""Experiment X26: which Kafka KEY? (pure Python, no Kafka needed yet)

Kafka rule: every message goes to ONE partition.
  - with a key:    partition = hash(key) % partitions   -> same key, same partition, always
  - without a key: spread over partitions (we simulate random)
Inside one partition order is guaranteed. ACROSS partitions there is no order.
Consumers read partitions in parallel, so we simulate that by interleaving partitions randomly.
"""
import random
import zlib
from collections import Counter, defaultdict

from edge.greengrass.collector import make_envelope
from edge.simulator.machines import build_fleet

PARTITIONS = 48
SECONDS = 600                                   # 10 minutes of the fleet = 21,600 envelopes


def partition_for(key, rng):
    if key is None:
        return rng.randrange(PARTITIONS)        # no key: any partition
    return zlib.crc32(key.encode()) % PARTITIONS   # Kafka uses murmur2; the idea is identical


def run(key_name):
    rng = random.Random(0)
    fleet = build_fleet()
    seq = defaultdict(int)
    parts = defaultdict(list)                   # partition -> list of envelopes, in arrival order
    for _ in range(SECONDS):
        for m in fleet:
            env = make_envelope(m, m.step(dt=1.0), seq=seq[m.equipment_id])
            seq[m.equipment_id] += 1
            key = {"random": None, "plant_id": env["plant_id"],
                   "equipment_id": env["equipment_id"]}[key_name]
            parts[partition_for(key, rng)].append(env)

    # consumers read all partitions in parallel -> interleave them randomly
    cursors = {p: 0 for p in parts}
    last, out_of_order = {}, 0
    while cursors:
        p = rng.choice(list(cursors))
        env = parts[p][cursors[p]]
        cursors[p] += 1
        if cursors[p] == len(parts[p]):
            del cursors[p]
        if env["seq"] < last.get(env["equipment_id"], -1):
            out_of_order += 1
        last[env["equipment_id"]] = max(env["seq"], last.get(env["equipment_id"], -1))

    sizes = Counter({p: len(v) for p, v in parts.items()})
    machines_per_part = Counter()
    for p, v in parts.items():
        machines_per_part[p] = len({e["equipment_id"] for e in v})
    biggest = max(sizes.values())
    avg = sum(sizes.values()) / PARTITIONS
    print(f"{key_name:12s} | partitions used {len(parts):2d}/{PARTITIONS} | out of order {out_of_order:6d}"
          f" | biggest partition {biggest:5d} msgs = {biggest / avg:4.1f}x average"
          f" | most machines in 1 partition {max(machines_per_part.values())}")


if __name__ == "__main__":
    for k in ("random", "plant_id", "equipment_id"):
        run(k)
