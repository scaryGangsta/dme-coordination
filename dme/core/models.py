"""Domain models (§3 DESIGN.md) — pydantic v2 models.

Mutable by default (we set `case.lifecycle = ...`, `s.state = ...` in place, which pydantic v2
allows). Constructed with keyword args only.
"""
from typing import Optional

from pydantic import BaseModel, Field

from .states import (
    CoverageState,
    Lifecycle,
    OrderState,
    PatientState,
    SupplierState,
)


class Supplier(BaseModel):
    id: str
    name: str
    phone: str
    address: str
    zip: str
    state: SupplierState = SupplierState.QUEUED
    accepts_assignment: Optional[bool] = None  # learned only after contact
    nudge_attempts: int = 0


class Order(BaseModel):
    code: Optional[str] = None            # HCPCS code as received
    state: OrderState = OrderState.NOT_REQUESTED
    correction_attempts: int = 0
    nudge_attempts: int = 0


class Coverage(BaseModel):
    state: CoverageState = CoverageState.UNKNOWN
    plan: str = "original"                # original | advantage
    eligible: bool = True
    covered: bool = True
    deductible_met: bool = False
    prior_auth_required: bool = False     # False for K0001
    cost_estimate: Optional[float] = None  # est. first-year out-of-pocket


class Patient(BaseModel):
    name: str
    age: int
    state: PatientState = PatientState.INFORMED


class Event(BaseModel):
    seq: int
    sim_ts: float                          # sim-day
    track: str
    actor: str
    type: str
    summary: str
    rationale: str = ""
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    llm: Optional[dict] = None             # {model, tokens, latency_ms, fallback_used}


class Case(BaseModel):
    id: str
    patient: Patient
    equipment_code: str                    # "K0001"
    equipment_desc: str                    # "standard manual wheelchair"
    pcp_name: str
    pcp_phone: str
    suppliers: list[Supplier] = Field(default_factory=list)
    order: Order = Field(default_factory=Order)
    coverage: Coverage = Field(default_factory=Coverage)
    lifecycle: Lifecycle = Lifecycle.INTAKE_COMPLETE
    # counters / outcome (feed the scorecard, §11 contracts)
    suppliers_contacted: int = 0
    nudges_sent: int = 0
    corrections_requested: int = 0
    escalated: bool = False
    escalation_reason: str = ""

    @property
    def confirmed_supplier(self) -> Optional[Supplier]:
        for s in self.suppliers:
            if s.state in (SupplierState.CONFIRMED, SupplierState.DELIVERED):
                return s
        return None

    def next_queued_supplier(self) -> Optional[int]:
        """choose_next_supplier fallback: next un-tried supplier in directory order."""
        for i, s in enumerate(self.suppliers):
            if s.state == SupplierState.QUEUED:
                return i
        return None
