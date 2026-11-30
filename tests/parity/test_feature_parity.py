"""Lesson 7.10: training/serving PARITY. For random (machine, minute) pairs, the contract vector built by the
SERVING path (ml/features/online.py: Redis minutes + stored baseline) must equal the vector built by the
TRAINING path (ml/features/build.py). If someone changes one path and not the other, this test fails in CI.
Run:  python -m tests.parity.test_feature_parity     (needs history + labels from Module 5)
"""
import numpy as np

from ml.data.load import family_frame
from ml.features.baseline import daily_baselines
from ml.features.build import TREND_WINDOW, build_family_table, z_columns
from ml.features.online import online_features
from ml.features.regime import running_mask
from schemas.features.contract import load_contract


def test_pump_training_equals_serving(n=200):
    family = "pump"
    contract, zc = load_contract(family), z_columns(family)
    train, _ = build_family_table(family, every=1)
    gold, _ = family_frame(family, every=1, with_labels=False)
    gold = gold[running_mask(gold, family)]
    rng = np.random.default_rng(0)
    # include minutes right after a stop (gap), where a naive online slope would differ
    checked = 0
    for i in rng.choice(len(train), n, replace=False):
        row = train.iloc[i]
        g = gold[gold.equipment_id == row.equipment_id].sort_values("window_start")
        hist = g[g.window_start <= row.window_start].tail(TREND_WINDOW)
        minutes = [r[contract_cols(g)].to_dict() for _, r in hist.iterrows()]
        base = daily_baselines(g, zc).set_index("day")
        day = row.window_start.floor("D")
        b = base.loc[day].to_dict() if day in base.index else {}
        serving, _ = contract.vectorize(online_features(family, minutes, b, zc))
        training, _ = contract.vectorize({k: row[k] for k in contract.feature_order})
        assert np.allclose(serving, training, rtol=1e-6, atol=1e-6, equal_nan=True), (row.equipment_id, row.window_start)
        checked += 1
    return checked


def contract_cols(g):
    return [c for c in g.columns if c not in ("equipment_id", "family", "plant_id", "window_end", "imputed",
                                              "phase", "mode")]


if __name__ == "__main__":
    print(f"serving vector == training vector on {test_pump_training_equals_serving()} random pump minutes: OK")
