"""Lesson 1.4 check: does the simulator follow the raw data contract?
Run:  python -m scripts.check_contract
"""
from edge.simulator.machines import SENSORS, build_fleet
from schemas.raw_contract import FAMILY_CHANNELS, check_reading

print("1) Simulator families send exactly the contract's channels:")
for family, sensors in SENSORS.items():
    print(f"   {family:20s} {set(sensors) == set(FAMILY_CHANNELS[family])}")

fleet = build_fleet()
problems, n = 0, 0
for _ in range(60):                               # 60 seconds x 36 machines = 2160 readings
    for m in fleet:
        problems += len(check_reading(m.family, m.step(dt=1.0)))
        n += 1
print(f"2) {n} simulated readings -> {problems} problems")

print("3) Broken readings are caught:")
print("  ", check_reading("pump", {"temperature": 999.0, "vibration": 2.0, "pressure": 4.0,
                                   "motor_current": 12.0, "rpm": 1450.0}))
print("  ", check_reading("pump", {"temperature": 55.0, "vibration": 2.0, "pressure": 4.0,
                                   "motor_current": 12.0}))
print("  ", check_reading("toaster", {"temperature": 55.0}))
