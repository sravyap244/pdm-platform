"""Lesson 11.2: the RULE ENGINE. Reads alerts/rules.yaml and turns each scored minute into 0..n alerts.

Why rules outside the model: the model says "score 2.3" or "p10 = 30 h". WHAT to do about it (stop the line?
plan a repair? just watch?) is a plant decision that changes more often than the model and must be readable
by the maintenance lead. So it lives in YAML, reviewed by pull request, and the model never sees it.

What the engine adds on top of the numbers:
  persistence  an anomaly must last 3 scored minutes (anomaly_streak) before it can alert (9.1)
  suppression  idle, planned maintenance, mostly-imputed inputs -> no alert (a data alert instead)
  dedup        one open alert per machine + rule; repeats within 6 h update it (count, last_seen, max score)
  escalation   MEDIUM -> HIGH on the same machine opens a new alert; going down never does
  cooldown     after a technician answers "no fault found", that rule is quiet on that machine for 24 h
  hold         after "confirmed" (a work order is open), the machine gets no new alert of the same or lower
               severity until the work order is closed ("repaired"), at most 7 days: the planner already
               knows; only an escalation (HIGH -> CRITICAL) gets through. Releasing on repair matters: a hold of
               a fixed 7 days hid the start of the NEXT degradation after a repair (13.4)
The "when" expressions are checked when the file is loaded: only comparisons, and/or/not, numbers and the
known names below are allowed, so a typo or an injected function call fails at start-up, not at 3 a.m.
"""
import ast
import itertools
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

NAMES = {"machine_state", "in_planned_maintenance", "imputed_share", "rul_p10", "rul_p50", "anomaly_score",
         "anomaly_streak", "None", "True", "False"}
ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Compare, ast.Name, ast.Load,
           ast.Constant, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Is, ast.IsNot)
RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
_ids = itertools.count(1)


def compile_when(expr):
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED):
            raise ValueError(f"rule '{expr}': {type(node).__name__} is not allowed")
        if isinstance(node, ast.Name) and node.id not in NAMES:
            raise ValueError(f"rule '{expr}': unknown name '{node.id}'")
    return compile(tree, "<rule>", "eval")


@dataclass
class Alert:
    alert_id: str
    equipment_id: str
    family: str
    rule_id: str
    severity: str
    action: str
    prediction_time: datetime
    last_seen: datetime
    anomaly_score: float = None
    rul_p10: float = None
    model_versions: dict = field(default_factory=dict)
    count: int = 1
    status: str = "OPEN"                     # OPEN -> ACKED -> CLOSED
    work_order_id: str = None
    feedback: str = None

    def to_dict(self):
        d = asdict(self)
        d["prediction_time"], d["last_seen"] = self.prediction_time.isoformat(), self.last_seen.isoformat()
        return d


class RuleEngine:
    def __init__(self, path=None):
        path = path or os.environ.get("PDM_RULES", "alerts/rules.yaml")       # a candidate rules file can be replayed
        cfg = yaml.safe_load(Path(path).read_text())
        self.version = cfg["version"]
        self.suppress = [compile_when(s["when"]) for s in cfg["suppress"]]
        self.rules = [{**r, "code": compile_when(r["when"])} for r in cfg["rules"]]
        self.dedup = timedelta(hours=cfg["dedup"]["window_hours"])
        self.cooldown = timedelta(hours=cfg["cooldown_after_false_alarm_hours"])
        self.hold = timedelta(hours=cfg.get("confirmed_hold_hours", 0))
        self.routing = cfg["routing"]
        self.streak, self.open, self.quiet_until, self.alerts, self.held = {}, {}, {}, {}, {}
        self.stats = {"evaluated": 0, "suppressed": 0, "new": 0, "deduplicated": 0, "cooled_down": 0,
                      "held_by_work_order": 0}

    def evaluate(self, ev):
        """ev: equipment_id, family, ts (datetime), anomaly_score, rul_p10, rul_p50, imputed_share,
        machine_state, in_planned_maintenance, model_versions. Returns the list of NEW alerts."""
        self.stats["evaluated"] += 1
        eq, ts = ev["equipment_id"], ev["ts"]
        above = (ev.get("anomaly_score") or 0) > 1.0
        self.streak[eq] = self.streak.get(eq, 0) + 1 if above else 0
        ctx = {"machine_state": ev.get("machine_state", "running"), "anomaly_streak": self.streak[eq],
               "in_planned_maintenance": ev.get("in_planned_maintenance", False),
               "imputed_share": ev.get("imputed_share", 0.0), "anomaly_score": ev.get("anomaly_score") or 0.0,
               "rul_p10": ev.get("rul_p10"), "rul_p50": ev.get("rul_p50"), "None": None, "True": True, "False": False}
        suppressed = any(eval(c, {"__builtins__": {}}, ctx) for c in self.suppress)
        new = []
        for r in self.rules:
            if not eval(r["code"], {"__builtins__": {}}, ctx):
                continue
            if suppressed and not r.get("ignore_suppress"):
                self.stats["suppressed"] += 1
                continue
            key = (eq, r["id"])
            if self.quiet_until.get(key, ts) > ts:
                self.stats["cooled_down"] += 1
                continue
            h = self.held.get(eq)
            if h and h[0] > ts and RANK[r["severity"]] <= RANK[h[1]]:
                self.stats["held_by_work_order"] += 1
                continue
            cur = self.open.get(key)
            if cur and ts - cur.last_seen <= self.dedup and RANK[r["severity"]] <= RANK[cur.severity]:
                cur.count, cur.last_seen = cur.count + 1, ts
                cur.anomaly_score = max(cur.anomaly_score or 0, ctx["anomaly_score"])
                if ctx["rul_p10"] is not None:
                    cur.rul_p10 = min(cur.rul_p10 if cur.rul_p10 is not None else 1e9, ctx["rul_p10"])
                self.stats["deduplicated"] += 1
                continue
            a = Alert(f"AL-{ts:%Y%m%d}-{next(_ids):06d}", eq, ev["family"], r["id"], r["severity"], r["action"], ts, ts,
                      ctx["anomaly_score"], ctx["rul_p10"], ev.get("model_versions", {}))
            self.open[key] = self.alerts[a.alert_id] = a
            self.stats["new"] += 1
            new.append(a)
        return new

    def feedback(self, alert_id, verdict, ts):
        """verdict: 'confirmed' (a real fault) | 'no_fault_found' | 'inconclusive' | 'repaired' (work order closed).
        NFF starts the cooldown; confirmed starts the hold; repaired releases it."""
        a = self.alerts[alert_id]
        if verdict == "repaired":
            self.held.pop(a.equipment_id, None)
            return a
        a.feedback, a.status = verdict, "CLOSED"
        if verdict == "no_fault_found":
            self.quiet_until[(a.equipment_id, a.rule_id)] = ts + self.cooldown
        elif verdict == "confirmed" and self.hold:
            prev = self.held.get(a.equipment_id)
            sev = a.severity if not prev or RANK[a.severity] >= RANK[prev[1]] else prev[1]
            self.held[a.equipment_id] = (ts + self.hold, sev)
        self.open.pop((a.equipment_id, a.rule_id), None)
        return a

    def channels(self, severity):
        return self.routing.get(severity, [])
