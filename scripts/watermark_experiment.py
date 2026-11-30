"""Experiment X3: which WATERMARK for the Silver dedup stream?

A 40-minute story, fed to the stream as 20 micro-batches (one file = 2 minutes of arrivals):
  - Chennai (18 machines): online the whole time.
  - Shimla  (18 machines): edge offline from minute 6 to 26 (like Lesson 2.2). Its disk buffer keeps
    everything, and the 20-minute BACKLOG arrives in one go at minute 26 -> genuinely LATE data.
  - At minute 36 the bridge re-sends Chennai's minutes 20-22 (a retry) -> late DUPLICATES.
One reading every 10 s per machine (keeps the experiment fast).

Options:  no watermark (plain dropDuplicates) | 1 minute | 10 minutes | 2 hours
Measure:  genuine readings LOST (dropped as "too late") | duplicates that SLIPPED through | state (memory)
"""
import json
import os
import shutil
from datetime import datetime, timedelta, timezone

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

WORK = "/tmp/pdm_x3"                 # Linux disk (fast); /mnt/c would be very slow for 80 tiny batches
KEYS = ["equipment_id", "ts_device", "seq"]
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SCHEMA = T.StructType([T.StructField("equipment_id", T.StringType()),
                       T.StructField("plant_id", T.StringType()),
                       T.StructField("ts_device", T.StringType()),
                       T.StructField("seq", T.LongType())])


def make_files():
    machines = [(f"m{i:02d}", "chennai" if i < 18 else "shimla") for i in range(36)]
    arrivals = {k: [] for k in range(20)}             # batch number -> rows arriving in it
    for eq, plant in machines:
        for s in range(0, 40 * 60, 10):              # every 10 s for 40 minutes
            row = {"equipment_id": eq, "plant_id": plant,
                   "ts_device": (START + timedelta(seconds=s)).isoformat(), "seq": s // 10}
            minute = s // 60
            if plant == "shimla" and 6 <= minute < 26:
                arrivals[13].append(row)             # backlog arrives at minute 26 (batch 13)
            else:
                arrivals[minute // 2].append(row)
            if plant == "chennai" and 20 <= minute < 22:
                arrivals[18].append(row)             # retry: same rows again at minute 36 (batch 18)
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(f"{WORK}/in")
    for k, rows in arrivals.items():
        path = f"{WORK}/in/batch_{k:02d}.json"
        with open(path, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        os.utime(path, (1_000_000 + k, 1_000_000 + k))   # file order = arrival order
    unique = sum(1 for _ in range(36) for _ in range(0, 2400, 10))
    return unique


def run(spark, label, watermark):
    out, ck = f"{WORK}/out_{label}", f"{WORK}/ck_{label}"
    df = (spark.readStream.schema(SCHEMA).option("maxFilesPerTrigger", 1).json(f"{WORK}/in")
          .withColumn("ts_device", F.to_timestamp("ts_device")))
    if watermark is None:
        df = df.dropDuplicates(KEYS)                      # remembers EVERY key forever
    else:
        df = df.withWatermark("ts_device", watermark).dropDuplicatesWithinWatermark(KEYS)
    q = (df.writeStream.format("parquet").option("checkpointLocation", ck)
         .trigger(availableNow=True).start(out))
    q.awaitTermination()
    state = max((p["stateOperators"][0]["numRowsTotal"] for p in q.recentProgress if p["stateOperators"]),
                default=0)
    return spark.read.parquet(out), state


if __name__ == "__main__":
    expected = make_files()
    spark = (SparkSession.builder.master("local[2]").appName("x3-watermark")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.shuffle.partitions", "2").getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    print(f"genuine readings sent: {expected}  (+ {18 * 12} late duplicates)")
    for label, wm in (("none", None), ("1min", "1 minute"), ("10min", "10 minutes"), ("2h", "2 hours")):
        out, state = run(spark, label, wm)
        rows, unique = out.count(), out.select(*KEYS).distinct().count()
        shimla_lost = 18 * 240 - out.filter("plant_id = 'shimla'").select(*KEYS).distinct().count()
        print(f"watermark {label:6s} | lost {expected - unique:5d} (shimla {shimla_lost:5d})"
              f" | duplicates slipped {rows - unique:4d} | max state (keys in memory) {state:6d}")
    spark.stop()
