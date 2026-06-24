"""Mocked external world (§ gateway interface boundary, DESIGN.md).

Phase 1 = scripted implementations driven by a scenario config. The supplier
gateway returns *natural-language utterances* (as if transcribed from a phone
call) so the LLM in brain.classify_response does genuine perception. This is the
seam autonomy climbs along: swap these for LLM-roleplayed personas (+1 day) or
real telephony/EDI adapters (+2 weeks) without touching the engine or the brain.
"""
from __future__ import annotations

# Canonical utterances per answer-key. The scenario picks the key; the LLM (or the
# rule fallback) must classify the free text back into a structured outcome.
SUPPLIER_UTTERANCES = {
    "tentative_yes": (
        "Hi there — yes, we take Medicare Part B and we do carry the standard manual "
        "wheelchair, the K0001. We accept assignment. Let me check stock and our route and "
        "I'll call you right back with a delivery date."
    ),
    "tentative_yes_unassigned": (
        "Sure, we handle the K0001 manual wheelchair and we're a Medicare supplier. Just so "
        "you know, we don't accept assignment, so there may be extra out-of-pocket. I'll get "
        "back to you on scheduling."
    ),
    "declined_not_accepting": (
        "I'm sorry, we're not taking any new Medicare patients right now."
    ),
    "declined_out_of_stock": (
        "We do Medicare, but we're completely out of the standard manual chairs at the moment "
        "and don't expect them back for several weeks."
    ),
    "declined_out_of_area": (
        "Unfortunately that ZIP code is outside our delivery area, we can't help there."
    ),
}

SUPPLIER_FOLLOWUP_UTTERANCES = {
    "confirmed": (
        "Good news — the K0001 is in stock and we've set her up. We accept assignment, "
        "delivery is scheduled for this Friday."
    ),
    "cant_fulfill": (
        "I'm afraid we can't fill this after all — our stock fell through. So sorry."
    ),
    # "silent" => no utterance at all (no callback); handled as a timeout.
}


class SupplierGateway:
    """Returns (utterance, delay_days). 'silent' followup returns (None, ...)."""

    def qualify(self, behavior: dict) -> tuple[str, float]:
        key = behavior.get("INT-SUP-QUAL", {}).get("answer", "tentative_yes")
        delay = behavior.get("INT-SUP-QUAL", {}).get("delay_days", 1)
        return SUPPLIER_UTTERANCES[key], delay

    def followup(self, behavior: dict) -> tuple[str | None, float]:
        spec = behavior.get("INT-SUP-FOLLOWUP", {})
        key = spec.get("answer", "silent")
        delay = spec.get("delay_days", 0)
        if key == "silent":
            return None, delay
        return SUPPLIER_FOLLOWUP_UTTERANCES[key], delay


class PCPGateway:
    """Order request / receipt. Returns structured facts (no LLM here in Phase 1)."""

    def request(self, behavior: dict) -> dict:
        spec = behavior.get("INT-PCP-REQUEST", {})
        return {"acknowledged": spec.get("answer") == "acknowledged",
                "turnaround_days": spec.get("turnaround_days", 2)}

    def order_code_for_attempt(self, behavior: dict, attempt: int) -> str:
        """Codes by correction attempt; e.g. ['K0003','K0001'] -> wrong then fixed."""
        codes = behavior.get("order", {}).get("codes", ["K0001"])
        return codes[min(attempt, len(codes) - 1)]


class MedicareGateway:
    def check(self, behavior: dict) -> dict:
        return {
            "eligible": behavior.get("eligible", True),
            "plan": behavior.get("plan", "original"),
            "covered": behavior.get("covered", True),
            "deductible_met": behavior.get("deductible_met", False),
        }


class PatientGateway:
    def outreach(self, behavior: dict) -> str:
        return behavior.get("INT-PATIENT", {}).get("answer", "consents")  # consents|declines|unreachable
