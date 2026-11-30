"""Lesson 4.1: the SIX dimensions of data quality, measured per machine per day on Silver.

  completeness  rows received / rows expected (1 per second over the machine's active span)
  validity      share of rows with NO contract issue (dq_issues empty)
  uniqueness    distinct readings (equipment_id, ts_device, seq) / rows
  timeliness    share of rows that reached the cloud within 60 s (ts_iot_core - ts_device)
  consistency   share of rows whose seq is higher than the previous row's (time and counter agree)
  accuracy      share of minutes (with >= 30 readings) where NO running channel is frozen (std = 0)
                -> a stuck sensor repeats one value: in range, valid, on time... and wrong.
Each one answers a different question; a table can be 100% complete and still useless (all frozen).

Run:  python -m batch.quality.dimensions 2026-11-24   -> prints + saves data/lake/quality/daily_dimensions
"""
import sys

from pyspark.sql import Window
from pyspark.sql import functions as F

from schemas.raw_contract import FAMILY_CHANNELS

SILVER = "data/lake/silver/telemetry"
OUT = "data/lake/quality/daily_dimensions"
TIMELY_SECONDS = 60
ALL_CHANNELS = sorted({c for chans in FAMILY_CHANNELS.values() for c in chans})


def daily_dimensions(silver):
    """silver: Silver rows for ONE day. Returns one row per machine with the six scores (0-1)."""
    order = Window.partitionBy("equipment_id").orderBy("ts_device", "seq")
    s = (silver
         .withColumn("prev_seq", F.lag("seq").over(order))
         .withColumn("seq_ok", F.when(F.col("prev_seq").isNull() | (F.col("seq") > F.col("prev_seq")), 1).otherwise(0))
         .withColumn("lag_s", F.unix_timestamp("ts_iot_core") - F.unix_timestamp("ts_device")))
    per_row = (s.groupBy("equipment_id", "equipment_type")
               .agg(F.count("*").alias("rows"),
                    (F.unix_timestamp(F.max("ts_device")) - F.unix_timestamp(F.min("ts_device")) + 1).alias("span_s"),
                    F.countDistinct("equipment_id", "ts_device", "seq").alias("distinct_rows"),
                    F.avg(F.when(F.size("dq_issues") == 0, 1).otherwise(0)).alias("validity"),
                    F.avg(F.when(F.col("lag_s") <= TIMELY_SECONDS, 1).otherwise(0)).alias("timeliness"),
                    F.avg("seq_ok").alias("consistency")))
    minute = (silver.groupBy("equipment_id", F.window("ts_device", "1 minute"))
              .agg(F.count("*").alias("n"),
                   *[F.stddev_pop(c).alias(f"{c}_sd") for c in ALL_CHANNELS],
                   *[F.max(c).alias(f"{c}_max") for c in ALL_CHANNELS])
              .filter(F.col("n") >= 30))          # only judge minutes with enough readings (X2)
    frozen = F.lit(False)
    for c in ALL_CHANNELS:                     # frozen = the channel moved 0 while showing a non-zero value
        frozen = frozen | ((F.col(f"{c}_sd") == 0) & (F.col(f"{c}_max") > 0))
    accuracy = minute.groupBy("equipment_id").agg(F.avg(F.when(frozen, 0).otherwise(1)).alias("accuracy"))
    return (per_row.join(accuracy, "equipment_id")
            .withColumn("completeness", F.least(F.lit(1.0), F.col("rows") / F.col("span_s")))
            .withColumn("uniqueness", F.col("distinct_rows") / F.col("rows"))
            .select("equipment_id", "equipment_type", "rows",
                    *[F.round(c, 4).alias(c) for c in
                      ("completeness", "validity", "uniqueness", "timeliness", "consistency", "accuracy")]))


if __name__ == "__main__":
    from streaming.spark_session import get_spark
    day = sys.argv[1]
    spark = get_spark("dq-dimensions")
    report = daily_dimensions(spark.read.format("delta").load(SILVER).filter(F.col("event_date") == day))
    report = report.withColumn("day", F.lit(day).cast("date"))
    report.orderBy("completeness").show(36, truncate=False)
    report.write.format("delta").mode("overwrite").option("replaceWhere", f"day = '{day}'").save(OUT)
    spark.stop()
