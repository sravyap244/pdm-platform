"""Lesson 4.6 demo: an edge box is upgraded to raw.v2 while the others still send raw.v1.

Checks, without Spark:
  1) v1 messages still pass the contract (old boxes keep working)
  2) v2 messages with vib_1x/vib_2x pass (new boxes work)
  3) a v1 message that sends vib_1x is flagged "unexpected" (a box claiming the wrong version)
  4) a conveyor sending vib_1x under v2 is flagged (bands exist only for vibration families)
  5) an unknown version is rejected as a whole (the cloud must be upgraded BEFORE the edge)
"""
from schemas.raw_contract import check_reading

pump = {"temperature": 55.0, "vibration": 2.0, "pressure": 4.0, "motor_current": 12.0, "rpm": 1450.0}
conveyor = {"temperature": 40.0, "motor_current": 8.0, "load": 60.0, "belt_speed": 1.5}
cases = [
    ("1) old box, raw.v1", "pump", pump, "raw.v1"),
    ("2) new box, raw.v2 + bands", "pump", {**pump, "vib_1x": 1.1, "vib_2x": 0.4}, "raw.v2"),
    ("3) bands but says raw.v1", "pump", {**pump, "vib_1x": 1.1}, "raw.v1"),
    ("4) conveyor with bands, v2", "conveyor", {**conveyor, "vib_1x": 0.3}, "raw.v2"),
    ("5) version from the future", "pump", pump, "raw.v3"),
]
for name, fam, reading, ver in cases:
    print(f"{name:30s} -> {check_reading(fam, reading, ver) or 'OK'}")
