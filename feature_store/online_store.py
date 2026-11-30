"""Lesson 3.7: the ONLINE feature store (Redis).

Why: the API must answer "how is pump_007 now?" in milliseconds. Reading Delta files takes seconds.
So Gold also pushes each new minute into Redis (in memory, key-value):
  latest:<equipment_id>   hash  -> the newest minute's features          (AutoEncoder input)
  seq:<equipment_id>      sorted set, score = minute (epoch seconds)     (LSTM input: last 60 minutes)

Idempotent (Rule 7): writing the same minute twice replaces it (remove that score, add again),
so a retried batch never creates two copies of one minute. Only the newest SEQ_LEN minutes are kept.
"""
import json
import os

import redis

SEQ_LEN = 60


def connect():
    return redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, decode_responses=True)


def push_minute(r, row):
    """row = one Gold row as a dict: equipment_id, window_start (datetime), n_rows, features (dict)."""
    eq = row["equipment_id"]
    score = int(row["window_start"].timestamp())
    record = {"window_start": row["window_start"].isoformat(), "n_rows": row["n_rows"], **row["features"]}
    pipe = r.pipeline()                                       # all-or-nothing, one round trip
    pipe.zremrangebyscore(f"seq:{eq}", score, score)          # same minute again? remove the old copy
    pipe.zadd(f"seq:{eq}", {json.dumps(record, sort_keys=True): score})
    pipe.zremrangebyrank(f"seq:{eq}", 0, -(SEQ_LEN + 1))      # keep only the newest 60 minutes
    pipe.execute()
    newest = r.zrange(f"seq:{eq}", -1, -1)
    if newest and json.loads(newest[0])["window_start"] == record["window_start"]:
        r.hset(f"latest:{eq}", mapping={k: json.dumps(v) for k, v in record.items()})


def get_latest(r, eq):
    return {k: json.loads(v) for k, v in r.hgetall(f"latest:{eq}").items()}


def get_sequence(r, eq):
    """Last <= 60 minutes for one machine, OLDEST first (the order an LSTM reads)."""
    return [json.loads(x) for x in r.zrange(f"seq:{eq}", 0, -1)]


def push_gold_rows(rows):
    r = connect()
    for row in rows:
        push_minute(r, row)
