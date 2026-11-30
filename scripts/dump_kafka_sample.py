"""Lesson 3.2: replay the Kafka topic into a local file, so we can build Silver transforms in BATCH first.
(In Lesson 3.4 the same transforms run on the live STREAM.)
We keep Kafka's own coordinates (partition, offset) too: they say exactly where each row came from.
"""
import json
import os

from kafka import KafkaConsumer

OUT = "data/samples/bronze_sample.jsonl"
os.makedirs(os.path.dirname(OUT), exist_ok=True)
consumer = KafkaConsumer(
    "pdm.raw.v1", bootstrap_servers="localhost:9092",
    auto_offset_reset="earliest", enable_auto_commit=False, consumer_timeout_ms=5000,
)
n = 0
with open(OUT, "w") as f:
    for msg in consumer:
        env = json.loads(msg.value)
        env["kafka_partition"], env["kafka_offset"] = msg.partition, msg.offset
        f.write(json.dumps(env) + "\n")
        n += 1
print(f"wrote {n} rows to {OUT}")
