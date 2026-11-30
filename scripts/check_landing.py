"""Lesson 2.4 check: did every envelope arrive? Uses seq to find gaps and duplicates per machine."""
import json
from collections import defaultdict

seqs = defaultdict(list)
with open("data/landing/raw.jsonl") as f:
    for line in f:
        e = json.loads(line)
        seqs[e["equipment_id"]].append(e["seq"])

gaps = dups = 0
for eq, s in seqs.items():
    unique = sorted(set(s))
    dups += len(s) - len(unique)
    gaps += (unique[-1] - unique[0] + 1) - len(unique)            # numbers missing in the middle
print(f"machines {len(seqs)} | messages {sum(map(len, seqs.values()))} | gaps {gaps} | duplicates {dups}")
