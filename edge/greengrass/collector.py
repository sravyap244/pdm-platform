"""Edge collector: wrap each sensor reading in an envelope before it leaves the machine."""
import json
import uuid

SCHEMA_VERSION = "raw.v1"

# Where each family sits in the plant (shop = workshop area)
SHOP = {
    "conveyor": "logistics", "press_machine": "stamping", "robotic_welding_arm": "body",
    "cnc_machine": "machining", "pump": "utilities", "motor": "utilities",
}


def make_envelope(machine, reading, seq=None):
    """One reading -> one envelope: WHO sent it, WHEN, in WHICH format, plus the reading itself.
    seq = this machine's message counter (0, 1, 2, ...), so the cloud can spot gaps and order (Lesson 2.2)."""
    return {
        "schema_version": SCHEMA_VERSION,                 # which envelope format this is
        "event_id": str(uuid.uuid4()),                    # a unique id for this one message
        "plant_id": machine.plant_id,                     # where: plant
        "shop_id": SHOP[machine.family],                  #        workshop
        "line_id": f"line_{int(machine.equipment_id[-3:]) % 3 + 1}",   # production line
        "equipment_id": machine.equipment_id,             # which machine
        "equipment_type": machine.family,                 # which family (tells the cloud which contract)
        "ts_device": machine.clock.isoformat(timespec="milliseconds"),  # when it was measured (UTC)
        "seq": seq,                                       # per-machine counter: gaps = lost, repeats = duplicates
        "payload": json.dumps(reading),                   # the reading itself, as text
    }
