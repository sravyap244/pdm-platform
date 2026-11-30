"""Experiment (Rule 7): what happens when a job RETRIES a batch it already wrote?

Story: Silver is written in 2 batches (first 15 s, last 15 s of the sample). Batch 2 is written,
then the job crashes before it can record "batch 2 done", so on restart it writes batch 2 AGAIN.
  append     - just add the rows
  overwrite  - replace the whole table with the batch
  merge      - insert only rows whose key (equipment_id, ts_device, seq) is not there yet
"""
import shutil

from pyspark.sql import functions as F

from streaming.silver_transforms import BRONZE_SCHEMA, to_silver
from streaming.spark_session import get_spark
from streaming.writers import merge_insert

KEYS = ["equipment_id", "ts_device", "seq"]
LAKE = "data/lake/experiment"

spark = get_spark("idempotency-experiment")
silver = to_silver(spark.read.schema(BRONZE_SCHEMA).json("data/samples/bronze_sample.jsonl")).cache()
first_seq = silver.agg(F.min("seq")).first()[0]
b1 = silver.filter(F.col("seq") < first_seq + 15)
b2 = silver.filter(F.col("seq") >= first_seq + 15)
expected = silver.select(*KEYS).distinct().count()


def write(mode, df, path):
    if mode == "append":
        df.write.format("delta").mode("append").save(path)
    elif mode == "overwrite":
        df.write.format("delta").mode("overwrite").save(path)
    else:
        merge_insert(spark, df, path, KEYS)


shutil.rmtree(LAKE, ignore_errors=True)
print(f"expected rows (unique readings): {expected}")
for mode in ("append", "overwrite", "merge"):
    path = f"{LAKE}/{mode}"
    for batch in (b1, b2, b2):                       # batch 2 is written twice (the retry)
        write(mode, batch, path)
    t = spark.read.format("delta").load(path)
    rows, unique = t.count(), t.select(*KEYS).distinct().count()
    print(f"{mode:9s} | rows {rows:5d} | unique {unique:5d} | duplicates {rows - unique:4d}"
          f" | missing {expected - unique:4d}")
spark.stop()
