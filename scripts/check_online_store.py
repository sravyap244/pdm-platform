"""Lesson 3.7 check: what does the API see for pump_007 right now?"""
from feature_store.online_store import connect, get_latest, get_sequence

r = connect()
latest = get_latest(r, "pump_007")
seq = get_sequence(r, "pump_007")
print("latest minute:", latest.get("window_start"), "| temp_mean", latest.get("temperature_mean"))
print("sequence length:", len(seq), "| oldest", seq[0]["window_start"] if seq else None,
      "| newest", seq[-1]["window_start"] if seq else None)
