"""Lesson 11.4: the EDGE model. Convert the family's anomaly champion to TensorFlow Lite and package it for the
gateway (AWS IoT Greengrass component), so a machine is still watched when the plant's internet is down
(the edge buffer of Module 2 keeps the data; this keeps the ALERTS).

Why only the AutoEncoder goes to the edge: it needs one minute of features, is tiny, and its alert is useful
locally (a light on the panel, a message to the line supervisor). The RUL model needs 60 minutes of
history and feeds planning, which happens in SAP anyway, so it stays in the cloud.

Two variants are built and compared against the Keras model on the test period:
  float32      exact conversion
  dynamic int8 weights stored as 8-bit integers (~4x smaller), maths in float: tiny accuracy cost
The bundle = model.tflite + scaler.json + contract (feature order + neutral defaults) + manifest.json with
the sha256 of every file, model version, threshold and order_hash. The gateway refuses a bundle whose hashes
or contract do not match (a half-copied file must never score).

Run:  python -m edge.tflite.build_tflite pump        -> data/edge_bundle/pump/ + edge/tflite/recipe.yaml
"""
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import tensorflow as tf

from ml.data.datasets import family_dataset
from ml.evaluation.events import alert_episodes
from schemas.features.contract import load_contract

OUT = Path("data/edge_bundle")


def ae_path(family):
    from ml.evaluation.evaluate import latest
    from ml.registry.registry import champion_path
    return champion_path(family, "autoencoder") or latest(family, "ae")


def convert(model, quantize):
    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    if quantize:
        conv.optimizations = [tf.lite.Optimize.DEFAULT]           # dynamic-range: int8 weights
    return conv.convert()


def tflite_errors(blob, X):
    it = tf.lite.Interpreter(model_content=blob)
    inp, out = it.get_input_details()[0], it.get_output_details()[0]
    it.resize_tensor_input(inp["index"], [len(X), X.shape[1]])
    it.allocate_tensors()
    it.set_tensor(inp["index"], X)
    it.invoke()
    rec = it.get_tensor(out["index"])
    # latency for ONE row, as the gateway scores one minute at a time
    one = tf.lite.Interpreter(model_content=blob)
    one.allocate_tensors()
    i1, o1 = one.get_input_details()[0]["index"], one.get_output_details()[0]["index"]
    t = time.perf_counter()
    for row in X[:500]:
        one.set_tensor(i1, row[None, :])
        one.invoke()
        one.get_tensor(o1)
    return np.mean((rec - X) ** 2, axis=1), (time.perf_counter() - t) / min(len(X), 500) * 1000


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(family):
    path = ae_path(family)
    meta = json.loads((path / "meta.json").read_text())
    sc = json.loads((path / "scaler.json").read_text())
    model = tf.keras.models.load_model(path / "model.keras", compile=False)
    rows, _, feats = family_dataset(family)
    test = rows[rows.split == "test"]
    X = ((test[feats].to_numpy("float32") - np.array(sc["center"], "float32")) / np.array(sc["scale"], "float32")).astype("float32")
    t = time.perf_counter()
    keras_err = np.mean((model.predict(X, verbose=0, batch_size=2048) - X) ** 2, axis=1)
    keras_ms = (time.perf_counter() - t) / len(X) * 1000
    keras_alerts = alert_episodes(test.assign(score=keras_err / meta["threshold"]))
    keras_size = (path / "model.keras").stat().st_size
    print(f"{family} AE {meta['version']} | test rows {len(test):,} | keras file {keras_size / 1024:.0f} KB | "
          f"{len(keras_alerts)} alert episodes")
    print(f"  {'variant':13s} | size KB | ms per row | max score diff | alert episodes | agreement with keras")
    best, sizes = None, {}
    for name, q in (("float32", False), ("dynamic int8", True)):
        blob = convert(model, q)
        err, ms = tflite_errors(blob, X)
        alerts = alert_episodes(test.assign(score=err / meta["threshold"]))
        both = alerts.merge(keras_alerts, on=["equipment_id", "alert_ts"]).shape[0]
        agree = both / max(len(keras_alerts), 1)
        diff = float(np.max(np.abs(err - keras_err) / meta["threshold"]))
        print(f"  {name:13s} | {len(blob) / 1024:7.1f} | {ms:10.3f} | {diff:14.4f} | {len(alerts):14d} | {agree:.1%}")
        sizes[name] = len(blob)
        if q:
            best = (name, blob, agree)
    if best[2] < 0.98 or sizes["dynamic int8"] > 0.9 * sizes["float32"]:
        # int8 changed the alerts, or saved nothing: this AE has ~1,500 weights and TFLite only quantizes
        # tensors with more than 1,024 values, so here int8 buys nothing. It matters for bigger models.
        best = ("float32", convert(model, False), 1.0)
    name, blob, _ = best
    b = OUT / family
    shutil.rmtree(b, ignore_errors=True)
    b.mkdir(parents=True)
    (b / "model.tflite").write_bytes(blob)
    shutil.copy(path / "scaler.json", b / "scaler.json")
    c = load_contract(family)
    (b / "contract.json").write_text(json.dumps({"family": family, "version": c.version, "feature_order": list(c.feature_order),
                                                 "neutral_defaults": c.neutral_defaults, "order_hash": c.order_hash}))
    manifest = {"family": family, "model_version": meta["version"], "variant": name, "threshold": meta["threshold"],
                "order_hash": c.order_hash, "persist_rows": 3,
                "files": {f.name: sha(f) for f in sorted(b.iterdir())}}
    (b / "manifest.json").write_text(json.dumps(manifest, indent=2))
    recipe = Path("edge/tflite/recipe.yaml")
    recipe.write_text(RECIPE.format(family=family, version=meta["version"], sha=sha(b / "model.tflite")))
    print(f"  -> shipped '{name}' bundle to {b} | Greengrass recipe {recipe}")
    print(f"  keras on this laptop: {keras_ms:.4f} ms per row in a batch of {len(X):,} (batch scoring is cheaper per row)")


RECIPE = """# Lesson 11.4: AWS IoT Greengrass v2 component recipe for the edge anomaly model (generated).
# Deploy: upload the bundle to S3, create the component version, deploy to the thing group of the plant.
# Rollback = deploy the previous component version (Greengrass keeps it).
RecipeFormatVersion: "2020-01-25"
ComponentName: com.pdm.edge.anomaly.{family}
ComponentVersion: "1.0.{version}"
ComponentDescription: "Edge anomaly scoring for {family} (TFLite), alerts locally when the uplink is down"
ComponentPublisher: pdm-ml-platform
ComponentDependencies:
  com.pdm.edge.collector:            # Module 2: the collector + disk buffer
    VersionRequirement: ">=1.0.0"
Manifests:
  - Platform: {{os: linux}}
    Artifacts:
      - URI: s3://pdm-artifacts/edge/{family}/{version}/bundle.zip
        Unarchive: ZIP
        Digest: "{sha}"
        Algorithm: SHA-256
    Lifecycle:
      Install: python3 -m pip install --user tflite-runtime==2.14.0 numpy
      Run: python3 -m edge.tflite.edge_scorer {{artifacts:decompressedPath}}/bundle
"""

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "pump")
