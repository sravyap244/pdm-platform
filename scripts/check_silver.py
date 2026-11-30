"""Lesson 3.4 check: Silver should hold each reading ONCE, even though Bronze has duplicates."""
from pyspark.sql import functions as F

from streaming.spark_session import get_spark

spark = get_spark("check-silver")
bronze = spark.read.format("delta").load("data/lake/bronze/telemetry")
silver = spark.read.format("delta").load("data/lake/silver/telemetry")
keys = ["equipment_id", "ts_device", "seq"]
rows = silver.count()
unique = silver.select(*keys).distinct().count()
print(f"bronze rows {bronze.count()} | silver rows {rows} | unique readings {unique} | duplicates {rows - unique}"
      f" | rows with dq_issues {silver.filter(F.size('dq_issues') > 0).count()}")
spark.stop()
