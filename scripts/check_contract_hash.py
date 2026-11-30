"""Lesson 7.10: CI check. Every family's contract in the lock file must be self-consistent (order_hash
matches its list) and every model saved in models/ must carry the hash of the contract it was trained
with. Exit code 1 = block the merge.   Run:  python -m scripts.check_contract_hash"""
import json
import sys
from pathlib import Path

from schemas.features.contract import LOCK, load_contract

ok = True
for family in json.loads(LOCK.read_text()):
    try:
        c = load_contract(family)
        print(f"  OK   {family:20s} {c.version:28s} {len(c.feature_order):2d} features  hash {c.order_hash}")
    except ValueError as e:
        ok = False
        print(f"  FAIL {e}")
for meta in Path("models").glob("*/*/meta.json") if Path("models").exists() else []:
    m = json.loads(meta.read_text())
    expected = load_contract(m["family"]).order_hash
    if m.get("order_hash") != expected:
        ok = False
        print(f"  FAIL {meta}: model trained with {m.get('order_hash')}, contract is {expected} -> retrain")
sys.exit(0 if ok else 1)
