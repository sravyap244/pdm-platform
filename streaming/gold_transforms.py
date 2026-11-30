"""Lesson 3.5: Silver -> Gold. One row per machine per window (1 minute), features from the SHARED core.

Two steps, so the stream has ONE stateful operator (Rule 3):
  1) windows():   group Silver by machine + 1-minute window, COUNT the rows and COLLECT them (stateful)
  2) featurize(): turn each collected minute into features with ml.features.core.minute_features
                  (stateless, runs per micro-batch) -> same Python math as training and serving (Rule 2)
"""
import pandas as pd
from pyspark.sql import functions as F
from pyspark.sql import types as T

from ml.features.core import minute_features
from ml.features.missing import fill_missing
from schemas.raw_contract import CHANNELS

WINDOW = "1 minute"        # X1 decides this (scripts/gold_experiments.py)
MIN_ROWS = 30              # X2 decides this: fewer readings than this = not a trustworthy minute
GOLD_KEYS = ["equipment_id", "window_start"]

GOLD_SCHEMA = T.StructType([
    T.StructField("equipment_id", T.StringType()),
    T.StructField("family", T.StringType()),
    T.StructField("plant_id", T.StringType()),
    T.StructField("window_start", T.TimestampType()),
    T.StructField("window_end", T.TimestampType()),
    T.StructField("n_rows", T.IntegerType()),
    T.StructField("features", T.MapType(T.StringType(), T.DoubleType())),
    T.StructField("imputed", T.ArrayType(T.StringType())),      # Lesson 4.2: features filled with defaults
    T.StructField("event_date", T.DateType()),
])


def windows(silver):
    """Group one machine's readings into 1-minute windows (by ts_device = when MEASURED, not when arrived)."""
    return (silver
            .groupBy("equipment_id", "equipment_type", "plant_id", F.window("ts_device", WINDOW))
            .agg(F.count("*").alias("n_rows"),
                 F.collect_list(F.struct("ts_device", "dq_issues", *CHANNELS)).alias("rows")))


def _featurize(batches):
    """Runs on the executors: each input row = one machine-minute with its collected readings."""
    for pdf in batches:
        out = []
        for r in pdf.itertuples():
            rows = pd.DataFrame(list(r.rows))
            features, imputed = fill_missing(r.equipment_type, minute_features(r.equipment_type, rows))
            out.append({
                "equipment_id": r.equipment_id, "family": r.equipment_type, "plant_id": r.plant_id,
                "window_start": r.window["start"], "window_end": r.window["end"],
                "n_rows": int(r.n_rows),
                "features": features,
                "imputed": imputed,
                "event_date": pd.Timestamp(r.window["start"]).date(),
            })
        yield pd.DataFrame(out, columns=[f.name for f in GOLD_SCHEMA.fields])


def featurize(windowed, min_rows=MIN_ROWS):
    """Drop untrustworthy minutes, then compute features with the shared core."""
    return windowed.filter(F.col("n_rows") >= min_rows).mapInPandas(_featurize, schema=GOLD_SCHEMA)
