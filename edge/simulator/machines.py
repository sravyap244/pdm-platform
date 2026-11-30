"""Simulated factory machines: healthy -> degrading -> failed -> repaired (+ SAP work orders)."""
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

# For each family: sensor -> (normal value, how much it wobbles)
SENSORS = {
    "conveyor": {
        "temperature": (40, 0.4), "motor_current": (8, 0.15),
        "load": (60, 2.0), "belt_speed": (1.5, 0.01),
    },
    "robotic_welding_arm": {
        "temperature": (45, 0.5), "vibration": (1.5, 0.15),
        "pressure": (2.5, 0.03), "motor_current": (20, 0.6), "rpm": (900, 5),
    },
    "pump": {
        "temperature": (55, 0.4), "vibration": (2.0, 0.15),
        "pressure": (4.0, 0.04), "motor_current": (12, 0.2), "rpm": (1450, 4),
    },
    "cnc_machine": {
        "temperature": (35, 0.4), "vibration": (1.2, 0.12), "pressure": (6.0, 0.05),
        "motor_current": (15, 0.5), "rpm": (3000, 10), "load": (45, 3.0),
    },
    "press_machine": {
        "temperature": (50, 0.5), "vibration": (3.0, 0.3),
        "pressure": (180, 2.0), "motor_current": (40, 1.0),
    },
    "motor": {
        "temperature": (60, 0.4), "vibration": (1.8, 0.12),
        "motor_current": (25, 0.4), "rpm": (1480, 3), "load": (70, 2.0),
    },
}

# How each family can fail (its failure modes)
FAILURE_MODES = {
    "conveyor": ["belt_slip", "motor_overload"],
    "robotic_welding_arm": ["joint_wear", "gas_leak"],
    "pump": ["bearing_wear", "seal_leak", "overheating"],
    "cnc_machine": ["tool_wear", "spindle_bearing"],
    "press_machine": ["hydraulic_leak", "die_loose"],
    "motor": ["bearing_wear", "winding_overheat"],
}


# What the technician writes in SAP when closing a breakdown order (F* = real failure)
CLOSE_CODES = {
    "bearing_wear": "F01", "seal_leak": "F02", "overheating": "F03", "belt_slip": "F04",
    "motor_overload": "F05", "joint_wear": "F06", "gas_leak": "F07", "tool_wear": "F08",
    "spindle_bearing": "F09", "hydraulic_leak": "F10", "die_loose": "F11", "winding_overheat": "F12",
}


def apply_fault(r, mode, s, rng):
    """Change a healthy reading r to show failure mode `mode` at severity s (0..1)."""
    s2 = s * s                                    # slow at first, fast near the end
    if mode in ("bearing_wear", "spindle_bearing", "joint_wear", "die_loose"):
        r["vibration"] *= 1 + 1.5 * s2           # more shaking
        if rng.random() < 0.02 + 0.25 * s2:      # sudden knocks (spikes)
            r["vibration"] += rng.uniform(2, 6) * s
        r["temperature"] += 6 * s2               # friction heat
    elif mode in ("overheating", "winding_overheat", "motor_overload"):
        r["temperature"] += 15 * s               # slowly getting hotter
        r["motor_current"] *= 1 + 0.25 * s2      # working harder
        if "load" in r:
            r["load"] *= 1 + 0.3 * s2
    elif mode in ("seal_leak", "gas_leak", "hydraulic_leak"):
        r["pressure"] *= 1 - 0.25 * s2           # pressure drops
        r["pressure"] += rng.gauss(0, 0.06 * r["pressure"] * s)  # and jumps around
    elif mode == "tool_wear":
        r["load"] *= 1 + 0.5 * s2                # blunt tool needs more force
        r["load"] += rng.gauss(0, 8 * s)
        r["vibration"] *= 1 + 0.8 * s2
    elif mode == "belt_slip":
        r["belt_speed"] *= 1 - 0.15 * s2         # belt slows and slips
        r["belt_speed"] += rng.gauss(0, 0.08 * s)
        r["motor_current"] += rng.gauss(0, 1.2 * s)
    return r


# Lesson 7.3: vibration BANDS (raw.v2). The edge samples the accelerometer at kHz and sends, every second,
# the vibration amplitude at 1x and 2x the shaft speed. 1x rises with imbalance, 2x with LOOSENESS /
# misalignment; bearing damage is broadband (overall vibration + kurtosis) and barely moves the bands.
# So the bands help tell "what kind of fault" apart, which 1 Hz overall vibration cannot.
BAND_SHARE = {"vib_1x": 0.6, "vib_2x": 0.2}           # healthy share of the overall vibration level
BAND_FAULT = {                                        # multiplier at severity s: 1 + k * s^2
    "die_loose": {"vib_1x": 0.5, "vib_2x": 3.0}, "joint_wear": {"vib_1x": 0.5, "vib_2x": 3.0},
    "bearing_wear": {"vib_1x": 0.2, "vib_2x": 0.2}, "spindle_bearing": {"vib_1x": 0.2, "vib_2x": 0.2},
    "tool_wear": {"vib_1x": 0.5, "vib_2x": 0.3},
}


def vibration_bands(normal_vib, mode, s, rng):
    """One second of edge-computed bands for a machine whose healthy vibration level is normal_vib."""
    out = {}
    for band, share in BAND_SHARE.items():
        k = BAND_FAULT.get(mode, {}).get(band, 0.0)
        out[band] = share * normal_vib * (1 + k * s * s) + rng.gauss(0, 0.05 * share * normal_vib)
    return out


class Machine:
    """One real machine: its own normal, gets sick, fails, is repaired, and logs SAP work orders."""

    def __init__(self, equipment_id, family, plant_id, seed,
                 start=datetime(2026, 1, 1, tzinfo=timezone.utc), time_scale=1.0, planned_maintenance=0.0,
                 bands=False):
        """time_scale: 1 = fast demo lifetimes (hours); 24 = realistic (healthy 2-6 days, degrading 2-5 days).
        planned_maintenance: chance that a technician replaces the part DURING degradation, before it breaks
        (a PM02 order). Those episodes are CENSORED: we never learn when the machine would have failed (5.3).
        bands: also send vib_1x / vib_2x (a raw.v2 edge box, Lesson 7.3).
        All default to the original behaviour, so every earlier lesson's numbers stay the same."""
        self.bands = bands and "vibration" in SENSORS[family]
        self.band_rng = random.Random(seed + 20_000)
        self.time_scale = time_scale
        self.pm_prob = planned_maintenance
        self.pm_rng = random.Random(seed + 10_000)   # separate dice, so the main random stream is unchanged
        self.pm_at = None
        self.equipment_id = equipment_id
        self.family = family
        self.plant_id = plant_id
        self.rng = random.Random(seed)
        self.offset = {
            sensor: self.rng.gauss(0, 0.04) * normal
            for sensor, (normal, wobble) in SENSORS[family].items()
        }
        self.clock = start                        # this machine's own clock (UTC)
        self.phase = "healthy"                    # healthy -> degrading -> failed -> healthy
        self.mode = None
        self.seconds_left = self.rng.uniform(2, 6) * 3600 * self.time_scale
        self.degrade_total = 1.0
        self.failure_ts = None
        self.work_orders = []                     # what the maintenance team writes in SAP

    @property
    def severity(self):
        """0 = healthy ... 1 = about to fail."""
        if self.phase != "degrading":
            return 0.0
        return 1 - self.seconds_left / self.degrade_total

    def _close_work_order(self):
        """The technician repaired the machine: write the SAP breakdown order (PM01)."""
        code = CLOSE_CODES[self.mode]
        if self.rng.random() < 0.10:              # messy reality: vague code ("adjusted")
            code = "ADJ"
        order = {
            "wo_id": f"WO-{self.equipment_id}-{len(self.work_orders) + 1:04d}",
            "equipment_id": self.equipment_id,
            "plant_id": self.plant_id,
            "order_type": "PM01",                 # PM01 = breakdown (corrective) order
            "malfunction_start": self.failure_ts.isoformat(),
            "completed_ts": self.clock.isoformat(),
            "close_code": code,
            "root_cause": self.mode.replace("_", " "),
        }
        self.work_orders.append(order)
        if self.rng.random() < 0.05:              # messy reality: a second ticket for the SAME failure
            dup = dict(order, wo_id=order["wo_id"] + "-DUP",
                       malfunction_start=(self.failure_ts + timedelta(hours=2)).isoformat())
            self.work_orders.append(dup)

    def _planned_maintenance(self):
        """A technician replaced the worn part BEFORE it broke: PM02 order, machine healthy again."""
        self.work_orders.append({
            "wo_id": f"WO-{self.equipment_id}-{len(self.work_orders) + 1:04d}",
            "equipment_id": self.equipment_id,
            "plant_id": self.plant_id,
            "order_type": "PM02",                 # PM02 = preventive (planned) order
            "malfunction_start": self.clock.isoformat(),
            "completed_ts": self.clock.isoformat(),
            "close_code": "PM-OK",
            "root_cause": f"planned maintenance (found {self.mode.replace('_', ' ')})",
        })
        self.phase, self.mode, self.pm_at = "healthy", None, None
        self.seconds_left = self.rng.uniform(2, 6) * 3600 * self.time_scale

    def step(self, dt=1.0):
        """Move time forward dt seconds and return one reading."""
        self.clock += timedelta(seconds=dt)
        self.seconds_left -= dt
        if self.seconds_left <= 0:
            if self.phase == "healthy":           # a fault starts
                self.phase = "degrading"
                self.mode = self.rng.choice(FAILURE_MODES[self.family])
                self.degrade_total = self.seconds_left = self.rng.uniform(2, 5) * 3600 * self.time_scale
                if self.pm_prob and self.pm_rng.random() < self.pm_prob:
                    self.pm_at = self.degrade_total * self.pm_rng.uniform(0.3, 0.8)
            elif self.phase == "degrading":       # it breaks
                self.phase = "failed"
                self.failure_ts = self.clock
                self.seconds_left = self.rng.uniform(20, 60) * 60   # repair takes 20-60 min
            elif self.phase == "failed":          # repaired: SAP order closed, back to healthy
                self._close_work_order()
                self.phase, self.mode = "healthy", None
                self.seconds_left = self.rng.uniform(2, 6) * 3600 * self.time_scale

        if self.phase == "degrading" and self.pm_at is not None and \
                self.degrade_total - self.seconds_left >= self.pm_at:
            self._planned_maintenance()

        if self.phase == "failed":                # stopped machine: cold and still
            out = {sensor: 0.0 for sensor in SENSORS[self.family]} | {"temperature": 28.0}
            return out | ({"vib_1x": 0.0, "vib_2x": 0.0} if self.bands else {})

        r = {}
        for sensor, (normal, wobble) in SENSORS[self.family].items():
            r[sensor] = normal + self.offset[sensor] + self.rng.gauss(0, wobble)
        if self.phase == "degrading":
            r = apply_fault(r, self.mode, self.severity, self.rng)
        if self.bands:
            normal_vib = SENSORS[self.family]["vibration"][0] + self.offset["vibration"]
            r |= vibration_bands(normal_vib, self.mode, self.severity, self.band_rng)
        return {sensor: round(max(v, 0.0), 3) for sensor, v in r.items()}


def build_fleet(plants=("chennai", "shimla"), per_family=3, **machine_options):
    """Create the whole factory: every plant gets every family.
    machine_options (time_scale, planned_maintenance) are passed to every Machine (Lesson 5)."""
    fleet = []
    number = 0
    for plant in plants:
        for family in SENSORS:
            for _ in range(per_family):
                number += 1
                equipment_id = f"{family}_{number:03d}"
                fleet.append(Machine(equipment_id, family, plant, seed=number, **machine_options))
    return fleet


if __name__ == "__main__":
    fleet = build_fleet()
    print("machines in the factory:", len(fleet))

    # Fast-forward the WHOLE factory through 2 days (1 reading per minute to keep it quick)
    for minute in range(2 * 24 * 60):
        for m in fleet:
            m.step(dt=60)

    orders = [o for m in fleet for o in m.work_orders]
    print("SAP work orders written in 2 days:", len(orders))
    for o in orders[:3]:
        print(o)

    # Save them like the SAP export (one JSON per line)
    out = Path("data/sap/work_orders.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(o) + "\n" for o in orders))
    print("saved to", out)
