"""Lesson 2.5: create the raw Kafka topic ON PURPOSE, with our design (not auto-created).
On AWS this is done by Terraform (Lesson 12.1).

Run:  python -m scripts.create_topic            (create if missing)
      python -m scripts.create_topic --reset    (delete + create again = empty topic, for a clean test)
"""
import sys
import time

from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import TopicAlreadyExistsError, UnknownTopicOrPartitionError

TOPIC = "pdm.raw.v1"
PARTITIONS = 48                       # X26: room to grow; can't shrink later
RETENTION_MS = 7 * 24 * 3600 * 1000   # 7 days of replay

admin = KafkaAdminClient(bootstrap_servers="localhost:9092")
if "--reset" in sys.argv:
    try:
        admin.delete_topics([TOPIC])
        print("deleted", TOPIC)
        time.sleep(3)                 # give Kafka a moment to finish deleting
    except UnknownTopicOrPartitionError:
        pass
try:
    admin.create_topics([NewTopic(TOPIC, num_partitions=PARTITIONS, replication_factor=1,
                                  topic_configs={"retention.ms": str(RETENTION_MS)})])
    print("created", TOPIC)
except TopicAlreadyExistsError:
    print(TOPIC, "already exists")

desc = admin.describe_topics([TOPIC])[0]
print(f"{TOPIC}: {len(desc['partitions'])} partitions")
admin.close()
