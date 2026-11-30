"""Phase 1: your laptop as the plant's edge gateway -> AWS IoT Core (MQTT over TLS, X.509 certificate).
Run:  $env:AWS_PROFILE="pdm";  python -m aws_live.gateway --machines 12 --minutes 20
"""
import argparse
import json
import queue
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from aws_live.common import iot_tls_context, session
from edge.greengrass.buffer import DiskBuffer, SeqCounter
from edge.greengrass.collector import make_envelope
from edge.simulator.machines import build_fleet

STATE = "data/aws_edge"


class IotCoreUplink:
    def __init__(self, ctx, endpoint, client_id):
        self.acks = queue.Queue()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        self.client.tls_set_context(ctx)
        self.client.on_publish = lambda c, u, mid, rc, props: self.acks.put(mid)
        self.client.reconnect_delay_set(1, 30)
        self.client.connect_async(endpoint, 8883, keepalive=30)
        self.client.loop_start()
        self.sent = 0

    @property
    def is_up(self):
        return self.client.is_connected()

    def send(self, env):
        if not self.client.is_connected():
            raise ConnectionError("uplink down")
        topic = f"pdm/{env['plant_id']}/{env['equipment_id']}/raw"
        info = self.client.publish(topic, json.dumps(env), qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"publish failed rc={info.rc}")
        self.sent += 1


def main(n_machines, minutes):
    sess = session()
    ctx, endpoint = iot_tls_context("pdm/iot/gateway", sess)
    allm = build_fleet(bands=True)
    per = max(1, min(6, n_machines // 6))
    fleet = [m for fam in dict.fromkeys(x.family for x in allm) for m in [y for y in allm if y.family == fam][:per]]
    for m in fleet:
        m.clock = datetime.now(timezone.utc)
    up = IotCoreUplink(ctx, endpoint, "pdm-gateway-laptop")
    buf, seq = DiskBuffer(up, f"{STATE}/buffer.jsonl"), SeqCounter(f"{STATE}/seq.json")
    for _ in range(20):
        if up.is_up:
            break
        time.sleep(0.5)
    print(f"gateway: {len(fleet)} machines -> {endpoint} ({'connected' if up.is_up else 'NOT connected yet, buffering'})")
    end, tick, last = time.monotonic() + minutes * 60, time.monotonic(), 0
    while time.monotonic() < end:
        envs = [dict(make_envelope(m, m.step(1.0), seq.take(m.equipment_id)), schema_version="raw.v2") for m in fleet]
        buf.publish(envs)
        seq.save()
        if time.monotonic() - last >= 10:
            last = time.monotonic()
            print(f"  {datetime.now():%H:%M:%S} sent {up.sent:,} | buffered on disk {buf.backlog():,} | "
                  f"link {'UP' if up.is_up else 'DOWN'}")
        tick += 1
        time.sleep(max(0, tick - time.monotonic()))
    up.client.loop_stop()
    print(f"done: {up.sent:,} messages sent to IoT Core, {buf.backlog():,} still on disk")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--machines", type=int, default=12)
    ap.add_argument("--minutes", type=float, default=30)
    a = ap.parse_args()
    main(a.machines, a.minutes)
