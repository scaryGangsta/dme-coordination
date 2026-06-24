"""Integration tests for the NURSE CONSOLE (the L1 agentic product), DESIGN.md §7/§14.

Drives the same interactive session the web UI drives. LLM is disabled in conftest.py, so the
agent's deterministic *fallback* path is what's asserted here (the product with no key); the
hybrid agent (LLM proposes → map guards → these rules) is exercised live with a key.
"""
from dme.autonomous.gateways import SUPPLIER_FOLLOWUP_UTTERANCES, SUPPLIER_UTTERANCES
from dme.console.interactive import Session

YES = SUPPLIER_UTTERANCES["tentative_yes"]
CONFIRM = SUPPLIER_FOLLOWUP_UTTERANCES["confirmed"]
DECLINE = SUPPLIER_UTTERANCES["declined_not_accepting"]
PCP_ACK = "Got it — Dr. Chen will sign it and send it over by Tuesday."
PCP_NO_RECORD = "Hmm, we have no record of that request."
PCP_LOST = "We never got it — you'll have to resend."
CONSENT = "Yes, please go ahead and order it for me."
REFUSE = "Oh no, I really can't afford that right now."
NONANSWER = "Sorry, she's not available today — can you try again later?"


def drive(steps):
    s = Session()
    for payload in steps:
        if s.snapshot()["done"]:
            break
        s.respond(payload)
    return s.snapshot()


def test_console_starts_with_pcp_order_request():
    """#3: the nurse's FIRST action is requesting the written order from the PCP."""
    snap = Session().snapshot()
    assert snap["pending"]["kind"] == "pcp_request"
    assert snap["tracks"]["coverage"] == "CostEstimated"  # coverage decided agentically at seed


def test_console_happy_path():
    snap = drive([{"text": PCP_ACK}, {"text": YES}, {"text": CONFIRM}, {"text": "K0001"}, {"text": CONSENT}])
    assert snap["done"] and snap["outcome"] == "ClosedDelivered"
    assert snap["tracks"]["order"] == "Valid"
    assert snap["tracks"]["supplier"] == "Confirmed"


def test_console_pcp_order_lost_then_resend():
    snap = drive([
        {"text": PCP_NO_RECORD},  # request -> Unacknowledged -> follow-up
        {"text": PCP_LOST},       # follow-up -> Lost -> resend
        {"text": PCP_ACK},        # resent request -> Acknowledged -> on to suppliers
        {"text": YES}, {"text": CONFIRM}, {"text": "K0001"}, {"text": CONSENT},
    ])
    assert snap["outcome"] == "ClosedDelivered"
    assert snap["scorecard"]["nudges_sent"] >= 1


def test_console_wrong_code_correction_loop():
    snap = drive([{"text": PCP_ACK}, {"text": YES}, {"text": CONFIRM}, {"text": "K0003"}, {"text": "K0001"}, {"text": CONSENT}])
    assert snap["outcome"] == "ClosedDelivered"
    assert snap["scorecard"]["corrections_requested"] >= 1


def test_console_silent_supplier_moves_to_next():
    snap = drive([
        {"text": PCP_ACK},
        {"text": YES}, {"silent": True}, {"silent": True},  # nudge x2 -> abandon -> next supplier
        {"text": YES}, {"text": CONFIRM}, {"text": "K0001"}, {"text": CONSENT},
    ])
    assert snap["outcome"] == "ClosedDelivered"
    assert snap["scorecard"]["suppliers_contacted"] >= 2
    assert snap["scorecard"]["nudges_sent"] >= 2


def test_console_patient_declines_is_clean_failure():
    snap = drive([{"text": PCP_ACK}, {"text": YES}, {"text": CONFIRM}, {"text": "K0001"}, {"text": REFUSE}])
    assert snap["done"] and snap["outcome"] == "ClosedFailed"
    assert snap["scorecard"]["escalated"] is False  # a decline is not an escalation


def test_console_all_suppliers_decline_escalates():
    s = Session()
    s.respond({"text": PCP_ACK})  # get past the order request
    guard = 0
    while not s.snapshot()["done"] and guard < 20:
        pending = s.snapshot()["pending"]
        if pending and pending["kind"] == "supplier_qualify":
            s.respond({"text": DECLINE})
        else:
            break
        guard += 1
    snap = s.snapshot()
    assert snap["outcome"] == "ClosedFailed"
    assert snap["scorecard"]["escalated"] is True
    assert snap["escalation"]


def test_console_unclear_reply_does_not_advance():
    s = Session()
    s.respond({"text": PCP_ACK})            # -> supplier_qualify
    assert s.snapshot()["pending"]["kind"] == "supplier_qualify"
    s.respond({"text": "uh, hmm, hard to say, let me think"})
    assert s.snapshot()["pending"]["kind"] == "supplier_qualify"  # held — no false progress
    assert not s.snapshot()["done"]


def test_console_pcp_nonanswer_does_not_falsely_acknowledge():
    """Regression: 'she's not available' must NOT become Acknowledged (it was, via a bad fallback)."""
    s = Session()
    s.respond({"text": NONANSWER})                       # request reply: a non-answer
    snap = s.snapshot()
    assert snap["tracks"]["order"] == "Unacknowledged"
    assert snap["pending"]["kind"] == "pcp_followup"     # held at follow-up, NOT advanced to suppliers
    s.respond({"text": NONANSWER})                       # follow-up: still a non-answer
    snap = s.snapshot()
    assert snap["tracks"]["order"] == "Unacknowledged"   # the bug flipped this to Acknowledged
    assert snap["pending"]["kind"] == "pcp_followup"


def test_console_pcp_repeated_nonanswer_escalates():
    s = Session()
    s.respond({"text": NONANSWER})
    guard = 0
    while not s.snapshot()["done"] and guard < 8:
        s.respond({"text": NONANSWER})
        guard += 1
    snap = s.snapshot()
    assert snap["outcome"] == "ClosedFailed" and snap["scorecard"]["escalated"] is True
