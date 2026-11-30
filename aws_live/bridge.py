"""Phase 1: runs on ECS Fargate. IoT Core (pdm/+/+/raw) -> MSK Serverless topic raw.v1, key = equipment_id."""
import json
import os
import threading
import time
from collections import Counter

import paho.mqtt.client as mqtt
from kafka import KafkaProducer
from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import TopicAlreadyExistsError

from aws_live.common import iot_tls_context, msk_iam_config

TOPIC, PARTITIONS = os.environ.get("TOPIC", "raw.v1"), int(os.environ.get("PARTITIONS", "12"))
BOOTSTRAP = os.environ["MSK_BOOTSTRAP"]
stats, parts, lock = Counter(), Counter(), threading.Lock()


def ensure_topic():
    admin = KafkaAdminClient(bootstrap_servers=BOOTSTRAP, client_id="pdm-bridge-admin", **msk_iam_config())
    try:
        admin.create_topics([NewTopic(TOPIC, num_partitions=PARTITIONS, replication_factor=3,
                                      topic_configs={"retention.ms": str(24 * 3600 * 1000)})])
        print(f"bridge: created topic {TOPIC} ({PARTITIONS} partitions)", flush=True)
    except TopicAlreadyExistsError:
        print(f"bridge: topic {TOPIC} exists", flush=True)
    admin.close()


def main():
    ensure_topic()
    producer = KafkaProducer(bootstrap_servers=BOOTSTRAP, client_id="pdm-bridge", acks="all", linger_ms=20,
                             key_serializer=str.encode, value_serializer=lambda v: v, **msk_iam_config())
    ctx, endpoint = iot_tls_context(os.environ.get("IOT_CERT_SECRET", "pdm/iot/bridge"))

    def on_message(client, userdata, msg):
        with lock:
            stats["received"] += 1
        try:
            env = json.loads(msg.payload)
            md = producer.send(TOPIC, key=env["equipment_id"], value=msg.payload).get(timeout=10)
            with lock:
                stats["written"] += 1
                parts[md.partition] += 1
        except Exception as e:
            with lock:
                stats["errors"] += 1
            print(f"bridge: write failed: {e}", flush=True)

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pdm-bridge-ecs", clean_session=False)
    c.tls_set_context(ctx)
    c.on_connect = lambda cl, u, f, rc, p: (print(f"bridge: connected to IoT Core rc={rc}", flush=True),
                                            cl.subscribe("pdm/+/+/raw", qos=1))
    c.on_message = on_message
    c.connect(endpoint, 8883, keepalive=30)
    c.loop_start()
    while True:
        time.sleep(30)
        with lock:
            print(f"bridge: received {stats['received']:,} | written to {TOPIC} {stats['written']:,} | errors "
                  f"{stats['errors']} | partitions used {len(parts)}/{PARTITIONS}", flush=True)


if __name__ == "__main__":
    main()
