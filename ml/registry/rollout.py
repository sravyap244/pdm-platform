"""Lesson 10.4: SHADOW and CANARY. Offline gates say a challenger is good on the TEST period; shadow and canary
check that it behaves on LIVE data before it is trusted with work orders.

SHADOW  both models score exactly the same rows; only the champion's alerts reach people, the challenger's
        are logged. Needs no labels, so it can start the day the challenger is registered. We compare:
        alert agreement (does it raise the same alerts?), extra alerts (new noise?), score rank correlation,
        and speed. Big disagreement is not automatically bad, but someone must look at the examples.
CANARY  a small, FIXED set of machines (hash of equipment_id -> stable bucket, so a machine never flips between
        models) gets the challenger's alerts. After enough time, compare on those machines only: false alarms
        per machine-week and detected failures (anomaly), MAE near failure and late rate (RUL), challenger vs
        what the champion would have said on the same machines. If it is worse -> rejected, nobody was hurt
        much (only the canary share). If not -> promote.

Here both run as a REPLAY of the test period (labels exist), so the demo finishes in minutes; live, shadow
runs ~1 week and canary ~2-4 weeks (it must see a few failures). The decision rules are the same.
"""
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

CANARY_PERCENT = 20


def canary_machines(machines, percent=CANARY_PERCENT, salt="pdm-canary-v1"):
    """Stable assignment: the same machine is always in (or out of) the canary group."""
    pick = [m for m in machines if int(hashlib.sha256(f"{salt}:{m}".encode()).hexdigest(), 16) % 100 < percent]
    return pick or sorted(machines)[:1]                     # at least one machine


def _load(path):
    import tensorflow as tf
    from ml.features.scaling import Scaler
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text())
    compile_ = meta["kind"] == "autoencoder"
    return meta, Scaler.load(path / "scaler.json"), tf.keras.models.load_model(path / "model.keras", compile=compile_)


def ae_scores(path, rows):
    from ml.models.autoencoder import reconstruction_error
    meta, sc, model = _load(path)
    t = time.perf_counter()
    s = reconstruction_error(model, sc.transform(rows)) / meta["threshold"]
    return s, (time.perf_counter() - t) / len(rows) * 1000 * 1000      # ms per 1000 rows


def rul_predictions(path, X):
    from ml.models.lstm import predict_quantiles, predict_rul
    meta, sc, model = _load(path)
    Xs = (X - np.array(sc.center, "float32")) / np.array(sc.scale, "float32")
    t = time.perf_counter()
    p = predict_quantiles(model, Xs)[:, 0] if meta.get("outputs") == "p10,p50,p90" else predict_rul(model, Xs)
    return p, (time.perf_counter() - t) / len(X) * 1000 * 1000


def _match(a, b, tol=pd.Timedelta(hours=1)):
    """Share of alert episodes in a that have an episode in b on the same machine within +/- 1 h."""
    if not len(a):
        return 1.0
    hit = [((b.equipment_id == r.equipment_id) & ((b.alert_ts - r.alert_ts).abs() <= tol)).any() for _, r in a.iterrows()]
    return float(np.mean(hit))


def shadow_ae(champ, chall, family):
    from ml.data.datasets import family_dataset
    from ml.evaluation.events import alert_episodes
    rows, _, _ = family_dataset(family)
    live = rows[rows.split == "test"].copy()
    s1, ms1 = ae_scores(champ, live)
    s2, ms2 = ae_scores(chall, live)
    a1 = alert_episodes(live.assign(score=s1))
    a2 = alert_episodes(live.assign(score=s2))
    rep = {"rows": len(live), "champion_alerts": len(a1), "challenger_alerts": len(a2),
           "agreement": round(_match(a1, a2), 3), "challenger_extra_share": round(1 - _match(a2, a1), 3),
           "score_rank_corr": round(float(spearmanr(s1, s2).statistic), 3),
           "ms_per_1000_rows": {"champion": round(ms1, 2), "challenger": round(ms2, 2)}}
    rep["ok"] = rep["agreement"] >= 0.7 and len(a2) <= 1.5 * max(len(a1), 1)
    return rep


def shadow_rul(champ, chall, family):
    from ml.data.datasets import family_dataset
    _, w, _ = family_dataset(family, stride=5)
    te = w["split"] == "test"
    p1, ms1 = rul_predictions(champ, w["X"][te])
    p2, ms2 = rul_predictions(chall, w["X"][te])
    rep = {"windows": int(te.sum()), "mean_abs_diff_h": round(float(np.mean(np.abs(p1 - p2))), 2),
           "challenger_more_optimistic_6h": round(float(np.mean(p2 - p1 > 6)), 3),
           "ms_per_1000_windows": {"champion": round(ms1, 2), "challenger": round(ms2, 2)}}
    rep["ok"] = rep["challenger_more_optimistic_6h"] <= 0.25
    return rep


def canary_ae(champ, chall, family, percent=CANARY_PERCENT):
    from batch import lake_io
    from ml.data.datasets import family_dataset
    from ml.evaluation.evaluate import FAILURES
    from ml.evaluation.events import alert_episodes, event_metrics
    rows, _, _ = family_dataset(family)
    live = rows[rows.split == "test"]
    group = canary_machines(sorted(live.equipment_id.unique()), percent)
    live = live[live.equipment_id.isin(group)].copy()
    fail = lake_io.read(FAILURES)
    fail = fail[fail.equipment_id.isin(group)]
    period = (live.window_start.min(), live.window_start.max())
    out = {"machines": group}
    for name, p in (("champion", champ), ("challenger", chall)):
        s, _ = ae_scores(p, live)
        out[name] = event_metrics(alert_episodes(live.assign(score=s)), fail, *period, len(group))
    c, n = out["champion"], out["challenger"]
    out["ok"] = (n["false_alarms_per_machine_week"] <= c["false_alarms_per_machine_week"] * 1.1 + 0.05
                 and (n["detected"] or 0) >= (c["detected"] or 0))
    return out


def canary_rul(champ, chall, family, percent=CANARY_PERCENT):
    from ml.data.datasets import family_dataset
    from ml.evaluation.metrics import rul_metrics
    _, w, _ = family_dataset(family, stride=5)
    group = canary_machines(sorted(set(w["equipment_id"])), percent)
    m = (w["split"] == "test") & np.isin(w["equipment_id"], group)
    out = {"machines": group}
    for name, p in (("champion", champ), ("challenger", chall)):
        out[name] = rul_metrics(w["y"][m], rul_predictions(p, w["X"][m])[0])
    c, n = out["champion"], out["challenger"]
    out["ok"] = n["mae_le48"] <= c["mae_le48"] * 1.05 and n["late_rate"] <= c["late_rate"] + 0.02
    return out
