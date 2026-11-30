"""Lesson 3.5 check: what does Gold look like? One row per machine per minute, features in a map."""
from pyspark.sql import functions as F

from streaming.spark_session import get_spark

spark = get_spark("check-gold")
g = spark.read.format("delta").load("data/lake/gold/machine_minute")
print(f"gold rows {g.count()} | machines {g.select('equipment_id').distinct().count()}"
      f" | duplicates {g.count() - g.select('equipment_id', 'window_start').distinct().count()}")
(g.filter("equipment_id = 'pump_007'")
  .select("window_start", "n_rows",
          F.col("features")["temperature_mean"].alias("temp_mean"),
          F.col("features")["vibration_std"].alias("vib_std"),
          F.col("features")["vib_rms"].alias("vib_rms"),
          F.col("features")["vib_kurtosis"].alias("vib_kurt"))
  .orderBy("window_start").show(5, truncate=False))
spark.stop()
