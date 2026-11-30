"""Lesson 5.4: labels.sequences = the LSTM's training examples: 60 consecutive minutes -> RUL at the last one.

Rules:
  - only minutes that HAVE an RUL label (so no down time, no censored minutes)
  - a gap of more than 90 s between two minutes starts a NEW segment: a window never spans a hole
    (missing Gold minutes, a repair). Same rule at serving time (Module 11), so no skew.
  - STRIDE = 5: one window every 5 minutes. Neighbouring windows share 55 of 60 minutes, so stride 1
    gives 5x the rows with very little new information (experiment in scripts/label_experiments.py).
We store an INDEX (machine, start, end, label), not the 60 x features numbers: 500k windows x 60 x ~30
features would be several GB. The training loader (Module 8) cuts the windows out of Gold when needed,
with load_window() below, so Gold stays the single source of the feature values.

Run:  python -m batch.labels.build_lstm_sequences
"""
import numpy as np
import pandas as pd

from batch import lake_io

RUL = "data/lake/gold/labels/rul"
GOLD = "data/lake/gold/history_machine_minute"
SEQUENCES = "data/lake/gold/labels/sequences"
SEQ_LEN, MAX_GAP_S, STRIDE = 60, 90, 5


def sequences_for_machine(labelled, seq_len=SEQ_LEN, stride=STRIDE, max_gap_s=MAX_GAP_S):
    """labelled: ONE machine's RUL rows (window_start, rul_hours). Returns the window index."""
    d = labelled.sort_values("window_start").reset_index(drop=True)
    gap = d.window_start.diff().dt.total_seconds().fillna(0) > max_gap_s
    d["segment"] = gap.cumsum()
    out = []
    for _, seg in d.groupby("segment"):
        idx = seg.index.to_numpy()
        for end in range(seq_len, len(idx) + 1, stride):
            last = idx[end - 1]
            out.append((d.window_start[idx[end - seq_len]], d.window_start[last], d.rul_hours[last]))
    return pd.DataFrame(out, columns=["start_ts", "end_ts", "rul_hours"])


def load_window(gold_machine, end_ts, feature_order, seq_len=SEQ_LEN):
    """For training (Module 8): cut one window out of a machine's Gold rows -> array (60, n_features)."""
    g = gold_machine[gold_machine.window_start <= end_ts].tail(seq_len)
    return np.array([[row.get(f, np.nan) for f in feature_order] for row in g.features], dtype="float32")


if __name__ == "__main__":
    rul = lake_io.read(RUL, columns=["equipment_id", "window_start", "rul_hours"])
    fam = lake_io.read(GOLD, columns=["equipment_id", "family"]).drop_duplicates()
    seqs = []
    for eq, g in rul.groupby("equipment_id"):
        seqs.append(sequences_for_machine(g).assign(equipment_id=eq))
    seqs = pd.concat(seqs, ignore_index=True).merge(fam, on="equipment_id")
    lake_io.overwrite(SEQUENCES, seqs)
    print(f"labelled minutes {len(rul):,} -> LSTM windows {len(seqs):,} (stride {STRIDE})"
          f" | windows ending < 24 h before a failure {int((seqs.rul_hours < 24).sum()):,}")
