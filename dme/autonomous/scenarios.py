"""Scenario configs (§5, §11 DESIGN.md). Declarative data — adding a scenario is
just a dict. Each supplier id maps to its scripted phone behavior; pcp/coverage/
patient carry their tracks' behavior.

The 4 core scenarios (H1, SUP-SILENT, ORD-WRONGCODE, CMP-DEADLOCK) plus 3 extras
for broader test coverage (SUP-DECLINE-CHAIN, ORD-LOST, PAT-DECLINES).
"""
from __future__ import annotations

# Default thresholds (§11 contracts) — scenarios may override.
DEFAULTS = {
    "supplier_nudge_interval": 2,
    "supplier_max_nudges": 2,
    "order_ack_sla": 3,
    "order_max_correction_attempts": 2,
    "case_deadline_days": 14,
}

_OK_PCP = {"INT-PCP-REQUEST": {"answer": "acknowledged", "turnaround_days": 2},
           "order": {"codes": ["K0001"]}}
_OK_COVERAGE = {"eligible": True, "plan": "original", "covered": True, "deductible_met": False}
_OK_PATIENT = {"INT-PATIENT": {"answer": "consents", "delay_days": 1}}


SCENARIOS: dict[str, dict] = {
    # ---- Core 4 -------------------------------------------------------------
    "H1": {
        "desc": "Happy path: first supplier confirms, order clean, patient consents.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": _OK_PCP, "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    "SUP-SILENT": {
        "desc": "Supplier says yes then goes silent; we nudge, give up, move to the next.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "silent"}},
            "S2": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": _OK_PCP, "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    "ORD-WRONGCODE": {
        "desc": "Order comes back miscoded (K0003); validation catches it; correction loop.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": {"INT-PCP-REQUEST": {"answer": "acknowledged", "turnaround_days": 2},
                "order": {"codes": ["K0003", "K0001"]}},  # wrong, then corrected
        "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    "CMP-DEADLOCK": {
        "desc": "Everything stalls: every supplier declines/goes silent -> escalate to a human.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "declined_not_accepting", "delay_days": 1}},
            "S2": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "silent"}},
            "S3": {"INT-SUP-QUAL": {"answer": "declined_out_of_stock", "delay_days": 1}},
        },
        "pcp": {"INT-PCP-REQUEST": {"answer": "lost"}, "order": {"codes": ["K0001"]}},
        "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    # ---- Extras for test coverage ------------------------------------------
    "SUP-DECLINE-CHAIN": {
        "desc": "First two suppliers can't serve (not accepting, out of stock); third confirms.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "declined_not_accepting", "delay_days": 1}},
            "S2": {"INT-SUP-QUAL": {"answer": "declined_out_of_stock", "delay_days": 1}},
            "S3": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": _OK_PCP, "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    "ORD-LOST": {
        "desc": "Order request falls in a hole; we nudge, it gets resent, then arrives valid.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": {"INT-PCP-REQUEST": {"answer": "lost"}, "order": {"codes": ["K0001"]}},
        "coverage": _OK_COVERAGE, "patient": _OK_PATIENT,
    },
    "PAT-DECLINES": {
        "desc": "All set, but the patient declines over cost -> clean ClosedFailed, no escalation.",
        "suppliers": {
            "S1": {"INT-SUP-QUAL": {"answer": "tentative_yes", "delay_days": 1},
                   "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delay_days": 2}},
        },
        "pcp": _OK_PCP, "coverage": {"eligible": True, "plan": "original", "covered": True,
                                     "deductible_met": False},
        "patient": {"INT-PATIENT": {"answer": "declines", "delay_days": 1}},
    },
}


def get(name: str) -> dict:
    if name not in SCENARIOS:
        raise KeyError(name)
    cfg = dict(SCENARIOS[name])
    cfg["thresholds"] = {**DEFAULTS, **cfg.get("thresholds", {})}
    return cfg
