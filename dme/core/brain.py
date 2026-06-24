"""The advocate brain (§10 DESIGN.md).

LLM-GOVERNED (perception + language), each with a deterministic fallback:
  - classify_response: messy free-text phone reply -> structured outcome that
    DRIVES the state machine. This is the LLM governing real behavior.
  - draft_patient_update: writes the patient-facing message.

DETERMINISTIC (judgment/rules, never the LLM — auditability & safety):
  - validate_order: SWO code/element checks.
  - choose_next_supplier: directory-order selection (assignment-weighted ranking
    once signals exist).
"""
from __future__ import annotations

from typing import Optional

from . import llm, transitions
from .models import Case, Order

def agent_decide(track, current_state, observation: str, allowed_states: list, extra: dict | None = None):
    """Hybrid agentic decision (DESIGN.md §9-F): the LLM proposes the next state, constrained to
    `allowed_states` (the legal transitions from transitions.py). Returns
    {to, rationale, fields, source:'agent', llm_meta} — or **None** if the LLM is unavailable,
    errors, or proposes an *illegal* state. None means the caller falls back to deterministic rules.
    This is what lets the agent drive every track while the FSM map guarantees it can't go rogue."""
    if not allowed_states or not llm.available():
        return None
    options = "\n".join(f'- "{s.value}": {transitions.STATE_MEANINGS.get(s.value, "")}' for s in allowed_states)
    extra_req = ""
    if extra:
        extra_req = " Also include these JSON keys: " + ", ".join(f'"{k}" ({v})' for k, v in extra.items()) + "."
    system = (
        f"You are an autonomous care-coordination agent advancing a Medicare DME case through a state "
        f"machine for the '{track.value}' track. Read the latest observation and pick the SINGLE best "
        f"next state — ONLY from the allowed list. A CLEAR answer is a decision — act on it: a yes / "
        f"'go ahead' / 'we can do it' / 'in stock' moves forward; a 'no' / 'can't afford it' / 'not "
        f"taking patients' / 'out of stock' takes the matching negative state. ONLY when the reply is a "
        f"genuine NON-answer (voicemail, 'call back later', 'she's not available', truly ambiguous) pick "
        f"the 'no change / still waiting' state if one is allowed — don't invent progress, but never "
        f"ignore a clear answer. Return JSON: "
        f'{{"next_state": "<one allowed value>", "rationale": "<one short sentence>"}}.{extra_req}'
    )
    user = (f"Current {track.value} state: {current_state.value}\n"
            f'Observation: "{observation}"\n\nAllowed next states:\n{options}')
    try:
        data, meta = llm.chat_json(system, user, model=llm.model_for(track.value))
    except llm.LLMError:
        return None
    match = next((s for s in allowed_states if s.value == str(data.get("next_state", ""))), None)
    if match is None:
        return None  # illegal / unparseable -> caller falls back (the FSM guard at work)
    return {
        "to": match,
        "rationale": str(data.get("rationale") or "")[:140],
        "fields": {k: data.get(k) for k in (extra or {})},
        "source": "agent",
        "llm_meta": {**meta, "fallback_used": False},
    }


VALID_OUTCOMES = [
    "tentative_yes",
    "confirmed",
    "declined_not_accepting",
    "declined_out_of_stock",
    "declined_out_of_area",
    "unclear",
]

_CLASSIFY_SYS = (
    "You are a care-coordination assistant. A DME supplier's front desk was asked, by phone, "
    "whether they can supply a standard manual wheelchair (HCPCS K0001) for a Medicare Part B "
    "patient, and whether they accept Medicare assignment. Read their reply and return JSON only "
    "with keys: outcome (one of: tentative_yes, confirmed, declined_not_accepting, "
    "declined_out_of_stock, declined_out_of_area, unclear), accepts_assignment (true/false/null), "
    "eta_days (integer or null), reason (short string). 'confirmed' means a concrete delivery "
    "commitment; 'tentative_yes' means willing but not yet committed."
)


def classify_response(text: str) -> dict:
    """LLM-governed perception. Returns a dict incl. `source` ('llm'|'rule') and
    `llm_meta` for logging."""
    if llm.available():
        try:
            data, meta = llm.chat_json(_CLASSIFY_SYS, f"Supplier reply: \"{text}\"")
            outcome = str(data.get("outcome", "unclear"))
            if outcome not in VALID_OUTCOMES:
                outcome = "unclear"
            return {
                "outcome": outcome,
                "accepts_assignment": data.get("accepts_assignment"),
                "eta_days": data.get("eta_days"),
                "reason": str(data.get("reason") or "")[:120],
                "source": "llm",
                "llm_meta": {**meta, "fallback_used": False},
            }
        except llm.LLMError as e:
            fb = _classify_fallback(text)
            fb["llm_meta"] = {"model": None, "tokens": None, "latency_ms": None,
                              "fallback_used": True, "error": str(e)[:120]}
            return fb
    return _classify_fallback(text)


def _classify_fallback(text: str) -> dict:
    """Deterministic keyword rules — used with no key or on LLM failure."""
    t = text.lower()
    accepts = True if "assignment" in t and "not" not in t.split("assignment")[0][-20:] else None
    if any(k in t for k in ("not taking", "not accepting", "no new medicare")):
        outcome = "declined_not_accepting"
    elif any(k in t for k in ("out of stock", "out of the standard", "no stock", "don't carry", "do not carry")):
        outcome = "declined_out_of_stock"
    elif any(k in t for k in ("outside", "out of area", "delivery area", "don't serve", "do not serve")):
        outcome = "declined_out_of_area"
    elif any(k in t for k in ("in stock", "scheduled", "good news", "this friday", "delivery this", "set her up")):
        outcome = "confirmed"
    elif any(k in t for k in ("yes", "we can", "we do", "accept medicare", "carry", "happy to")):
        outcome = "tentative_yes"
    else:
        outcome = "unclear"
    return {"outcome": outcome, "accepts_assignment": accepts, "eta_days": None,
            "reason": "keyword-matched (no LLM)", "source": "rule"}


def validate_order(order: Order, expected_code: str) -> tuple[bool, Optional[str]]:
    """Deterministic SWO check (§8 INT-ORDER-VALIDATE). Phase 1 focuses on the code."""
    if order.code is None:
        return False, "no order received"
    if order.code != expected_code:
        return False, f"wrong HCPCS code: got {order.code}, expected {expected_code}"
    return True, None


def choose_next_supplier(case: Case) -> Optional[int]:
    """Deterministic. Pre-contact we only have directory info, so we go in order;
    once signals exist the production sort is assignment -> stock -> ETA -> order."""
    return case.next_queued_supplier()


_DRAFT_SYS = (
    "You are the patient's own care advocate, speaking directly to an elderly Medicare patient "
    "(use 'I' / 'we'). Write a SHORT spoken message: 2-3 sentences, warm, plain language, no jargon, "
    "concrete. Do NOT use placeholders or bracketed fields (e.g. [Your Name], [Agency]); do not invent "
    "names, agencies, signatures, phone numbers, or dates. Return ONLY the message text."
)


def draft_patient_update(case: Case, kind: str) -> tuple[str, dict]:
    """LLM-governed language. kind in {'consent','delivery'}. Returns (text, llm_meta)."""
    cost = case.coverage.cost_estimate
    if kind == "consent":
        facts = (
            f"Patient {case.patient.name} qualifies for a {case.equipment_desc} (K0001). "
            f"Medicare Part B covers it; her estimated first-year out-of-pocket is about "
            f"${cost:.0f} (Part B deductible + 20% of the monthly rental). We need her to confirm "
            f"she wants to proceed."
        )
    else:
        s = case.confirmed_supplier
        facts = (
            f"Good news for {case.patient.name}: {s.name if s else 'the supplier'} will deliver her "
            f"{case.equipment_desc}. Tell her it's scheduled and what to expect."
        )
    if llm.available():
        try:
            text, meta = llm.chat_text(_DRAFT_SYS, facts, model=llm.model_for("draft"))
            if "[" in text or "]" in text:  # safety net: a leftover placeholder must never reach the patient
                text = _draft_fallback(case, kind)
            return text, {**meta, "fallback_used": False}
        except llm.LLMError as e:
            return _draft_fallback(case, kind), {"model": None, "tokens": None,
                                                 "latency_ms": None, "fallback_used": True,
                                                 "error": str(e)[:120]}
    return _draft_fallback(case, kind), None


def _consent_fallback(text: str) -> dict:
    """Pure-rule patient-consent classifier — the agent's deterministic fallback for the patient
    track (the agentic LLM path is `agent_decide`, so there is no separate LLM `classify_patient`)."""
    t = text.lower()
    if any(k in t for k in ("can't afford", "cannot afford", "too much", "too expensive",
                            "can't pay", "no thanks", "not interested", "decline", "skip it")):
        dec = "declines"
    elif any(k in t for k in ("yes", "sure", "okay", "ok", "go ahead", "please", "sounds good",
                              "let's do", "i'll take", "proceed")):
        dec = "consents"
    else:
        dec = "unclear"
    return {"decision": dec, "reason": "keyword-matched (no LLM)", "source": "rule"}


def _draft_fallback(case: Case, kind: str) -> str:
    cost = case.coverage.cost_estimate or 0
    if kind == "consent":
        return (
            f"Hi {case.patient.name}, good news — Medicare Part B will cover your "
            f"{case.equipment_desc}. Your estimated share is about ${cost:.0f} for the first year. "
            f"Just let us know you'd like to go ahead and we'll get it delivered."
        )
    s = case.confirmed_supplier
    return (
        f"Hi {case.patient.name}, your {case.equipment_desc} is all set — "
        f"{s.name if s else 'the supplier'} will deliver it shortly. We'll call with the exact day."
    )
