"""Lesson 2.4: a REAL uplink. Same interface as the fake Uplink from 2.2 (is_up + send),
so DiskBuffer works with it unchanged.

Topic design: pdm/<plant>/<family>/<equipment_id>/raw
  -> the cloud can subscribe to one plant, one family, or everything (pdm/+/+/+/raw).
"""
import paho.mqtt.client as mqtt

QOS = 1                      # 1 = "at least once": the broker must confirm (PUBACK) every message


def topic_for(env):
    return f"pdm/{env['plant_id']}/{env['equipment_type']}/{env['equipment_id']}/raw"


class MqttUplink:
    def __init__(self, host="localhost", port=1883, client_id="edge-chennai-01"):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)   # keep retrying while the broker is down
        self.client.connect_async(host, port, keepalive=10)
        self.client.loop_start()                                    # a background thread handles the network

    @property
    def is_up(self):
        return self.client.is_connected()

    def send(self, envelope):
        import json
        if not self.is_up:                      # don't let paho queue it in RAM: our DISK buffer keeps it
            raise ConnectionError("broker not connected")
        info = self.client.publish(topic_for(envelope), json.dumps(envelope), qos=QOS)
        try:
            info.wait_for_publish(timeout=2)    # wait for the broker's PUBACK
        except (RuntimeError, ValueError):
            pass
        if not info.is_published():
            raise ConnectionError("no PUBACK from broker")

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()
