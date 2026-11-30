"""Raw data contract: what each machine family is allowed to send, in which units, within which limits.

Lesson 1.4: channels, units, physical limits, per-family channel lists.
Lesson 4.6: VERSIONS. The envelope's schema_version says which contract a message follows.
  raw.v1  the original channels
  raw.v2  adds OPTIONAL edge-computed vibration bands vib_1x / vib_2x (the 1 Hz FFT fix, used in 7.3)
Rules for evolving it (so old and new edge boxes can talk to the same cloud at the same time):
  - only ADD channels, and new ones are OPTIONAL (an old v1 box simply doesn't send them)
  - never rename, re-unit or remove a channel inside the same major version (that needs a new topic)
"""

# Every sensor channel used anywhere in the factory: unit + the PHYSICAL limits of the sensor.
# Outside these limits = the sensor itself is faulty (not a sick machine).
CHANNELS = {
    "temperature":   {"unit": "degC", "min": -20.0, "max": 200.0},
    "vibration":     {"unit": "mm/s", "min": 0.0,   "max": 60.0},
    "pressure":      {"unit": "bar",  "min": 0.0,   "max": 350.0},
    "motor_current": {"unit": "A",    "min": 0.0,   "max": 600.0},
    "rpm":           {"unit": "rpm",  "min": 0.0,   "max": 6000.0},
    "load":          {"unit": "%",    "min": 0.0,   "max": 150.0},
    "belt_speed":    {"unit": "m/s",  "min": 0.0,   "max": 3.0},
    # raw.v2 (optional): vibration amplitude at 1x and 2x running speed, computed on the edge
    "vib_1x":        {"unit": "mm/s", "min": 0.0,   "max": 60.0},
    "vib_2x":        {"unit": "mm/s", "min": 0.0,   "max": 60.0},
}

# Which channels each family MUST send (agreed with the plant's sensor list)
FAMILY_CHANNELS = {
    "conveyor":            ("temperature", "motor_current", "load", "belt_speed"),
    "robotic_welding_arm": ("temperature", "vibration", "pressure", "motor_current", "rpm"),
    "pump":                ("temperature", "vibration", "pressure", "motor_current", "rpm"),
    "cnc_machine":         ("temperature", "vibration", "pressure", "motor_current", "rpm", "load"),
    "press_machine":       ("temperature", "vibration", "pressure", "motor_current"),
    "motor":               ("temperature", "vibration", "motor_current", "rpm", "load"),
}

# Which channels each family MAY send, per contract version (Lesson 4.6)
VIBRATION_FAMILIES = tuple(f for f, chans in FAMILY_CHANNELS.items() if "vibration" in chans)
OPTIONAL_CHANNELS = {
    "raw.v1": {f: () for f in FAMILY_CHANNELS},
    "raw.v2": {f: (("vib_1x", "vib_2x") if f in VIBRATION_FAMILIES else ()) for f in FAMILY_CHANNELS},
}
SUPPORTED_VERSIONS = tuple(OPTIONAL_CHANNELS)


def check_reading(family, reading, schema_version="raw.v1"):
    """Return a list of problems with one reading. Empty list = the reading follows the contract."""
    if schema_version not in OPTIONAL_CHANNELS:
        return [f"unknown_version:{schema_version}"]
    if family not in FAMILY_CHANNELS:
        return [f"unknown_family:{family}"]
    problems = []
    required = set(FAMILY_CHANNELS[family])
    allowed = required | set(OPTIONAL_CHANNELS[schema_version][family])
    for channel in sorted(required - set(reading)):
        problems.append(f"missing:{channel}")
    for channel in sorted(set(reading) - allowed):
        problems.append(f"unexpected:{channel}")
    for channel, value in reading.items():
        limits = CHANNELS.get(channel)
        if limits and value is not None and not (limits["min"] <= value <= limits["max"]):
            problems.append(f"out_of_range:{channel}={value}")
    return problems
