"""Lesson 4.5: FRESHNESS = is the data recent enough to act on? Two different questions:

  1) Silence:  minutes since each machine's newest reading (now - max ts_device).
               A machine that stops talking looks "healthy" to every model -> the most dangerous gap.
  2) Latency:  how long readings take to reach the cloud (ts_iot_core - ts_device), p50 / p95 / p99.
               Rising latency = network trouble or a backlog draining after an outage (Lesson 2.2).

Status per machine:  OK  |  LATE (p99 latency > 60 s)  |  SILENT (no reading for > 5 min)
A SILENT machine must raise a data-quality alert, never be scored as normal.

Run:  python -m batch.quality.freshness
"""
from pyspark.sql import functions as F

SILVER = "data/lake/silver/telemetry"
SILENT_MINUTES = 5
LATE_P99_SECONDS = 60


def freshness_report(silver, now_col=None):
    now = now_col if now_col is not None else F.current_timestamp()
    lag = F.unix_timestamp("ts_iot_core") - F.unix_timestamp("ts_device")
    return (silver.groupBy("equipment_id")
            .agg(F.max("ts_device").alias("newest"),
                 F.percentile_approx(lag, 0.5).alias("latency_p50_s"),
                 F.percentile_approx(lag, 0.95).alias("latency_p95_s"),
                 F.percentile_approx(lag, 0.99).alias("latency_p99_s"))
            .withColumn("minutes_silent", F.round((F.unix_timestamp(now) - F.unix_timestamp("newest")) / 60, 1))
            .withColumn("status",
                        F.when(F.col("minutes_silent") > SILENT_MINUTES, "SILENT")
                         .when(F.col("latency_p99_s") > LATE_P99_SECONDS, "LATE")
                         .otherwise("OK")))


if __name__ == "__main__":
    from streaming.spark_session import get_spark
    spark = get_spark("dq-freshness")
    r = freshness_report(spark.read.format("delta").load(SILVER))
    r.orderBy(F.desc("minutes_silent")).show(36, truncate=False)
    r.groupBy("status").count().show()
    spark.stop()
