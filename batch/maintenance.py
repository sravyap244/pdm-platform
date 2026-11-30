"""Lesson 3.8: the daily BATCH jobs that keep the lake healthy. Streams are fast; batch is complete.

  compact    Streams write many tiny files (one set per micro-batch). Reading 10,000 tiny files is slow,
             so OPTIMIZE merges them into a few big ones. Same data, faster reads.
  vacuum     Delta keeps old file versions (for time travel / rollback). VACUUM deletes versions older
             than RETAIN_HOURS so storage doesn't grow forever. Keep >= 7 days so a bad deploy can be
             rolled back and running streams never lose files they still read.
  backfill   Rebuild Silver and Gold for a date range FROM BRONZE. Used when:
               - readings arrived later than the stream watermarks (outage > 2 h, Lesson 3.4 C)
               - a transform bug was fixed (Rule 4: Bronze is immutable, everything else is rebuildable)
             Silver: merge_insert (new readings only). Gold: merge_upsert (a minute rebuilt with MORE
             readings replaces the old, thinner version).
  dq         Daily data-quality numbers per machine: completeness, sensor faults, duplicates in Bronze.
  freshness  How old is each machine's newest reading? A silent machine = a broken edge or sensor.

Run:  python -m batch.maintenance compact
      python -m batch.maintenance vacuum
      python -m batch.maintenance backfill 2026-11-24 2026-11-24
      python -m batch.maintenance dq 2026-11-24
      python -m batch.maintenance freshness
"""
import sys

from delta.tables import DeltaTable
from pyspark.sql import functions as F

from streaming.gold_transforms import GOLD_KEYS, featurize, windows
from streaming.silver_transforms import to_silver
from streaming.spark_session import get_spark
from streaming.writers import merge_insert, merge_upsert

BRONZE = "data/lake/bronze/telemetry"
SILVER = "data/lake/silver/telemetry"
GOLD = "data/lake/gold/machine_minute"
TABLES = (BRONZE, SILVER, GOLD)
SILVER_KEYS = ["equipment_id", "ts_device", "seq"]
RETAIN_HOURS = 168                   # 7 days
STALE_MINUTES = 5                    # no reading for 5 min while the plant is running = investigate


def compact(spark):
    for path in TABLES:
        before = DeltaTable.forPath(spark, path).detail().first().numFiles
        DeltaTable.forPath(spark, path).optimize().executeCompaction()
        after = DeltaTable.forPath(spark, path).detail().first().numFiles
        print(f"{path:35s} files {before:5d} -> {after:5d}")


def vacuum(spark):
    for path in TABLES:
        DeltaTable.forPath(spark, path).vacuum(RETAIN_HOURS)
        print(f"{path:35s} vacuumed (kept {RETAIN_HOURS} h of history)")


def backfill(spark, date_from, date_to):
    silver = (to_silver(spark.read.format("delta").load(BRONZE))
              .filter(F.col("event_date").between(date_from, date_to))
              .dropDuplicates(SILVER_KEYS))
    merge_insert(spark, silver, SILVER, SILVER_KEYS)
    full_days = spark.read.format("delta").load(SILVER).filter(F.col("event_date").between(date_from, date_to))
    gold = featurize(windows(full_days))
    merge_upsert(spark, gold, GOLD, GOLD_KEYS)
    print(f"backfilled {date_from}..{date_to}: silver rows {full_days.count()} | gold minutes {gold.count()}")


def dq(spark, day):
    s = spark.read.format("delta").load(SILVER).filter(F.col("event_date") == day)
    b = (spark.read.format("delta").load(BRONZE)
         .filter(F.to_date(F.to_timestamp("ts_device")) == day))
    seconds = s.agg(F.unix_timestamp(F.max("ts_device")) - F.unix_timestamp(F.min("ts_device")) + 1).first()[0] or 0
    report = (s.groupBy("equipment_id")
              .agg(F.count("*").alias("rows"),
                   F.sum(F.when(F.size("dq_issues") > 0, 1).otherwise(0)).alias("sensor_faults"))
              .withColumn("completeness", F.round(F.col("rows") / F.lit(max(seconds, 1)), 3)))
    report.orderBy("completeness").show(10, truncate=False)
    dups = b.count() - b.select("equipment_id", "ts_device", "seq").distinct().count()
    print(f"{day}: span {seconds} s | machines {report.count()} | duplicate readings in Bronze {dups}")


def freshness(spark):
    s = spark.read.format("delta").load(SILVER)
    lag = (s.groupBy("equipment_id").agg(F.max("ts_device").alias("newest"))
           .withColumn("minutes_silent",
                       F.round((F.unix_timestamp(F.current_timestamp()) - F.unix_timestamp("newest")) / 60, 1))
           .orderBy(F.desc("minutes_silent")))
    lag.show(10, truncate=False)
    stale = lag.filter(F.col("minutes_silent") > STALE_MINUTES).count()
    print(f"machines silent for more than {STALE_MINUTES} min: {stale}")


if __name__ == "__main__":
    job, args = sys.argv[1], sys.argv[2:]
    spark = get_spark(f"batch-{job}")
    {"compact": lambda: compact(spark), "vacuum": lambda: vacuum(spark),
     "backfill": lambda: backfill(spark, *args), "dq": lambda: dq(spark, *args),
     "freshness": lambda: freshness(spark)}[job]()
    spark.stop()
