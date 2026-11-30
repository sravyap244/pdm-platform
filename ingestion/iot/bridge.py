"""Lesson 2.4 + 2.5: the cloud side of the MQTT hop (what an AWS IoT Core RULE does).

For every message: add ts_iot_core (when the CLOUD received it) and write it to KAFKA,
topic pdm.raw.v1, key = equipment_id (experiment X26: per-machine order + spread load).

Run:  python -m ingestion.iot.bridge
"""
import json
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from kafka import KafkaProducer

MQTT_TOPIC = "pdm/+/+/+/raw"                   # + = any plant / family / machine
KAFKA_TOPIC = "pdm.raw.v1"
stats = {"n": 0, "max_lag": 0.0, "lags": []}

producer = KafkaProducer(
    bootstrap_servers="localhost:9092",
    key_serializer=lambda k: k.encode(),
    value_serializer=lambda v: json.dumps(v).encode(),
    acks="all",                                # Kafka must confirm the write is stored
)


def on_connect(client, userdata, flags, reason_code, properties):
    print("bridge connected, subscribing to", MQTT_TOPIC, flush=True)
    client.subscribe(MQTT_TOPIC, qos=1)


def on_message(client, userdata, msg):
    env = json.loads(msg.payload)
    now = datetime.now(timezone.utc)
    env["ts_iot_core"] = now.isoformat(timespec="milliseconds")      # arrival time in the cloud
    # .get() waits until Kafka has STORED it -> only then is the MQTT message acknowledged
    producer.send(KAFKA_TOPIC, key=env["equipment_id"], value=env).get(timeout=10)
    lag = (now - datetime.fromisoformat(env["ts_device"])).total_seconds()
    stats["n"] += 1
    stats["lags"].append(lag)
    stats["max_lag"] = max(stats["max_lag"], lag)


if __name__ == "__main__":
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cloud-bridge",
                         clean_session=False)   # persistent session: broker keeps our messages while we're offline
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 5)
    client.connect_async("localhost", 1883)
    client.loop_start()
    try:
        while True:
            time.sleep(5)
            lags = sorted(stats["lags"]) or [0.0]
            print(f"sent to Kafka {stats['n']:6d} | lag p50 {lags[len(lags)//2]:5.1f} s"
                  f" | lag max {stats['max_lag']:5.1f} s", flush=True)
            stats["lags"] = []
    except KeyboardInterrupt:
        client.loop_stop()
        producer.flush()
