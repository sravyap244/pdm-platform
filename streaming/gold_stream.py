"""Lesson 3.5 (+3.7): Q3 = Silver -> Gold, as a Spark STREAM, and push each new minute to Redis.

- Watermark on ts_device: a minute is written once the watermark passes its end (it is "closed").
  GOLD_WATERMARK = how long we wait for late readings before closing a minute = extra ALERT DELAY.
  Silver waits 2 h (we must not lose data); Gold waits only minutes (alerts must be fast).
  Readings later than that are still in Silver; the batch backfill (3.8) rebuilds those minutes.
- Write = idempotent MERGE on (equipment_id, window_start) inside foreachBatch (Rule 7).
- If REDIS_HOST is set, the same rows go to the online store (Lesson 3.7).

Run:  python -m streaming.gold_stream                      (Gold only)
      REDIS_HOST=localhost python -m streaming.gold_stream (Gold + Redis)
Note: with trigger availableNow, the LAST few minutes stay open (the watermark has not passed them yet).
      They are written by the next run, when newer data moves the watermark forward.
"""
import os
from datetime import datetime, timezone

from pyspark.sql import functions as F

from streaming.gold_transforms import GOLD_KEYS, featurize, windows
from streaming.spark_session import get_spark
from streaming.writers import merge_insert

SILVER = "data/lake/silver/telemetry"
GOLD = "data/lake/gold/machine_minute"
CHECKPOINT = "data/checkpoints/gold_machine_minute"
GOLD_WATERMARK = "3 minutes"

spark = get_spark("q3-silver-to-gold")


def push_to_redis(gold):
    from feature_store.online_store import push_gold_rows
    rows = (gold.select("equipment_id", "n_rows", "features",
                        F.unix_timestamp("window_start").alias("ws")).collect())
    push_gold_rows([{"equipment_id": r.equipment_id, "n_rows": r.n_rows, "features": r.features,
                     "window_start": datetime.fromtimestamp(r.ws, tz=timezone.utc)} for r in rows])


def write_batch(batch_df, batch_id):
    gold = featurize(batch_df).persist()
    merge_insert(spark, gold, GOLD, GOLD_KEYS)
    if os.environ.get("REDIS_HOST"):
        push_to_redis(gold)
    gold.unpersist()


silver = spark.readStream.format("delta").load(SILVER).withWatermark("ts_device", GOLD_WATERMARK)
query = (windows(silver).writeStream
         .foreachBatch(write_batch)
         .outputMode("append")                 # each minute is emitted ONCE, after the watermark passes it
         .option("checkpointLocation", CHECKPOINT)
         .trigger(availableNow=True)
         .start())
query.awaitTermination()
for p in query.recentProgress:
    print(f"batch {p['batchId']} | silver rows in {p['numInputRows']}")
spark.stop()
