"""Lesson 2.2: what the edge does with envelopes when the internet is down.

Three strategies we compare (experiment X25):
  NoBuffer      - send it; if the link is down, the envelope is gone.
  MemoryBuffer  - keep unsent envelopes in RAM; send them when the link is back.
                  Survives an outage, but NOT a reboot (RAM is wiped).
  DiskBuffer    - append unsent envelopes to a JSONL file on disk; send them when the link is back.
                  Survives an outage AND a reboot.
"""
import json
import os
from collections import deque


class Uplink:
    """A fake internet connection to the cloud. We switch it off to simulate an outage."""

    def __init__(self):
        self.is_up = True
        self.received = []                     # what the cloud actually got

    def send(self, envelope):
        if not self.is_up:
            raise ConnectionError("uplink down")
        self.received.append(envelope)


class NoBuffer:
    def __init__(self, uplink):
        self.uplink = uplink
        self.dropped = 0

    def publish(self, envelopes):
        for env in envelopes:
            try:
                self.uplink.send(env)
            except ConnectionError:
                self.dropped += 1             # nowhere to keep it -> lost forever

    def backlog(self):
        return 0


class MemoryBuffer:
    def __init__(self, uplink, max_items=None):
        self.uplink = uplink
        self.queue = deque(maxlen=max_items)   # a full queue silently drops the OLDEST item

    def publish(self, envelopes):
        self.queue.extend(envelopes)          # new ones go to the back of the line
        while self.queue:
            try:
                self.uplink.send(self.queue[0])   # oldest first -> keeps order per machine
            except ConnectionError:
                return                        # link down: keep everything, try next tick
            self.queue.popleft()

    def backlog(self):
        return len(self.queue)


class DiskBuffer:
    def __init__(self, uplink, path):
        self.uplink = uplink
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "a").close()               # create the file if it is not there yet

    def publish(self, envelopes):
        with open(self.path, "a") as f:       # 1) write to disk FIRST ...
            for env in envelopes:
                f.write(json.dumps(env) + "\n")
            f.flush()
            os.fsync(f.fileno())              #    ... and force it onto the disk (survives power loss)
        if not self.uplink.is_up:
            return                            # link down: it is safe on disk, try next tick
        with open(self.path) as f:            # 2) link up: send everything on disk, oldest first
            lines = f.readlines()
        sent = 0
        for line in lines:
            try:
                self.uplink.send(json.loads(line))
            except ConnectionError:
                break
            sent += 1
        with open(self.path, "w") as f:       # 3) keep only what was not sent
            f.writelines(lines[sent:])

    def backlog(self):
        with open(self.path) as f:
            return sum(1 for _ in f)


class SeqCounter:
    """Per-machine message counter. path=None -> kept in RAM only (starts again at 0 after a reboot)."""

    def __init__(self, path=None):
        self.path = path
        self.next = {}
        if path and os.path.exists(path):
            with open(path) as f:
                self.next = json.load(f)       # carry on from where we stopped before the reboot

    def take(self, equipment_id):
        n = self.next.get(equipment_id, 0)
        self.next[equipment_id] = n + 1
        return n

    def save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.next, f)
        os.replace(tmp, self.path)             # atomic swap: never a half-written file
