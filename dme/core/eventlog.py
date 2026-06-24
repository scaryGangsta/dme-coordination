"""Append-only event log = the source of truth (§11, §12 DESIGN.md).

State is derived; everything is an event. The scorecard and the escalation
"what we tried" summary are deterministic *projections* over this stream — no
LLM, pure functions, fully testable.
"""
from __future__ import annotations

import json
from typing import Optional

from .models import Case, Event


def compact_llm(meta: Optional[dict]):
    """Encode an event's `llm` meta for the UI wire format: 0 = no LLM call, 1 = deterministic
    fallback, [model, tokens, latency_ms] = a real call. (Shared by the console + the server.)"""
    if not meta:
        return 0
    if meta.get("fallback_used"):
        return 1
    return [(meta.get("model") or "").replace("-versatile", ""), meta.get("tokens"), meta.get("latency_ms")]


class EventLog:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self._seq = 0

    def record(
        self,
        sim_ts: float,
        track: str,
        actor: str,
        type: str,
        summary: str,
        rationale: str = "",
        from_state: Optional[str] = None,
        to_state: Optional[str] = None,
        payload: Optional[dict] = None,
        llm: Optional[dict] = None,
    ) -> Event:
        ev = Event(
            seq=self._seq,
            sim_ts=sim_ts,
            track=track,
            actor=actor,
            type=type,
            summary=summary,
            rationale=rationale,
            from_state=from_state,
            to_state=to_state,
            payload=payload or {},
            llm=llm,
        )
        self.events.append(ev)
        self._seq += 1
        return ev

    def to_json(self) -> str:
        return json.dumps([e.model_dump() for e in self.events], indent=2)


def scorecard(case: Case, sim_days_elapsed: int, log: EventLog) -> dict:
    """Locked scorecard fields (§11 Phase-1 contracts)."""
    llm_calls = sum(1 for e in log.events if e.llm)
    llm_fallbacks = sum(1 for e in log.events if e.llm and e.llm.get("fallback_used"))
    return {
        "outcome": case.lifecycle.value,
        "sim_days_elapsed": sim_days_elapsed,
        "suppliers_contacted": case.suppliers_contacted,
        "nudges_sent": case.nudges_sent,
        "corrections_requested": case.corrections_requested,
        "escalated": case.escalated,
        "escalation_reason": case.escalation_reason or None,
        "est_patient_cost": case.coverage.cost_estimate,
        "llm_calls": llm_calls,
        "llm_fallbacks": llm_fallbacks,
    }


def escalation_summary(case: Case, log: EventLog) -> list[str]:
    """Per-track "what we tried" — a projection over the event log (§11)."""
    lines: list[str] = []
    # supplier
    tried = [s for s in case.suppliers if s.state.value != "Queued"]
    lines.append(
        f"SUPPLIER: contacted {len(tried)} of {len(case.suppliers)} — "
        + ("; ".join(f"{s.name} → {s.state.value}" for s in tried) or "none reached")
    )
    # order
    lines.append(
        f"ORDER: state={case.order.state.value}, code={case.order.code or '—'}, "
        f"nudges={case.order.nudge_attempts}, corrections={case.corrections_requested}"
    )
    # coverage
    lines.append(
        f"COVERAGE: state={case.coverage.state.value}, plan={case.coverage.plan}, "
        f"eligible={case.coverage.eligible}, covered={case.coverage.covered}"
    )
    # patient
    lines.append(f"PATIENT: state={case.patient.state.value}")
    lines.append(f"VERDICT: {case.escalation_reason or 'coordination could not complete'}")
    return lines
