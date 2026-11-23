"""Simulated factory machines: healthy readings for each family."""
import random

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


def healthy_reading(family):
    """One reading (one second) from a healthy machine of this family."""
    reading = {}
    for sensor, (normal, wobble) in SENSORS[family].items():
        reading[sensor] = round(random.gauss(normal, wobble), 3)
    return reading


if __name__ == "__main__":
    for family in SENSORS:
        print(family, "->", healthy_reading(family))