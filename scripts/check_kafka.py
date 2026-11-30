"""Lesson 2.5 check: read the WHOLE topic from the beginning (replay!) and verify:
  1. every machine lives in exactly ONE partition   (key = equipment_id works)
  2. inside its partition, each machine's seq only goes up   (order kept)
  3. gaps / duplicates per machine   (same idea as check_landing.py)
"""
import json
from collections import defaultdict

from kafka import KafkaConsumer

consumer = KafkaConsumer(
    "pdm.raw.v1",
    bootstrap_servers="localhost:9092",
    auto_offset_reset="earliest",              # start from the oldest stored message = replay
    enable_auto_commit=False,
    consumer_timeout_ms=5000,                  # stop after 5 s with no new messages
    value_deserializer=lambda v: json.loads(v),
)

parts_of = defaultdict(set)                    # machine -> partitions it was found in
seqs = defaultdict(list)
per_partition = defaultdict(int)
for msg in consumer:
    e = msg.value
    parts_of[e["equipment_id"]].add(msg.partition)
    seqs[e["equipment_id"]].append(e["seq"])
    per_partition[msg.partition] += 1

split = sum(1 for p in parts_of.values() if len(p) > 1)
backwards = sum(1 for s in seqs.values() for a, b in zip(s, s[1:]) if b < a)
gaps = dups = 0
for s in seqs.values():
    u = sorted(set(s))
    dups += len(s) - len(u)
    gaps += (u[-1] - u[0] + 1) - len(u)
print(f"messages {sum(per_partition.values())} | machines {len(seqs)} | partitions with data {len(per_partition)}/48")
print(f"machines split over >1 partition: {split} | seq going backwards: {backwards} | gaps {gaps} | duplicates {dups}")
