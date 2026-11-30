"""Lesson 3.4 check: how many rows in Bronze, and are any Kafka messages stored twice?
A Kafka message is uniquely identified by (partition, offset)."""
from streaming.spark_session import get_spark

spark = get_spark("check-bronze")
b = spark.read.format("delta").load("data/lake/bronze/telemetry")
rows = b.count()
unique_msgs = b.select("kafka_partition", "kafka_offset").distinct().count()
unparsed = b.filter("equipment_id IS NULL").count()
print(f"bronze rows {rows} | unique kafka messages {unique_msgs} | stored twice {rows - unique_msgs}"
      f" | unparsed {unparsed}")
spark.stop()
