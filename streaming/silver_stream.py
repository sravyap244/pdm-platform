"""Lesson 3.4 (Part B): Q2a = Bronze -> Silver, as a Spark STREAM, with deduplication.

Same to_silver() as the batch version (Lesson 3.2) -> one piece of code for batch AND stream (Rule 2).
Dedup key = (equipment_id, ts_device, seq): one reading of one machine (seq from Lesson 2.2).

Rule 3: ONE stateful operator per query. Dedup is stateful: Spark must REMEMBER every key it has seen.
The WATERMARK says how long to remember: keys older than (latest ts_device - WATERMARK) are forgotten.
  - longer watermark  -> catches duplicates that arrive later, but more memory (state)
  - shorter watermark -> less memory, but a very late duplicate slips through
WATERMARK = 2 hours, chosen in Part C (experiment X3): 1 min lost 1,836 and 10 min lost 864 late readings.

Run:  python -m streaming.silver_stream
"""
from streaming.silver_transforms import to_silver
from streaming.spark_session import get_spark

BRONZE = "data/lake/bronze/telemetry"
SILVER = "data/lake/silver/telemetry"
CHECKPOINT = "data/checkpoints/silver_telemetry"
KEYS = ["equipment_id", "ts_device", "seq"]
WATERMARK = "2 hours"      # chosen by experiment X3 (10 min lost 864 late readings)

spark = get_spark("q2a-bronze-to-silver")

silver = (to_silver(spark.readStream.format("delta").load(BRONZE))
          .withWatermark("ts_device", WATERMARK)
          .dropDuplicatesWithinWatermark(KEYS))

query = (silver.writeStream.format("delta")
         .outputMode("append")
         .option("checkpointLocation", CHECKPOINT)
         .option("mergeSchema", "true")        # Lesson 4.6: new optional channels (raw.v2) become new columns
         .partitionBy("event_date")
         .trigger(availableNow=True)
         .start(SILVER))
query.awaitTermination()
for p in query.recentProgress:
    state = p["stateOperators"][0]["numRowsTotal"] if p["stateOperators"] else 0
    print(f"batch {p['batchId']} | rows in {p['numInputRows']} | keys remembered (state) {state}")
spark.stop()
