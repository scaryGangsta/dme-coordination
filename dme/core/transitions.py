"""The explicit state-transition map — the single source of truth for what's legal (§4).

Every legal `from → to` per track lives here, and nowhere else. The agentic brain
(`brain.agent_decide`) proposes the next state; `is_legal()` GUARDS that proposal against
this map, so the LLM can drive the case but can never move it to an illegal state.

`STATE_MEANINGS` is fed to the LLM so it understands the options it's choosing between.
"""
from .states import CoverageState as C
from .states import OrderState as O
from .states import PatientState as P
from .states import SupplierState as S
from .states import Track

# from_state -> [allowed next states].  Self-loops (X -> X) mean "no change yet / unclear".
TRANSITIONS: dict[Track, dict] = {
    Track.ORDER: {
        O.NOT_REQUESTED:       [O.REQUEST_SENT],
        O.REQUEST_SENT:        [O.ACKNOWLEDGED, O.UNACKNOWLEDGED],
        O.UNACKNOWLEDGED:      [O.ACKNOWLEDGED, O.LOST, O.UNACKNOWLEDGED],
        O.LOST:                [O.REQUEST_SENT],
        O.ACKNOWLEDGED:        [O.RECEIVED],
        O.RECEIVED:            [O.VALID, O.INVALID_WRONG_CODE, O.INVALID_MISSING_INFO],
        O.INVALID_WRONG_CODE:  [O.CORRECTION_REQUESTED],
        O.INVALID_MISSING_INFO:[O.CORRECTION_REQUESTED],
        O.CORRECTION_REQUESTED:[O.RECEIVED],
        O.VALID: [], O.REFUSED: [],
    },
    Track.SUPPLIER: {
        S.QUEUED:              [S.CONTACTED_AWAITING],
        S.CONTACTED_AWAITING:  [S.TENTATIVE_YES, S.CONFIRMED, S.NO_ANSWER, S.CONTACTED_AWAITING,
                                S.DECLINED_NOT_ACCEPTING, S.DECLINED_OUT_OF_STOCK,
                                S.DECLINED_OUT_OF_AREA, S.DECLINED_NOT_ENROLLED],
        S.NO_ANSWER:           [S.CONTACTED_AWAITING],
        S.TENTATIVE_YES:       [S.CONFIRMED, S.WENT_SILENT, S.FELL_THROUGH, S.TENTATIVE_YES],
        S.CONFIRMED:           [S.DELIVERED],
        S.DECLINED_NOT_ACCEPTING: [], S.DECLINED_OUT_OF_STOCK: [], S.DECLINED_OUT_OF_AREA: [],
        S.DECLINED_NOT_ENROLLED: [], S.WENT_SILENT: [], S.FELL_THROUGH: [], S.DELIVERED: [],
    },
    Track.COVERAGE: {
        C.UNKNOWN:             [C.ELIGIBILITY_ACTIVE, C.ELIGIBILITY_INACTIVE, C.WRONG_PLAN],
        C.ELIGIBILITY_ACTIVE:  [C.ITEM_COVERED, C.ITEM_NOT_COVERED],
        C.ITEM_COVERED:        [C.COST_ESTIMATED, C.ABN_REQUIRED],
        C.ABN_REQUIRED:        [C.COST_ESTIMATED],
        C.COST_ESTIMATED: [], C.ELIGIBILITY_INACTIVE: [], C.WRONG_PLAN: [], C.ITEM_NOT_COVERED: [],
    },
    Track.PATIENT: {
        P.INFORMED:            [P.AWAITING_INPUT],
        P.AWAITING_INPUT:      [P.CONSENTED, P.DECLINED, P.CONFUSED, P.UNREACHABLE, P.AWAITING_INPUT],
        P.CONFUSED:            [P.CONSENTED, P.DECLINED, P.AWAITING_INPUT],
        P.UNREACHABLE:         [P.AWAITING_INPUT],
        P.CONSENTED:           [P.NOTIFIED_DELIVERY],
        P.NOTIFIED_DELIVERY:   [P.CONFIRMED_RECEIPT],
        P.DECLINED: [], P.DISENGAGED: [], P.CONFIRMED_RECEIPT: [],
    },
}

STATE_MEANINGS = {
    # order
    "Acknowledged": "the office EXPLICITLY confirmed it has the request / is processing it "
                    "(e.g. 'got it, it's in the queue', 'she'll sign it today')",
    "Unacknowledged": "NO confirmation yet — a non-answer, voicemail, 'she's not available', 'call back', "
                      "or anything ambiguous maps HERE. This is the safe 'keep trying' state, NOT acknowledged",
    "Lost": "the office says it has no record of the request",
    "Received": "the signed written order document is in hand",
    "Valid": "the order is correct (HCPCS K0001) and complete",
    "InvalidWrongCode": "the order has the wrong HCPCS code (not K0001)",
    "InvalidMissingInfo": "the order is missing a required element (signature, NPI, date, F2F)",
    "CorrectionRequested": "we asked the office to reissue a corrected order",
    # supplier
    "TentativeYes": "willing and able, but no firm delivery date committed yet",
    "Confirmed": "committed to delivering the K0001 with a date",
    "NoAnswer": "no one picked up / voicemail",
    "ContactedAwaiting": "call made, reply unclear — no determination yet",
    "DeclinedNotAccepting": "not taking new Medicare patients",
    "DeclinedOutOfStock": "does not have the K0001 in stock",
    "DeclinedOutOfArea": "outside the patient's service area",
    "WentSilent": "said yes then stopped responding",
    "FellThrough": "had committed but can no longer fulfill",
    # coverage
    "EligibilityActive": "Medicare Part B is active and DME-eligible",
    "EligibilityInactive": "Part B is not active",
    "WrongPlan": "patient is on Medicare Advantage (different rules)",
    "ItemCovered": "K0001 is a covered benefit",
    "ItemNotCovered": "the item is not covered as ordered",
    # patient
    "Consented": "understands the cost and agrees to proceed",
    "Declined": "does not want to proceed (e.g. can't afford the share)",
    "Confused": "does not understand the cost / next steps",
    "Unreachable": "could not be reached",
    "AwaitingInput": "still waiting on the patient — reply unclear",
}


def allowed(track: Track, frm) -> list:
    return TRANSITIONS.get(track, {}).get(frm, [])


def is_legal(track: Track, frm, to) -> bool:
    return to in allowed(track, frm)
