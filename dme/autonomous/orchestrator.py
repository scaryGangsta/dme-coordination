"""The orchestrator: the discrete-event tick loop + all track handlers (§4, §6, §11).

Single-threaded, logical concurrency on the sim clock. Each popped event mutates
the case, may schedule follow-ups, and then we check the join / escalation guards.
The state machine is deterministic; the LLM only perceives (classify) and drafts.
"""
from __future__ import annotations

from ..core import brain
from ..core.clock import Clock, Scheduler
from ..core.eventlog import EventLog
from ..core.intake import (
    MONTHLY_RENTAL_ALLOWABLE,
    PART_B_DEDUCTIBLE_2026,
    RENTAL_MONTHS,
    _load_directory,
)
from ..core.models import Case, Patient, Supplier
from ..core.states import (
    CoverageState,
    EventType,
    Lifecycle,
    OrderState,
    PatientState,
    SupplierState,
    Track,
)
from .gateways import MedicareGateway, PatientGateway, PCPGateway, SupplierGateway


def build_case(scenario: dict) -> Case:
    rows = _load_directory()
    sids = sorted(scenario["suppliers"].keys())          # S1, S2, S3 ...
    suppliers = [
        Supplier(id=sid, name=rows[i % len(rows)]["name"], phone=rows[i % len(rows)]["phone"],
                 address=rows[i % len(rows)]["address"], zip=rows[i % len(rows)]["zip"])
        for i, sid in enumerate(sids)
    ]
    return Case(
        id="CASE-eleanor",
        patient=Patient(name="Eleanor Martinez", age=72),
        equipment_code="K0001",
        equipment_desc="standard manual wheelchair",
        pcp_name="Dr. Sarah Chen",
        pcp_phone="(312) 555-0198",
        suppliers=suppliers,
    )


class Orchestrator:
    def __init__(self, case: Case, scenario: dict, log: EventLog) -> None:
        self.case = case
        self.scenario = scenario
        self.behaviors = scenario["suppliers"]
        self.th = scenario["thresholds"]
        self.log = log
        self.clock = Clock()
        self.sched = Scheduler()
        self.supplier_gw = SupplierGateway()
        self.pcp_gw = PCPGateway()
        self.med_gw = MedicareGateway()
        self.pat_gw = PatientGateway()
        self._dispatch = {
            "order.request": self._order_request,
            "order.followup": self._order_followup,
            "order.receive": self._order_receive,
            "supplier.contact": self._supplier_contact,
            "supplier.qualify_response": self._supplier_qualify_response,
            "supplier.followup_check": self._supplier_followup_check,
            "coverage.check": self._coverage_check,
            "patient.consent_outreach": self._patient_consent,
            "delivery.confirm": self._delivery_confirm,
            "case.deadline": self._deadline,
        }

    # ---- event helpers ------------------------------------------------------
    def _ev(self, track, type, summary, rationale="", frm=None, to=None, payload=None, llm=None):
        self.log.record(self.clock.now, track.value if isinstance(track, Track) else track,
                        "advocate", type.value if isinstance(type, EventType) else type,
                        summary, rationale, frm, to, payload, llm)

    def _set_supplier(self, s: Supplier, to: SupplierState, summary, rationale=""):
        frm = s.state.value
        s.state = to
        self._ev(Track.SUPPLIER, EventType.TRANSITION, summary, rationale, frm, to.value,
                 {"supplier": s.name})

    def _set_order(self, to: OrderState, summary, rationale=""):
        frm = self.case.order.state.value
        self.case.order.state = to
        self._ev(Track.ORDER, EventType.TRANSITION, summary, rationale, frm, to.value)

    def _set_coverage(self, to: CoverageState, summary, rationale=""):
        frm = self.case.coverage.state.value
        self.case.coverage.state = to
        self._ev(Track.COVERAGE, EventType.TRANSITION, summary, rationale, frm, to.value)

    def _set_patient(self, to: PatientState, summary, rationale=""):
        frm = self.case.patient.state.value
        self.case.patient.state = to
        self._ev(Track.PATIENT, EventType.TRANSITION, summary, rationale, frm, to.value)

    def _set_lifecycle(self, to: Lifecycle, summary, rationale=""):
        frm = self.case.lifecycle.value
        self.case.lifecycle = to
        self._ev(Track.CASE, EventType.TRANSITION, summary, rationale, frm, to.value)

    # ---- run loop -----------------------------------------------------------
    def run(self) -> Case:
        self._ev(Track.CASE, EventType.NOTE,
                 f"Intake complete: {self.case.patient.name}, {self.case.equipment_desc} "
                 f"({self.case.equipment_code}); verbal order in chart, written order pending.")
        self._set_lifecycle(Lifecycle.COORDINATING, "Begin coordination across all tracks.")
        self._set_patient(PatientState.INFORMED, "Told patient we're coordinating her equipment.")
        self.sched.at(0, "order.request")
        self.sched.at(0, "coverage.check")
        self.sched.at(0, "supplier.contact", {"idx": 0})
        self.sched.at(self.th["case_deadline_days"], "case.deadline")

        while not self.sched.empty():
            fire_at, kind, payload = self.sched.pop()
            if self.case.lifecycle.terminal:
                break
            self.clock.now = max(self.clock.now, fire_at)
            self._dispatch[kind](payload)
            self._maybe_advance()

        if not self.case.lifecycle.terminal:
            self._escalate("ran out of actions before the case resolved")
        return self.case

    # ---- ORDER track --------------------------------------------------------
    def _order_request(self, _):
        self._set_order(OrderState.REQUEST_SENT,
                        f"Requested written order (SWO) from {self.case.pcp_name}'s office.")
        res = self.pcp_gw.request(self.scenario["pcp"])
        if res["acknowledged"]:
            self._set_order(OrderState.ACKNOWLEDGED, "PCP office confirmed the request is in queue.")
            self.sched.after(self.clock, res["turnaround_days"], "order.receive")
        else:
            self._set_order(OrderState.UNACKNOWLEDGED,
                            "No acknowledgement from PCP office — request may have fallen in a hole.")
            self.sched.after(self.clock, self.th["order_ack_sla"], "order.followup")

    def _order_followup(self, _):
        self.case.order.nudge_attempts += 1
        self.case.nudges_sent += 1
        self._ev(Track.ORDER, EventType.ACTION,
                 f"No SWO yet — nudging PCP office (attempt {self.case.order.nudge_attempts}).",
                 "SLA elapsed with no acknowledgement.")
        if self.case.order.nudge_attempts >= 3:
            self._escalate("PCP order never arrived despite repeated nudges")
            return
        # nudge surfaces the lost request; office re-receives and processes it
        self._set_order(OrderState.ACKNOWLEDGED, "Nudge worked — office located the request, re-sending.")
        self.sched.after(self.clock, self.scenario["pcp"].get("INT-PCP-REQUEST", {}).get("turnaround_days", 2),
                         "order.receive")

    def _order_receive(self, _):
        code = self.pcp_gw.order_code_for_attempt(self.scenario["pcp"], self.case.order.correction_attempts)
        self.case.order.code = code
        self._set_order(OrderState.RECEIVED, f"Received written order — HCPCS code = {code}.")
        ok, issue = brain.validate_order(self.case.order, self.case.equipment_code)
        if ok:
            self._set_order(OrderState.VALID, "Order validated: correct code + required elements present.")
            return
        self._set_order(OrderState.INVALID_WRONG_CODE, f"Order invalid — {issue}.", "validate_order (rules)")
        self.case.corrections_requested += 1
        self.case.order.correction_attempts += 1
        if self.case.order.correction_attempts > self.th["order_max_correction_attempts"]:
            self._escalate("order could not be corrected after repeated attempts")
            return
        self._set_order(OrderState.CORRECTION_REQUESTED,
                        f"Asked {self.case.pcp_name}'s office to reissue with the correct code (K0001).")
        self.sched.after(self.clock, 2, "order.receive")

    # ---- SUPPLIER track -----------------------------------------------------
    def _supplier_contact(self, payload):
        s = self.case.suppliers[payload["idx"]]
        self._set_supplier(s, SupplierState.CONTACTED_AWAITING,
                           f"Called {s.name} — asking: accept Medicare? stock K0001? deliver to her ZIP?")
        self.case.suppliers_contacted += 1
        utterance, delay = self.supplier_gw.qualify(self.behaviors[s.id])
        self.sched.after(self.clock, delay, "supplier.qualify_response",
                         {"idx": payload["idx"], "utterance": utterance})

    def _supplier_qualify_response(self, payload):
        s = self.case.suppliers[payload["idx"]]
        utterance = payload["utterance"]
        self._ev(Track.SUPPLIER, EventType.OBSERVATION, f"{s.name} said: “{utterance}”")
        res = brain.classify_response(utterance)
        self._log_classification(s, res)
        outcome = res["outcome"]
        if outcome == "tentative_yes":
            s.accepts_assignment = res.get("accepts_assignment")
            self._set_supplier(s, SupplierState.TENTATIVE_YES,
                               f"{s.name} is willing (assignment={s.accepts_assignment}); awaiting a delivery date.")
            self.sched.after(self.clock, self.th["supplier_nudge_interval"],
                             "supplier.followup_check", {"idx": payload["idx"]})
        elif outcome == "confirmed":
            self._confirm_supplier(s, res)
        else:
            state = {
                "declined_not_accepting": SupplierState.DECLINED_NOT_ACCEPTING,
                "declined_out_of_stock": SupplierState.DECLINED_OUT_OF_STOCK,
                "declined_out_of_area": SupplierState.DECLINED_OUT_OF_AREA,
            }.get(outcome, SupplierState.NO_ANSWER)
            self._set_supplier(s, state, f"{s.name} can't serve: {res.get('reason','')}.")
            self._advance_supplier_search()

    def _supplier_followup_check(self, payload):
        s = self.case.suppliers[payload["idx"]]
        utterance, delay = self.supplier_gw.followup(self.behaviors[s.id])
        if utterance is None:  # silence — a timeout, nothing to perceive
            s.nudge_attempts += 1
            self.case.nudges_sent += 1
            self._ev(Track.SUPPLIER, EventType.ACTION,
                     f"No callback from {s.name} — nudging (attempt {s.nudge_attempts}).",
                     "Tentative-yes went quiet past the follow-up window.")
            if s.nudge_attempts < self.th["supplier_max_nudges"]:
                self.sched.after(self.clock, self.th["supplier_nudge_interval"],
                                 "supplier.followup_check", {"idx": payload["idx"]})
            else:
                self._set_supplier(s, SupplierState.WENT_SILENT,
                                   f"Gave up on {s.name} after {s.nudge_attempts} nudges.")
                self._advance_supplier_search()
            return
        self._ev(Track.SUPPLIER, EventType.OBSERVATION, f"{s.name} called back: “{utterance}”")
        res = brain.classify_response(utterance)
        self._log_classification(s, res)
        if res["outcome"] == "confirmed":
            self._confirm_supplier(s, res)
        else:
            self._set_supplier(s, SupplierState.FELL_THROUGH, f"{s.name} fell through: {res.get('reason','')}.")
            self._advance_supplier_search()

    def _confirm_supplier(self, s: Supplier, res: dict):
        if res.get("accepts_assignment") is not None:
            s.accepts_assignment = res.get("accepts_assignment")
        self._set_supplier(s, SupplierState.CONFIRMED,
                           f"{s.name} CONFIRMED delivery of the K0001 (assignment={s.accepts_assignment}).")

    def _advance_supplier_search(self):
        nxt = brain.choose_next_supplier(self.case)
        if nxt is not None:
            self._ev(Track.SUPPLIER, EventType.DECISION,
                     f"Moving to next supplier: {self.case.suppliers[nxt].name}.",
                     "choose_next_supplier (directory order; assignment-weighted later)")
            self.sched.at(self.clock.now, "supplier.contact", {"idx": nxt})
        else:
            self._escalate("no enrolled supplier in the directory could serve her")

    def _log_classification(self, s: Supplier, res: dict):
        tag = "LLM" if res["source"] == "llm" else "rules (no LLM)"
        self._ev(Track.SUPPLIER, EventType.LLM,
                 f"Understood {s.name}'s reply as: {res['outcome']} "
                 f"(assignment={res.get('accepts_assignment')}) [{tag}]",
                 res.get("reason", ""), payload={"outcome": res["outcome"]},
                 llm=res.get("llm_meta"))

    # ---- COVERAGE track -----------------------------------------------------
    def _coverage_check(self, _):
        f = self.med_gw.check(self.scenario["coverage"])
        cov = self.case.coverage
        cov.eligible, cov.plan, cov.covered, cov.deductible_met = (
            f["eligible"], f["plan"], f["covered"], f["deductible_met"])
        if not cov.eligible:
            self._set_coverage(CoverageState.ELIGIBILITY_INACTIVE, "Medicare Part B not active.")
            self._escalate("patient's Medicare eligibility is inactive")
            return
        if cov.plan == "advantage":
            self._set_coverage(CoverageState.WRONG_PLAN, "Patient is on Medicare Advantage — different rules.")
            self._escalate("Medicare Advantage plan requires a different authorization path")
            return
        if not cov.covered:
            self._set_coverage(CoverageState.ITEM_NOT_COVERED, "K0001 not covered as ordered.")
            self._escalate("equipment not covered as ordered")
            return
        self._set_coverage(CoverageState.ELIGIBILITY_ACTIVE, "Confirmed Medicare Part B is active.")
        self._set_coverage(CoverageState.ITEM_COVERED,
                           "K0001 is covered; no prior auth needed for a standard manual wheelchair.")
        deductible = 0.0 if cov.deductible_met else PART_B_DEDUCTIBLE_2026
        cov.cost_estimate = round(deductible + 0.20 * MONTHLY_RENTAL_ALLOWABLE * RENTAL_MONTHS, 0)
        self._set_coverage(CoverageState.COST_ESTIMATED,
                           f"Estimated first-year out-of-pocket ~${cov.cost_estimate:.0f} "
                           f"(Part B deductible + 20% of capped rental).")

    # ---- join + PATIENT + delivery -----------------------------------------
    def _maybe_advance(self):
        if self.case.lifecycle != Lifecycle.COORDINATING:
            return
        if (self.case.order.state == OrderState.VALID and self.case.confirmed_supplier
                and self.case.coverage.state == CoverageState.COST_ESTIMATED):
            self._set_lifecycle(Lifecycle.READY_TO_MATCH,
                                "All resource tracks joined: valid order + confirmed supplier + coverage.")
            self.sched.after(self.clock, 1, "patient.consent_outreach")

    def _patient_consent(self, _):
        msg, meta = brain.draft_patient_update(self.case, "consent")
        self._set_patient(PatientState.AWAITING_INPUT, "Reaching out to the patient for consent.")
        self._ev(Track.PATIENT, EventType.LLM, f"Drafted patient message: “{msg}”",
                 "draft_patient_update", llm=meta)
        ans = self.pat_gw.outreach(self.scenario["patient"])
        if ans == "consents":
            self._set_patient(PatientState.CONSENTED, "Patient understands the cost and consents to proceed.")
            self._set_lifecycle(Lifecycle.SCHEDULING_DELIVERY, "Scheduling delivery with the confirmed supplier.")
            self.sched.after(self.clock, 1, "delivery.confirm")
        elif ans == "declines":
            self._set_patient(PatientState.DECLINED, "Patient declines — can't take on the out-of-pocket cost.")
            self._close_failed("patient declined over cost", escalated=False)
        else:  # unreachable
            self._set_patient(PatientState.UNREACHABLE, "Couldn't reach the patient for consent.")
            self._escalate("patient unreachable for consent")

    def _delivery_confirm(self, _):
        self._set_lifecycle(Lifecycle.DELIVERY_SCHEDULED, "Delivery date confirmed with supplier.")
        msg, meta = brain.draft_patient_update(self.case, "delivery")
        self._ev(Track.PATIENT, EventType.LLM, f"Drafted delivery notice: “{msg}”",
                 "draft_patient_update", llm=meta)
        self._set_patient(PatientState.NOTIFIED_DELIVERY, "Told patient the delivery window.")
        self._set_lifecycle(Lifecycle.CLOSED_DELIVERED, "Case complete — equipment on the way. 🎉")

    def _deadline(self, _):
        if not self.case.lifecycle.terminal:
            self._escalate("case deadline reached while still stalled")

    # ---- terminal helpers ---------------------------------------------------
    def _escalate(self, reason: str):
        if self.case.lifecycle.terminal:
            return
        self.case.escalated = True
        self.case.escalation_reason = reason
        self._set_lifecycle(Lifecycle.ESCALATED, f"Stuck — escalating to a human care advocate.", reason)
        self._set_lifecycle(Lifecycle.CLOSED_FAILED, "Handed off to a human with a full 'what we tried' summary.")

    def _close_failed(self, reason: str, escalated: bool):
        if self.case.lifecycle.terminal:
            return
        self.case.escalated = escalated
        self.case.escalation_reason = reason
        self._set_lifecycle(Lifecycle.CLOSED_FAILED, f"Case closed: {reason}.")


def run_scenario(scenario: dict, log: EventLog) -> Case:
    case = build_case(scenario)
    return Orchestrator(case, scenario, log).run()
