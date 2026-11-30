"""Lesson 3.4 (Part A): Q1 = Kafka -> Bronze, as a Spark STREAM.

Bronze = every message exactly as received + where it came from (Kafka partition/offset) + when we stored it.
  - raw_value keeps the original bytes as text, so even a message we can't parse is never lost.
  - the CHECKPOINT folder remembers which Kafka offsets are already written.
    Restart the job -> it continues where it stopped, nothing written twice (idempotent, Rule 7).

Run:  python -m streaming.bronze_stream
      (trigger availableNow = process everything waiting in Kafka, then stop. Live mode comes later.)
"""
from pyspark.sql import functions as F

from streaming.silver_transforms import BRONZE_SCHEMA
from streaming.spark_session import get_spark

BRONZE = "data/lake/bronze/telemetry"
CHECKPOINT = "data/checkpoints/bronze_telemetry"
ENVELOPE = BRONZE_SCHEMA[:-2]          # the envelope fields only (kafka_partition/offset come from Kafka itself)

spark = get_spark("q1-kafka-to-bronze", kafka=True)

kafka = (spark.readStream.format("kafka")
         .option("kafka.bootstrap.servers", "localhost:9092")
         .option("subscribe", "pdm.raw.v1")
         .option("startingOffsets", "earliest")        # first run only; after that the checkpoint decides
         .option("maxOffsetsPerTrigger", 5000)         # at most 5000 messages per micro-batch
         .load())

bronze = (kafka
          .withColumn("raw_value", F.col("value").cast("string"))
          .withColumn("e", F.from_json("raw_value", ENVELOPE))
          .select("e.*", "raw_value",
                  F.col("partition").alias("kafka_partition"),
                  F.col("offset").alias("kafka_offset"),
                  F.col("timestamp").alias("kafka_ts"),
                  F.current_timestamp().alias("ingest_ts"))
          .withColumn("ingest_date", F.to_date("ingest_ts")))

query = (bronze.writeStream.format("delta")
         .outputMode("append")
         .option("checkpointLocation", CHECKPOINT)
         .partitionBy("ingest_date")
         .trigger(availableNow=True)
         .start(BRONZE))
query.awaitTermination()
print("batches:", [p["numInputRows"] for p in query.recentProgress])
spark.stop()
