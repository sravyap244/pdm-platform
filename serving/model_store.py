"""Lesson 11.1: what the API loads, and from where. The registry (Module 10) decides; the API obeys.

For each family, at start-up and on POST /admin/reload:
  anomaly  1) the registry's champion AE  2) else the newest AE folder whose evaluation passes the gates
           3) else the robust-z BASELINE (Module 9: where the AE lost to it, we ship the baseline)
  rul      1) champion LSTM  2) else the newest passing LSTM  3) else NONE: the family runs "anomaly-only"
           (alerts without a countdown) until a model passes the gates. A wrong countdown is worse than none.
Every loaded model is checked against the family's feature contract: order_hash must match, or the model is
refused (a reordered vector gives confident garbage, 7.10). Missing features -> neutral defaults + an
"imputed" list in the answer (4.2), never a crash.

Speed: Keras' model.predict() costs ~20-50 ms of set-up per call, and an eager model(x) call of the LSTM ~80 ms
(it runs the 60 time steps one Python step at a time). Wrapped in tf.function, the graph is compiled once and a
single prediction takes ~2-4 ms. Serving compiles every model at load time (and warms it up), so the first
request is not the slow one.
"""
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ml.evaluation.gates import check
from schemas.features.contract import load_contract
from schemas.raw_contract import FAMILY_CHANNELS

TARGET_SCALE = 168.0
SEQ_LEN = 60


def family_of(equipment_id):
    fam = equipment_id.rsplit("_", 1)[0]
    if fam not in FAMILY_CHANNELS:
        raise KeyError(f"unknown machine family for {equipment_id}")
    return fam


@dataclass
class Loaded:
    family: str
    kind: str                       # "autoencoder" | "robust_z" | "lstm_rul"
    version: str
    source: str                     # "champion" | "latest passing" | "baseline"
    model: object = None
    center: np.ndarray = None
    scale: np.ndarray = None
    threshold: float = 1.0
    quantile: bool = False
    extra: dict = field(default_factory=dict)


def _passing(family, folder):
    for p in sorted((Path("models") / family / folder).glob("*"), reverse=True):
        ev = p / "evaluation.json"
        if ev.exists() and check(json.loads(ev.read_text()))[0]:
            return p
    return None


def _keras(path):
    import tensorflow as tf
    model = tf.keras.models.load_model(path / "model.keras", compile=False)
    fn = tf.function(lambda x: model(x, training=False), reduce_retracing=True)
    shape = [1] + [d or 1 for d in model.input_shape[1:]]
    fn(np.zeros(shape, "float32"))                                   # warm-up: compile now, not on request 1
    return fn


def _load_nn(family, path, kind, source, contract):
    meta = json.loads((path / "meta.json").read_text())
    if meta["order_hash"] != contract.order_hash:
        raise ValueError(f"{path}: order_hash {meta['order_hash']} != contract {contract.order_hash}: refused")
    sc = json.loads((path / "scaler.json").read_text())
    return Loaded(family, kind, meta["version"], source, _keras(path), np.array(sc["center"], "float32"),
                  np.array(sc["scale"], "float32"), float(meta.get("threshold", 1.0)),
                  meta.get("outputs") == "p10,p50,p90", {"path": str(path)})


def _robust_z(family, contract):
    """Baseline scorer fitted from the healthy training rows; threshold = 99th percentile of healthy validation."""
    from ml.data.datasets import family_dataset, healthy_train_val
    rows, _, feats = family_dataset(family)
    tr, va = healthy_train_val(rows, feats)
    med = np.median(tr[feats].to_numpy(float), 0)
    mad = np.median(np.abs(tr[feats].to_numpy(float) - med), 0) * 1.4826
    mad = np.where(mad > 0, mad, 1.0)
    thr = float(np.quantile(np.max(np.abs(va[feats].to_numpy(float) - med) / mad, 1), 0.99))
    return Loaded(family, "robust_z", "baseline", "baseline", None, med.astype("float32"), mad.astype("float32"), thr)


class ModelStore:
    def __init__(self, families=None):
        self.families = list(families or FAMILY_CHANNELS)
        self.lock = threading.Lock()
        self.anomaly, self.rul, self.contracts, self.errors = {}, {}, {}, {}

    def load(self):
        """Builds the new set aside, then swaps it in one step: requests never see half a reload."""
        from ml.registry.registry import champion_path
        anomaly, rul, contracts, errors = {}, {}, {}, {}
        for fam in self.families:
            c = contracts[fam] = load_contract(fam)
            try:
                p, src = champion_path(fam, "autoencoder"), "champion"
                if p is None:
                    p, src = _passing(fam, "ae"), "latest passing"
                anomaly[fam] = _load_nn(fam, p, "autoencoder", src, c) if p else _robust_z(fam, c)
            except Exception as e:                       # one broken family must not take the API down
                errors[f"{fam}/anomaly"] = str(e)
            try:
                p, src = champion_path(fam, "lstm_rul"), "champion"
                if p is None:
                    p, src = _passing(fam, "lstm"), "latest passing"
                if p:
                    rul[fam] = _load_nn(fam, p, "lstm_rul", src, c)
            except Exception as e:
                errors[f"{fam}/rul"] = str(e)
        with self.lock:
            self.anomaly, self.rul, self.contracts, self.errors = anomaly, rul, contracts, errors
        return self.summary()

    def summary(self):
        out = {}
        for fam in self.families:
            a, r = self.anomaly.get(fam), self.rul.get(fam)
            out[fam] = {"anomaly": a and {"kind": a.kind, "version": a.version, "source": a.source},
                        "rul": r and {"version": r.version, "source": r.source, "quantile": r.quantile},
                        "mode": "full" if r else "anomaly-only"}
        return {"families": out, "errors": self.errors}

    # ---- scoring -------------------------------------------------------------------------------------
    def vectors(self, family, feature_dicts):
        c = self.contracts[family]
        vecs, imputed = zip(*(c.vectorize(f) for f in feature_dicts))
        return np.array(vecs, "float32"), list(imputed)

    def score_anomaly(self, family, feature_dicts):
        """Returns (scores, imputed lists, model). score > 1 = above the alert threshold."""
        m = self.anomaly[family]
        X, imputed = self.vectors(family, feature_dicts)
        if m.kind == "robust_z":
            s = np.max(np.abs(X - m.center) / m.scale, axis=1) / m.threshold
        else:
            Xs = (X - m.center) / m.scale
            rec = m.model(Xs.astype("float32")).numpy()
            s = np.mean((rec - Xs) ** 2, axis=1) / m.threshold
        return s, imputed, m

    def predict_rul(self, family, sequences):
        """sequences: list of SEQ_LEN feature dicts each (oldest first). Returns (p10, p50 or None, model)."""
        m = self.rul.get(family)
        if m is None:
            return None, None, None
        X = np.stack([self.vectors(family, seq)[0] for seq in sequences])
        out = m.model(((X - m.center) / m.scale).astype("float32")).numpy() * TARGET_SCALE
        if m.quantile:
            out = np.sort(out, axis=1)
            return np.minimum(out[:, 0], 168), np.minimum(out[:, 1], 168), m
        return np.minimum(out.ravel(), 168), None, m
