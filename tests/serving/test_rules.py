"""Rule engine (11.2): persistence, dedup, escalation, cooldown, suppression, safe expressions.
Run:  python -m pytest tests/serving -q"""
from datetime import datetime, timedelta, timezone

import pytest

from alerts.rule_engine import RuleEngine, compile_when

T0 = datetime(2026, 2, 1, tzinfo=timezone.utc)


def ev(i, score=0.0, rul=None, **kw):
    return {"equipment_id": "pump_007", "family": "pump", "ts": T0 + timedelta(minutes=5 * i),
            "anomaly_score": score, "rul_p10": rul, **kw}


def test_anomaly_needs_three_rows_and_dedups():
    e = RuleEngine()
    assert e.evaluate(ev(0, 2.0)) == [] and e.evaluate(ev(1, 2.0)) == []
    new = e.evaluate(ev(2, 2.0))
    assert [a.rule_id for a in new] == ["anomaly_persistent"]
    assert e.evaluate(ev(3, 2.0)) == []                    # same alert updated, not a new one
    assert e.alerts[new[0].alert_id].count == 2


def test_rul_severity_and_escalation():
    e = RuleEngine()
    assert e.evaluate(ev(0, rul=30))[0].severity == "HIGH"
    assert e.evaluate(ev(1, rul=10))[0].severity == "CRITICAL"   # different rule -> its own alert


def test_cooldown_after_no_fault_found():
    e = RuleEngine()
    a = e.evaluate(ev(0, rul=30))[0]
    e.feedback(a.alert_id, "no_fault_found", T0)
    assert e.evaluate(ev(1, rul=30)) == []                 # quiet for 24 h
    assert e.evaluate(ev(12 * 25, rul=30))                 # 25 h later it may alert again


def test_suppression_and_data_alert():
    e = RuleEngine()
    assert e.evaluate(ev(0, rul=5, in_planned_maintenance=True)) == []
    new = e.evaluate(ev(1, rul=5, imputed_share=0.8))
    assert [a.rule_id for a in new] == ["data_quality"]    # the data alert is not suppressed


def test_only_safe_expressions():
    with pytest.raises(ValueError):
        compile_when("__import__('os').system('rm -rf /')")
    with pytest.raises(ValueError):
        compile_when("unknown_name > 3")


def test_confirmed_fault_holds_same_severity_but_not_escalation():
    e = RuleEngine()
    a = e.evaluate(ev(0, rul=30))[0]                       # HIGH
    e.feedback(a.alert_id, "confirmed", T0)
    assert e.evaluate(ev(100, rul=30)) == []               # 8 h later, still degrading: held
    assert e.evaluate(ev(101, rul=5))[0].severity == "CRITICAL"   # escalation gets through


def test_repair_releases_the_hold():
    e = RuleEngine()
    a = e.evaluate(ev(0, rul=30))[0]
    e.feedback(a.alert_id, "confirmed", T0)
    e.feedback(a.alert_id, "repaired", T0)
    assert e.evaluate(ev(100, rul=30))                     # next degradation after the repair alerts again
