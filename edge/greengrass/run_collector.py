"""Run the edge collector: every second, read every machine and wrap each reading in an envelope."""
import sys
import time
from datetime import datetime, timezone

from edge.greengrass.collector import make_envelope
from edge.simulator.machines import build_fleet

PLC_READ_DELAY = 0.05          # pretend each round of PLC reads takes 50 ms (real reads take time)


def collect(fleet, seconds, mode="steady"):
    """Collect for `seconds` ticks. mode='naive' sleeps 1 s after the work; 'steady' keeps a fixed beat."""
    for m in fleet:                                   # live mode: machine clocks = real time now
        m.clock = datetime.now(timezone.utc)
    envelopes = []
    start = time.monotonic()
    next_tick = start
    for tick in range(seconds):
        time.sleep(PLC_READ_DELAY)                    # the time it takes to read all the PLCs
        for m in fleet:
            envelopes.append(make_envelope(m, m.step(dt=1.0)))
        if mode == "naive":
            time.sleep(1.0)                           # "wait one second" AFTER the work
        else:
            next_tick += 1.0                          # the next beat is exactly 1 s after the last beat
            time.sleep(max(0.0, next_tick - time.monotonic()))
    elapsed = time.monotonic() - start
    return envelopes, elapsed


if __name__ == "__main__":
    fleet = build_fleet()
    mode = sys.argv[1] if len(sys.argv) > 1 else "steady"
    envelopes, elapsed = collect(fleet, seconds=10, mode=mode)
    print(f"mode={mode} | ticks=10 | envelopes={len(envelopes)} | took {elapsed:.2f} s "
          f"(drift {elapsed - 10:+.2f} s)")
    print("first:", envelopes[0]["equipment_id"], envelopes[0]["ts_device"])
    print("last: ", envelopes[-1]["equipment_id"], envelopes[-1]["ts_device"])
