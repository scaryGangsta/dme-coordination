"""The 7 scenarios as the autonomous engine's test suite (DESIGN.md §5, §2 DoD #7).

Each scenario pins a failure mode to a deterministic terminal outcome. Run with `pytest`.
(LLM is force-disabled in conftest.py, so these are offline + reproducible.)
"""
import pytest

from dme.core.eventlog import EventLog, scorecard
from dme.autonomous.orchestrator import run_scenario
from dme.autonomous.scenarios import SCENARIOS, get

# Expected terminal outcome + key counters per scenario (verified, deterministic).
EXPECTED = {
    "H1":                {"outcome": "ClosedDelivered", "escalated": False, "suppliers_contacted": 1, "nudges_sent": 0, "corrections_requested": 0},
    "SUP-SILENT":        {"outcome": "ClosedDelivered", "escalated": False, "suppliers_contacted": 2, "nudges_sent": 2, "corrections_requested": 0},
    "ORD-WRONGCODE":     {"outcome": "ClosedDelivered", "escalated": False, "suppliers_contacted": 1, "nudges_sent": 0, "corrections_requested": 1},
    "CMP-DEADLOCK":      {"outcome": "ClosedFailed",    "escalated": True,  "suppliers_contacted": 3, "nudges_sent": 3, "corrections_requested": 0},
    "SUP-DECLINE-CHAIN": {"outcome": "ClosedDelivered", "escalated": False, "suppliers_contacted": 3, "nudges_sent": 0, "corrections_requested": 0},
    "ORD-LOST":          {"outcome": "ClosedDelivered", "escalated": False, "suppliers_contacted": 1, "nudges_sent": 1, "corrections_requested": 0},
    "PAT-DECLINES":      {"outcome": "ClosedFailed",    "escalated": False, "suppliers_contacted": 1, "nudges_sent": 0, "corrections_requested": 0},
}

TRACKS = {"case", "supplier", "order", "coverage", "patient"}


def _run(name):
    log = EventLog()
    case = run_scenario(get(name), log)
    days = int(log.events[-1].sim_ts)
    return case, log, scorecard(case, days, log)


def test_every_scenario_has_a_test():
    assert set(EXPECTED) == set(SCENARIOS), "a scenario is missing an expected outcome"


@pytest.mark.parametrize("name", list(EXPECTED))
def test_scenario_terminal_outcome(name):
    _, _, sc = _run(name)
    for field, expected in EXPECTED[name].items():
        assert sc[field] == expected, f"{name}: {field} expected {expected!r}, got {sc[field]!r}"


@pytest.mark.parametrize("name", list(EXPECTED))
def test_audit_trail_is_complete(name):
    """Every event carries a human-readable summary + valid track (the audit requirement)."""
    _, log, _ = _run(name)
    assert log.events, f"{name}: no events recorded"
    for e in log.events:
        assert e.summary, f"{name}: event {e.seq} has no summary"
        assert e.track in TRACKS, f"{name}: bad track {e.track!r}"
        assert e.sim_ts >= 0


@pytest.mark.parametrize("name", list(EXPECTED))
def test_escalation_carries_reason(name):
    case, _, sc = _run(name)
    if sc["escalated"]:
        assert case.escalation_reason, f"{name}: escalated with no reason"


@pytest.mark.parametrize("name", ["H1", "SUP-SILENT", "ORD-WRONGCODE", "CMP-DEADLOCK"])
def test_replay_is_deterministic(name):
    """Same scenario, run twice → identical event stream (replay/idempotency invariant)."""
    def fingerprint(log):
        return [(e.sim_ts, e.track, e.type, e.summary, e.to_state) for e in log.events]
    _, log1, _ = _run(name)
    _, log2, _ = _run(name)
    assert fingerprint(log1) == fingerprint(log2)
