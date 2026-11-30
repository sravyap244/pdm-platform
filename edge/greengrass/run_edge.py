"""Lesson 2.4: the full edge box. Collector (2.1) + seq (2.2) + disk buffer (2.2) + MQTT uplink (2.4).

Run:  python -m edge.greengrass.run_edge 60      (60 seconds)
"""
import sys
import time
from datetime import datetime, timezone

from edge.greengrass.buffer import DiskBuffer, SeqCounter
from edge.greengrass.collector import make_envelope
from edge.greengrass.mqtt_uplink import MqttUplink
from edge.simulator.machines import build_fleet

STATE = "data/edge"


def main(seconds):
    fleet = build_fleet()
    for m in fleet:
        m.clock = datetime.now(timezone.utc)
    uplink = MqttUplink()
    buf = DiskBuffer(uplink, f"{STATE}/buffer.jsonl")
    seq = SeqCounter(f"{STATE}/seq.json")
    time.sleep(1)                                         # give MQTT a moment to connect
    next_tick = time.monotonic()
    for t in range(seconds):
        batch = [make_envelope(m, m.step(dt=1.0), seq=seq.take(m.equipment_id)) for m in fleet]
        seq.save()
        buf.publish(batch)
        print(f"t={t:3d}s | link {'UP  ' if uplink.is_up else 'DOWN'} | waiting on disk: {buf.backlog()}",
              flush=True)
        next_tick += 1.0
        time.sleep(max(0.0, next_tick - time.monotonic()))
    uplink.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
