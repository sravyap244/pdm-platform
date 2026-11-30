"""Lesson 7.10: the FEATURE CONTRACT per family: which features a model receives, in which ORDER, and what
to use when one is missing.

Why the order matters: a neural network reads a vector by POSITION, not by name. If someone swaps two
features, the model silently reads vibration as temperature. So each contract has an order_hash
(sha256 of the ordered names + version), saved with every model; training, serving and the edge refuse
to run if the hashes differ.
Rules:
  - any change to the list or its order = a NEW version (pump.feature.v2 -> v3) -> retrain
  - every feature needs a neutral default (used when missing, with the imputed flag, 4.2)
The contracts are written by selection (ml/features/selection.py) into contracts.lock.json, reviewed in a
pull request, and checked in CI by scripts/check_contract_hash.py.
"""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

LOCK = Path(__file__).with_name("contracts.lock.json")


@dataclass(frozen=True)
class FeatureContract:
    family: str
    version: str
    feature_order: tuple
    neutral_defaults: dict = field(default_factory=dict)

    def __post_init__(self):
        missing = set(self.feature_order) - set(self.neutral_defaults)
        if missing:
            raise ValueError(f"{self.family}: no neutral default for {sorted(missing)}")
        if len(set(self.feature_order)) != len(self.feature_order):
            raise ValueError(f"{self.family}: duplicate feature names")

    @property
    def order_hash(self):
        return hashlib.sha256(("|".join(self.feature_order) + "|" + self.version).encode()).hexdigest()[:16]

    def vectorize(self, features):
        """dict -> ordered list. Missing / None / NaN -> neutral default + name in imputed."""
        vec, imputed = [], []
        for name in self.feature_order:
            v = features.get(name)
            if v is None or v != v:
                v = self.neutral_defaults[name]
                imputed.append(name)
            vec.append(float(v))
        return vec, imputed


def load_contract(family):
    c = json.loads(LOCK.read_text())[family]
    contract = FeatureContract(family, c["version"], tuple(c["feature_order"]), c["neutral_defaults"])
    if contract.order_hash != c["order_hash"]:
        raise ValueError(f"{family}: lock file order_hash does not match its feature list")
    return contract


def write_contract(family, features, neutral_defaults):
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    old = lock.get(family)
    n = int(old["version"].rsplit("v", 1)[1]) if old else 0
    if old and old["feature_order"] == list(features):
        return FeatureContract(family, old["version"], tuple(features), old["neutral_defaults"])
    c = FeatureContract(family, f"{family}.feature.v{n + 1}", tuple(features),
                        {f: float(neutral_defaults[f]) for f in features})
    lock[family] = {"version": c.version, "feature_order": list(c.feature_order),
                    "neutral_defaults": c.neutral_defaults, "order_hash": c.order_hash}
    LOCK.write_text(json.dumps(lock, indent=2))
    return c
