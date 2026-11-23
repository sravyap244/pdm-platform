"""Show what one reading looks like once it's wrapped in an envelope."""
import json

from edge.greengrass.collector import make_envelope
from edge.simulator.machines import build_fleet

fleet = build_fleet()
pump = next(m for m in fleet if m.equipment_id == "pump_007")
reading = pump.step(dt=1.0)
envelope = make_envelope(pump, reading)

print(json.dumps(envelope, indent=2))
size = len(json.dumps(envelope).encode())
print("size of one envelope:", size, "bytes")
print("per day for 36 machines at 1 Hz:", round(size * 36 * 86_400 / 1e9, 2), "GB")
