"""Lesson 7.6: operating REGIME. A stopped or idling machine is not "healthy" and not "sick": it is OFF.
If the anomaly model learns on running data only, every stop looks like an anomaly; if it learns on
everything, a real failure can hide among the idle minutes. So: train and score only RUNNING minutes,
and send a 'not running' status instead of a score (experiment X10).
Running = rpm above 5% of rated, or (no rpm sensor) motor current above 5% of normal.
"""
from edge.simulator.machines import SENSORS

RUNNING_SHARE = 0.05


def running_mask(df, family):
    normals = {ch: n for ch, (n, w) in SENSORS[family].items()}
    if "rpm" in normals:
        return df["rpm_mean"] > RUNNING_SHARE * normals["rpm"]
    return df["motor_current_mean"] > RUNNING_SHARE * normals["motor_current"]
