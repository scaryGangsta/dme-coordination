"""All state enums — the deterministic backbone (§3, §4 of DESIGN.md).

States are the auditable vocabulary of a case. They are NEVER chosen by the LLM;
the LLM only perceives (classifies messy input) and drafts (writes messages).
Transitions between these states are pure, rule-governed code.
"""
from enum import Enum


class Track(str, Enum):
    SUPPLIER = "supplier"
    ORDER = "order"
    COVERAGE = "coverage"
    PATIENT = "patient"
    CASE = "case"


class EventType(str, Enum):
    ACTION = "action"            # we did something (called, sent, scheduled)
    OBSERVATION = "observation"  # the world told us something
    DECISION = "decision"        # the brain chose a next step
    TRANSITION = "transition"    # a track changed state
    LLM = "llm"                  # an LLM call (perception or drafting)
    NOTE = "note"


class Lifecycle(str, Enum):
    INTAKE_COMPLETE = "IntakeComplete"
    COORDINATING = "Coordinating"
    READY_TO_MATCH = "ReadyToMatch"
    SCHEDULING_DELIVERY = "SchedulingDelivery"
    DELIVERY_SCHEDULED = "DeliveryScheduled"
    CLOSED_DELIVERED = "ClosedDelivered"   # terminal success
    ESCALATED = "Escalated"
    CLOSED_FAILED = "ClosedFailed"         # terminal failure

    @property
    def terminal(self) -> bool:
        return self in (Lifecycle.CLOSED_DELIVERED, Lifecycle.CLOSED_FAILED)


class OrderState(str, Enum):
    NOT_REQUESTED = "NotRequested"
    REQUEST_SENT = "RequestSent"
    UNACKNOWLEDGED = "Unacknowledged"     # fell in a hole
    ACKNOWLEDGED = "Acknowledged"
    LOST = "Lost"                         # "we never got it"
    RECEIVED = "Received"
    INVALID_WRONG_CODE = "InvalidWrongCode"
    INVALID_MISSING_INFO = "InvalidMissingInfo"
    CORRECTION_REQUESTED = "CorrectionRequested"
    VALID = "Valid"                       # join precondition
    REFUSED = "Refused"


class SupplierState(str, Enum):
    QUEUED = "Queued"
    CONTACTED_AWAITING = "ContactedAwaiting"
    REACHED = "Reached"
    NO_ANSWER = "NoAnswer"
    DECLINED_NOT_ACCEPTING = "DeclinedNotAccepting"
    DECLINED_OUT_OF_STOCK = "DeclinedOutOfStock"
    DECLINED_OUT_OF_AREA = "DeclinedOutOfArea"
    DECLINED_NOT_ENROLLED = "DeclinedNotEnrolled"
    TENTATIVE_YES = "TentativeYes"
    WENT_SILENT = "WentSilent"
    FELL_THROUGH = "FellThrough"
    CONFIRMED = "Confirmed"               # join precondition
    DELIVERED = "Delivered"


class CoverageState(str, Enum):
    UNKNOWN = "Unknown"
    ELIGIBILITY_ACTIVE = "EligibilityActive"
    ELIGIBILITY_INACTIVE = "EligibilityInactive"
    WRONG_PLAN = "WrongPlan"
    ITEM_COVERED = "ItemCovered"
    ITEM_NOT_COVERED = "ItemNotCovered"
    ABN_REQUIRED = "AbnRequired"
    COST_ESTIMATED = "CostEstimated"      # join precondition


class PatientState(str, Enum):
    INFORMED = "Informed"
    AWAITING_INPUT = "AwaitingInput"
    RESPONSIVE = "Responsive"
    UNREACHABLE = "Unreachable"
    CONFUSED = "Confused"
    CONSENTED = "Consented"               # gates SchedulingDelivery
    DECLINED = "Declined"
    DISENGAGED = "Disengaged"
    NOTIFIED_DELIVERY = "NotifiedDelivery"
    CONFIRMED_RECEIPT = "ConfirmedReceipt"
