"""The transition map (DESIGN.md §4) — the FSM guardrail the agent is constrained to.

Also a conformance check: the autonomous engine must only ever make transitions the map allows.
"""
import pytest

from dme.core import transitions
from dme.core.eventlog import EventLog
from dme.autonomous.orchestrator import run_scenario
from dme.autonomous.scenarios import SCENARIOS, get
from dme.core.states import CoverageState, OrderState, PatientState, SupplierState, Track

TRACK = {"order": Track.ORDER, "supplier": Track.SUPPLIER, "coverage": Track.COVERAGE, "patient": Track.PATIENT}
ENUMS = {"order": OrderState, "supplier": SupplierState, "coverage": CoverageState, "patient": PatientState}


def _member(track, value):
    return next((m for m in ENUMS[track] if m.value == value), None)


def test_guard_accepts_legal_and_rejects_illegal():
    assert transitions.is_legal(Track.ORDER, OrderState.REQUEST_SENT, OrderState.ACKNOWLEDGED)
    assert transitions.is_legal(Track.ORDER, OrderState.RECEIVED, OrderState.VALID)
    # an order can't jump straight from "request sent" to "valid"
    assert not transitions.is_legal(Track.ORDER, OrderState.REQUEST_SENT, OrderState.VALID)
    # a supplier can't go from a hard decline to confirmed
    assert not transitions.is_legal(Track.SUPPLIER, SupplierState.DECLINED_OUT_OF_STOCK, SupplierState.CONFIRMED)


def test_per_node_models_differ():
    """Each decision node can use a different model — separate Groq rate-limit buckets."""
    from dme.core import llm
    assert llm.model_for("order") != llm.model_for("supplier")
    assert llm.model_for("unknown-node") == llm.DEFAULT_MODEL


def test_order_can_hold_unacknowledged_on_a_nonanswer():
    """The 'keep trying' self-loop exists, so a non-answer never has to falsely advance."""
    assert transitions.is_legal(Track.ORDER, OrderState.UNACKNOWLEDGED, OrderState.UNACKNOWLEDGED)


def test_every_track_has_a_terminal_state():
    for track, m in TRACK.items():
        sinks = [s for s, outs in transitions.TRANSITIONS[m].items() if not outs]
        assert sinks, f"{track} has no terminal state"


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_autonomous_engine_only_makes_legal_transitions(name):
    log = EventLog()
    run_scenario(get(name), log)
    for e in log.events:
        if e.type != "transition" or e.track not in TRACK:
            continue
        if not e.from_state or not e.to_state or e.from_state == e.to_state:
            continue
        frm, to = _member(e.track, e.from_state), _member(e.track, e.to_state)
        assert frm is not None and to is not None, f"{name}: unknown {e.track} state"
        assert transitions.is_legal(TRACK[e.track], frm, to), \
            f"{name}: illegal {e.track} transition {e.from_state} -> {e.to_state}"
