"""Lesson 11.4: what runs ON the gateway. Loads a bundle, checks it, scores one minute at a time.

Safety checks at load (refuse to start rather than score wrongly):
  - every file's sha256 matches manifest.json (no half-copied or tampered file)
  - contract order_hash in the bundle == the manifest's (the feature order the model was trained on)
Scoring: features dict -> contract order (missing -> neutral default, counted) -> scaler -> TFLite -> score.
Alert locally when the score stays above 1 for 3 minutes in a row (same rule as the cloud, 9.1).
On the gateway the import is `tflite_runtime.interpreter` (a 5 MB package); on a laptop TensorFlow's own.

Run (laptop):  python -m edge.tflite.edge_scorer data/edge_bundle/pump
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

try:
    from tflite_runtime.interpreter import Interpreter          # on the gateway
except ImportError:
    import tensorflow as tf                                       # on a laptop
    Interpreter = tf.lite.Interpreter


class EdgeScorer:
    def __init__(self, bundle):
        b = Path(bundle)
        self.manifest = json.loads((b / "manifest.json").read_text())
        for name, digest in self.manifest["files"].items():
            if hashlib.sha256((b / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError(f"{name}: sha256 mismatch -> bundle refused")
        self.contract = json.loads((b / "contract.json").read_text())
        if self.contract["order_hash"] != self.manifest["order_hash"]:
            raise RuntimeError("contract order_hash mismatch -> bundle refused")
        sc = json.loads((b / "scaler.json").read_text())
        self.center, self.scale = np.array(sc["center"], "float32"), np.array(sc["scale"], "float32")
        self.it = Interpreter(model_path=str(b / "model.tflite"))
        self.it.allocate_tensors()
        self.i, self.o = self.it.get_input_details()[0]["index"], self.it.get_output_details()[0]["index"]
        self.threshold, self.persist, self.streak = self.manifest["threshold"], self.manifest["persist_rows"], {}

    def score(self, equipment_id, features):
        vec, missing = [], 0
        for name in self.contract["feature_order"]:
            v = features.get(name)
            if v is None or v != v:
                v, missing = self.contract["neutral_defaults"][name], missing + 1
            vec.append(v)
        x = ((np.array(vec, "float32") - self.center) / self.scale)[None, :].astype("float32")
        self.it.set_tensor(self.i, x)
        self.it.invoke()
        s = float(np.mean((self.it.get_tensor(self.o) - x) ** 2) / self.threshold)
        self.streak[equipment_id] = self.streak.get(equipment_id, 0) + 1 if s > 1 else 0
        return {"score": round(s, 4), "local_alert": self.streak[equipment_id] == self.persist,
                "imputed": missing, "model": self.manifest["model_version"]}


if __name__ == "__main__":
    from ml.data.datasets import family_dataset
    scorer = EdgeScorer(sys.argv[1] if len(sys.argv) > 1 else "data/edge_bundle/pump")
    fam = scorer.manifest["family"]
    rows, _, feats = family_dataset(fam)
    test = rows[rows.split == "test"].sort_values("window_start")
    alerts = 0
    for r in test.to_dict("records"):
        alerts += scorer.score(r["equipment_id"], r)["local_alert"]
    print(f"edge replay {fam}: {len(test):,} minutes scored on the 'gateway', {alerts} local alerts "
          f"(model {scorer.manifest['model_version']}, {scorer.manifest['variant']})")
