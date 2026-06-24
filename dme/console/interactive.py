"""Interactive (L1 operator) driver — YOU play the phone calls, an AGENT runs the case.

The agentic loop (DESIGN.md §7 L1 + §9-F hybrid): the system presents the next-best-action;
the nurse pastes what the party said; for EVERY track the LLM **proposes the next state**
(`brain.agent_decide`), the **transition map guards it** (`transitions.is_legal`), and if the
LLM is unavailable/illegal we fall back to deterministic rules. So the agent drives all four
tracks (PCP order, supplier, coverage, patient) but can never make an illegal move.

LAYOUT: the nurse-facing copy for every step lives in the `PROMPTS` table (content, kept separate
from logic). The class is a shared CORE section then ONE section per track; each interaction is just
`_do_*` (handle the reply + route) and `_fb_*` (deterministic rule fallback). See ARCHITECTURE.md.
"""
from __future__ import annotations

from ..core import brain, transitions
from ..core.eventlog import EventLog, compact_llm, escalation_summary, scorecard
from ..core.intake import (
    MONTHLY_RENTAL_ALLOWABLE,
    PART_B_DEDUCTIBLE_2026,
    RENTAL_MONTHS,
    _load_directory,
)
from ..core.models import Case, Patient, Supplier
from ..core.states import CoverageState as C
from ..core.states import Lifecycle
from ..core.states import OrderState as O
from ..core.states import PatientState as P
from ..core.states import SupplierState as S
from ..core.states import Track

MAX_NUDGES = 2          # give up on a tentative supplier after 2 silent nudges
MAX_CORRECTIONS = 2     # allow 2 wrong-code reissues, then escalate
MAX_ORDER_RESENDS = 2   # allow 2 lost/unconfirmed order resends, then escalate


# All the nurse-facing copy, one place. `{pcp}` / `{supplier}` are filled at runtime; `phone`,
# `draft`, and `hint` are added per-call by _set_pending. (UI reads kind · title · instruction ·
# input · examples · allow_silent · phone · draft · hint.)
PROMPTS = {
    "pcp_request": {
        "title": "Call {pcp}'s office — request the written order",
        "instruction": "Ask them to issue the signed written order (SWO) for a K0001. Paste what they said.",
        "examples": ["Got it, Dr. Chen will sign it and send it over by Tuesday.",
                     "Hmm, we have no record of that request."],
    },
    "pcp_followup": {
        "title": "Follow up with {pcp}'s office",
        "instruction": "No acknowledgement yet — call back and confirm they have the request. Paste their reply.",
        "examples": ["Yes, found it, it's in Dr. Chen's queue to sign.",
                     "We never received anything, you'll have to resend."],
    },
    "supplier_qualify": {
        "title": "Call {supplier}",
        "instruction": "Ask: accepting new Medicare Part B patients? K0001 in stock? deliver to ZIP 60657? "
                       "accept assignment? — then paste what they said.",
        "examples": ["Yes, we take Medicare and carry the K0001, accept assignment — I'll call back with a date.",
                     "Sorry, we're not taking new Medicare patients.",
                     "We're out of stock on the standard chairs for a few weeks."],
    },
    "supplier_followup": {
        "title": "Follow up with {supplier}",
        "instruction": "Call back for a firm delivery date. Paste their reply — or mark 'no callback'.",
        "allow_silent": True,
        "examples": ["Good news, the K0001 is in stock and scheduled for Friday.",
                     "Actually our stock fell through, we can't fill it."],
    },
    "order_code": {
        "title": "Enter the received order's HCPCS code",
        "instruction": "The signed order from {pcp} has arrived. Enter the HCPCS code printed on it "
                       "(the correct code for a standard manual wheelchair is K0001).",
        "input": "code",
        "examples": ["K0001", "K0003"],
    },
    "patient_consent": {
        "title": "Call Eleanor for consent",
        "instruction": "Read her the drafted message below, then paste her response.",
        "examples": ["Yes please, let's go ahead.", "Oh, $400 is too much for me right now."],
    },
}


class Session:
    # ════════════════════════════════════════════════════════════════════════
    # CORE  —  setup · the one agentic step · dispatch · terminals · snapshot
    # ════════════════════════════════════════════════════════════════════════
    def __init__(self) -> None:
        rows = _load_directory()
        suppliers = [Supplier(id=f"S{i}", name=r["name"], phone=r["phone"],
                              address=r["address"], zip=r["zip"]) for i, r in enumerate(rows)]
        self.case = Case(id="CASE-eleanor", patient=Patient(name="Eleanor Martinez", age=72),
                         equipment_code="K0001", equipment_desc="standard manual wheelchair",
                         pcp_name="Dr. Sarah Chen", pcp_phone="(312) 555-0198", suppliers=suppliers)
        self.log = EventLog()
        self.step = 0
        self.idx = 0
        self.pending: dict | None = None
        self._seed()

    def _rec(self, track, etype, summary, rationale="", to=None, llm=None):
        self.step += 1
        self.log.record(self.step, track, "advocate", etype, summary, rationale,
                        from_state=None, to_state=to, llm=llm)

    def _advance_case(self, lifecycle, summary, rationale=""):
        """Move the overall case to a new Lifecycle and log it. The event's `to` is the enum's own
        value, so it can't drift from the state we just set."""
        self.case.lifecycle = lifecycle
        self._rec("case", "transition", summary, rationale, to=lifecycle.value)

    def _decide(self, track, frm, observation, *, extra=None, fallback):
        """THE recurring move: LLM proposes the next state → map guards it → rules fall back.
        Every `_do_*` handler calls this, then routes on the returned state."""
        res = brain.agent_decide(track, frm, observation, transitions.allowed(track, frm), extra)
        if res is None:
            to, fields, reason = fallback()
            res = {"to": to, "fields": fields or {}, "rationale": reason, "source": "rule", "llm_meta": None}
        if not transitions.is_legal(track, frm, res["to"]):
            res["to"], res["rationale"] = frm, "guard blocked an illegal proposal — holding state"
        tag = "AI agent" if res["source"] == "agent" else "rules"
        self._rec(track.value, "llm", f"Agent: {frm.value} → {res['to'].value}  [{tag}]",
                  res["rationale"], to=res["to"].value, llm=res.get("llm_meta"))
        return res

    def _set_pending(self, kind, *, draft=None, phone=None, **fmt):
        """Build the next pending action from the PROMPTS table (content) + runtime bits."""
        tpl = PROMPTS[kind]
        self.pending = {
            "kind": kind,
            "title": tpl["title"].format(**fmt),
            "instruction": tpl["instruction"].format(**fmt),
            "input": tpl.get("input", "text"),
            "examples": tpl["examples"],
        }
        if tpl.get("allow_silent"):
            self.pending["allow_silent"] = True
        if phone is not None:
            self.pending["phone"] = phone
        if draft is not None:
            self.pending["draft"] = draft

    def respond(self, payload: dict):
        """The nurse submitted a reply → route to the handler for the current pending action."""
        if not self.pending or self.case.lifecycle.terminal:
            return
        {
            "pcp_request": self._do_pcp_request,
            "pcp_followup": self._do_pcp_followup,
            "supplier_qualify": self._do_qualify,
            "supplier_followup": self._do_followup,
            "order_code": self._do_order,
            "patient_consent": self._do_patient,
        }[self.pending["kind"]](payload)

    def _escalate(self, reason):
        self.case.escalated = True
        self.case.escalation_reason = reason
        self._advance_case(Lifecycle.ESCALATED, "Stuck — escalating to a human care advocate.", reason)
        self._advance_case(Lifecycle.CLOSED_FAILED, "Handed off with a full 'what we tried' summary.")
        self.pending = None

    def _close_failed(self, reason):
        self.case.escalation_reason = reason
        self._advance_case(Lifecycle.CLOSED_FAILED, f"Case closed: {reason}.")
        self.pending = None

    def _seed(self):
        """Intake → decide coverage (agentic) → hand the nurse the FIRST action (PCP request)."""
        self._rec("case", "note", "Intake complete: Eleanor Martinez, standard manual wheelchair "
                  "(K0001); verbal order in chart, written order pending.")
        self._advance_case(Lifecycle.COORDINATING, "Begin coordination.")
        self.case.patient.state = P.INFORMED
        self._rec("patient", "transition", "Told patient we're coordinating her equipment.", to="Informed")

        facts = {"eligible": True, "plan": "original", "covered": True, "deductible_met": False}
        self._rec("coverage", "observation", "Pulled Medicare eligibility: Part B active, Original "
                  "Medicare, K0001 is a covered DME benefit.")
        res = self._decide(Track.COVERAGE, C.UNKNOWN,
                           "Medicare Part B is active; plan is Original Medicare; K0001 (standard manual "
                           "wheelchair) is a covered DME item.", fallback=lambda: self._fb_coverage(facts))
        self.case.coverage.state = res["to"]
        if res["to"] != C.ELIGIBILITY_ACTIVE:
            self._escalate(f"coverage blocked: {res['to'].value}")
            return
        self.case.coverage.state = C.ITEM_COVERED
        self._rec("coverage", "transition", "K0001 covered; no prior auth for a standard manual wheelchair.", to="ItemCovered")
        self.case.coverage.cost_estimate = round(PART_B_DEDUCTIBLE_2026 + 0.20 * MONTHLY_RENTAL_ALLOWABLE * RENTAL_MONTHS, 0)
        self.case.coverage.state = C.COST_ESTIMATED
        self._rec("coverage", "transition", f"Estimated first-year out-of-pocket ~${self.case.coverage.cost_estimate:.0f}.", to="CostEstimated")

        self._pending_pcp_request()

    def _supplier_display(self):
        conf = self.case.confirmed_supplier
        s = conf or self.case.suppliers[min(self.idx, len(self.case.suppliers) - 1)]
        return s.name, s.state.value

    def snapshot(self) -> dict:
        sname, sstate = self._supplier_display()
        # the console has no sim clock; the event-step count stands in for "days elapsed".
        sc = scorecard(self.case, self.step, self.log)
        return {
            "events": [[e.sim_ts, e.track, e.type, e.summary, e.to_state, e.rationale, compact_llm(e.llm)]
                       for e in self.log.events],
            "tracks": {"case": self.case.lifecycle.value, "supplier": sstate,
                       "order": self.case.order.state.value, "coverage": self.case.coverage.state.value,
                       "patient": self.case.patient.state.value},
            "supplier_name": sname,
            "pending": self.pending,
            "done": self.case.lifecycle.terminal,
            "outcome": self.case.lifecycle.value,
            "scorecard": sc,
            "escalation": escalation_summary(self.case, self.log) if self.case.escalated else None,
        }

    # ════════════════════════════════════════════════════════════════════════
    # TRACK: COVERAGE  —  decided once at intake (see _seed); no nurse action
    # ════════════════════════════════════════════════════════════════════════
    def _fb_coverage(self, facts):
        if not facts["eligible"]:
            return C.ELIGIBILITY_INACTIVE, {}, "Part B not active"
        if facts["plan"] == "advantage":
            return C.WRONG_PLAN, {}, "Medicare Advantage plan"
        return C.ELIGIBILITY_ACTIVE, {}, "Part B active"

    # ════════════════════════════════════════════════════════════════════════
    # TRACK: PCP ORDER  —  request → follow-up → validate the received order
    #   copy in PROMPTS · handlers: _do_* (handle the reply + route) · _fb_* (rule fallback)
    # ════════════════════════════════════════════════════════════════════════
    def _pending_pcp_request(self):
        self.case.order.state = O.REQUEST_SENT
        self._rec("order", "action", f"Requesting the written order (SWO) from {self.case.pcp_name}'s office.", to="RequestSent")
        self._set_pending("pcp_request", pcp=self.case.pcp_name, phone=self.case.pcp_phone)

    def _do_pcp_request(self, payload):
        text = payload.get("text", "")
        self._rec("order", "observation", f"{self.case.pcp_name}'s office said: “{text}”")
        res = self._decide(Track.ORDER, O.REQUEST_SENT, text, fallback=lambda: self._fb_pcp_request(text))
        self.case.order.state = res["to"]
        if res["to"] == O.ACKNOWLEDGED:
            self._begin_supplier(0)
        else:
            self._set_pending("pcp_followup", pcp=self.case.pcp_name, phone=self.case.pcp_phone)

    # Safe defaults: only an EXPLICIT positive moves the order forward. A non-answer stays
    # Unacknowledged (the bug we hit: "she's not available" must NOT become Acknowledged).
    def _fb_pcp_request(self, text):
        t = text.lower()
        ack = ("got it", "in queue", "in her queue", "received it", "we have it", "we have the request",
               "will sign", "she'll sign", "send it over", "sending it", "found it", "on it")
        if any(k in t for k in ack):
            return O.ACKNOWLEDGED, {}, "office explicitly confirmed it has the request"
        return O.UNACKNOWLEDGED, {}, "no clear confirmation of receipt"

    def _do_pcp_followup(self, payload):
        text = payload.get("text", "")
        self._rec("order", "observation", f"{self.case.pcp_name}'s office said: “{text}”")
        res = self._decide(Track.ORDER, O.UNACKNOWLEDGED, text, fallback=lambda: self._fb_pcp_followup(text))
        self.case.order.state = res["to"]
        if res["to"] == O.ACKNOWLEDGED:
            self._begin_supplier(0)
        elif res["to"] == O.LOST:
            self.case.order.nudge_attempts += 1
            self.case.nudges_sent += 1
            if self.case.order.nudge_attempts > MAX_ORDER_RESENDS:
                self._escalate("PCP order never arrived despite resends")
                return
            self._rec("order", "action", "Order was lost — resending the request.")
            self._pending_pcp_request()
        else:  # UNACKNOWLEDGED — non-answer, still no confirmation; keep trying, don't advance
            self.case.order.nudge_attempts += 1
            self.case.nudges_sent += 1
            if self.case.order.nudge_attempts > MAX_ORDER_RESENDS:
                self._escalate("PCP office never confirmed the order after repeated calls")
                return
            self._rec("order", "action", "Still no confirmation from the office — will call again.")
            self.pending["hint"] = "Non-answer — try the office again (ask for the nurse or records desk)."

    def _fb_pcp_followup(self, text):
        t = text.lower()
        lost = ("no record", "never got", "didn't receive", "did not receive", "lost it", "don't have", "resend")
        ack = ("got it", "in queue", "in her queue", "found it", "we have it", "will sign", "she'll sign",
               "signing", "sending it", "send it over", "ready")
        if any(k in t for k in lost):
            return O.LOST, {}, "office has no record — request was lost"
        if any(k in t for k in ack):
            return O.ACKNOWLEDGED, {}, "office located the request"
        return O.UNACKNOWLEDGED, {}, "non-answer — still no confirmation"

    def _pending_order(self):
        self._set_pending("order_code", pcp=self.case.pcp_name)

    def _do_order(self, payload):
        code = payload.get("text", "").strip().upper()
        self.case.order.code = code
        self.case.order.state = O.RECEIVED
        self._rec("order", "observation", f"Signed order arrived — HCPCS code = {code or '—'}.", to="Received")
        res = self._decide(Track.ORDER, O.RECEIVED,
                           f"The received written order has HCPCS code {code} for a standard manual "
                           f"wheelchair (the correct code is K0001).", fallback=self._fb_order)
        self.case.order.state = res["to"]
        if res["to"] == O.VALID:
            self._rec("order", "transition", "Order validated: correct code + required elements.", to="Valid")
            self._pending_patient()
        else:
            # console counts corrections on the case (feeds scorecard + escalation summary);
            # Order.correction_attempts is the autonomous engine's counter and stays 0 here.
            self.case.corrections_requested += 1
            if self.case.corrections_requested > MAX_CORRECTIONS:
                self._escalate("order could not be corrected")
                return
            self.case.order.state = O.CORRECTION_REQUESTED
            self._rec("order", "transition", f"Asked {self.case.pcp_name}'s office to reissue as K0001.", to="CorrectionRequested")
            self._pending_order()
            self.pending["hint"] = f"Last order had code {code}. Ask the office to reissue as K0001."

    def _fb_order(self):
        ok, issue = brain.validate_order(self.case.order, self.case.equipment_code)
        return (O.VALID if ok else O.INVALID_WRONG_CODE), {}, (issue or "code + elements present")

    # ════════════════════════════════════════════════════════════════════════
    # TRACK: SUPPLIER  —  qualify → follow-up, looping through directory candidates
    #   _begin_supplier · _do_qualify/_fb_qualify · _do_followup/_fb_followup
    #   + search helpers: _confirm · _next_supplier · _nudge_supplier
    # ════════════════════════════════════════════════════════════════════════
    def _begin_supplier(self, idx):
        self.idx = idx
        s = self.case.suppliers[idx]
        s.state = S.CONTACTED_AWAITING
        self.case.suppliers_contacted += 1
        self._rec("supplier", "action", f"Next: call {s.name}.", to="ContactedAwaiting")
        self._set_pending("supplier_qualify", supplier=s.name, phone=s.phone)

    def _do_qualify(self, payload):
        text = payload.get("text", "")
        s = self.case.suppliers[self.idx]
        self._rec("supplier", "observation", f"{s.name} said: “{text}”")
        res = self._decide(Track.SUPPLIER, S.CONTACTED_AWAITING, text,
                           extra={"accepts_assignment": "true if they accept Medicare assignment, false if not, else null"},
                           fallback=lambda: self._fb_qualify(text))
        to = res["to"]
        if to == S.TENTATIVE_YES:
            if res["fields"].get("accepts_assignment") is not None:
                s.accepts_assignment = res["fields"]["accepts_assignment"]
            s.state = S.TENTATIVE_YES
            self._rec("supplier", "transition", f"{s.name} is willing; awaiting a delivery date.", to="TentativeYes")
            self._set_pending("supplier_followup", supplier=s.name, phone=s.phone)
        elif to == S.CONFIRMED:
            self._confirm(s, res["fields"])
        elif to in (S.DECLINED_NOT_ACCEPTING, S.DECLINED_OUT_OF_STOCK, S.DECLINED_OUT_OF_AREA, S.NO_ANSWER):
            s.state = to
            self._rec("supplier", "transition", f"{s.name} can't serve: {res['rationale']}.", to=to.value)
            self._next_supplier()
        else:  # stayed CONTACTED_AWAITING — unclear
            self.pending["hint"] = "Couldn't read that reply — ask them to confirm yes/no clearly."

    def _fb_qualify(self, text):
        r = brain._classify_fallback(text)  # pure rules — the agent's deterministic fallback
        m = {"tentative_yes": S.TENTATIVE_YES, "confirmed": S.CONFIRMED,
             "declined_not_accepting": S.DECLINED_NOT_ACCEPTING,
             "declined_out_of_stock": S.DECLINED_OUT_OF_STOCK,
             "declined_out_of_area": S.DECLINED_OUT_OF_AREA}
        return m.get(r["outcome"], S.CONTACTED_AWAITING), {"accepts_assignment": r.get("accepts_assignment")}, r.get("reason", "")

    def _do_followup(self, payload):
        s = self.case.suppliers[self.idx]
        if payload.get("silent"):
            self._nudge_supplier(s, f"No callback from {s.name} — nudged")
            return
        text = payload.get("text", "")
        self._rec("supplier", "observation", f"{s.name} called back: “{text}”")
        res = self._decide(Track.SUPPLIER, S.TENTATIVE_YES, text,
                           extra={"accepts_assignment": "true/false/null"},
                           fallback=lambda: self._fb_followup(text))
        if res["to"] == S.CONFIRMED:
            self._confirm(s, res["fields"])
        elif res["to"] == S.FELL_THROUGH:
            s.state = S.FELL_THROUGH
            self._rec("supplier", "transition", f"{s.name} can no longer fill it.", to="FellThrough")
            self._next_supplier()
        else:  # stayed TENTATIVE_YES — no firm date
            self._nudge_supplier(s, f"{s.name} — still no firm date, following up")

    def _fb_followup(self, text):
        r = brain._classify_fallback(text)  # pure rules
        if r["outcome"] == "confirmed":
            return S.CONFIRMED, {"accepts_assignment": r.get("accepts_assignment")}, r.get("reason", "")
        if r["outcome"].startswith("declined"):
            return S.FELL_THROUGH, {}, r.get("reason", "")
        return S.TENTATIVE_YES, {}, "no firm delivery date yet"

    def _confirm(self, s, fields):
        if fields.get("accepts_assignment") is not None:
            s.accepts_assignment = fields["accepts_assignment"]
        s.state = S.CONFIRMED
        self._rec("supplier", "transition", f"{s.name} CONFIRMED delivery of the K0001.", to="Confirmed")
        self._pending_order()

    def _next_supplier(self):
        for i in range(self.idx + 1, len(self.case.suppliers)):
            if self.case.suppliers[i].state == S.QUEUED:
                self._rec("supplier", "decision", f"Moving to next supplier: {self.case.suppliers[i].name}.",
                          "choose_next_supplier (directory order; assignment-weighted later)")
                self._begin_supplier(i)
                return
        self._escalate("no enrolled supplier in the directory could serve her")

    def _nudge_supplier(self, s, msg):
        s.nudge_attempts += 1
        self.case.nudges_sent += 1
        self._rec("supplier", "action", f"{msg} (attempt {s.nudge_attempts}).")
        if s.nudge_attempts >= MAX_NUDGES:
            s.state = S.WENT_SILENT
            self._rec("supplier", "transition", f"Gave up on {s.name} after {s.nudge_attempts} attempts.", to="WentSilent")
            self._next_supplier()

    # ════════════════════════════════════════════════════════════════════════
    # TRACK: PATIENT  —  consent → schedule & notify delivery
    # ════════════════════════════════════════════════════════════════════════
    def _pending_patient(self):
        draft, meta = brain.draft_patient_update(self.case, "consent")
        self._rec("patient", "llm", f"Drafted consent message: “{draft}”", "draft_patient_update", llm=meta)
        self.case.patient.state = P.AWAITING_INPUT
        self._set_pending("patient_consent", draft=draft)

    def _do_patient(self, payload):
        text = payload.get("text", "")
        self._rec("patient", "observation", f"Eleanor said: “{text}”")
        res = self._decide(Track.PATIENT, P.AWAITING_INPUT, text, fallback=lambda: self._fb_patient(text))
        to = res["to"]
        if to == P.CONSENTED:
            self.case.patient.state = P.CONSENTED
            self._rec("patient", "transition", "Patient consents to proceed.", to="Consented")
            # Consent was the last gate. The remaining delivery steps are mocked as instant (no real
            # scheduling integration), but each is logged separately to keep the audit trail honest.
            self._advance_case(Lifecycle.SCHEDULING_DELIVERY, "Scheduling delivery with the confirmed supplier.")
            self._advance_case(Lifecycle.DELIVERY_SCHEDULED, "Delivery date confirmed.")
            self.case.patient.state = P.NOTIFIED_DELIVERY
            draft, meta = brain.draft_patient_update(self.case, "delivery")
            self._rec("patient", "llm", f"Drafted delivery notice: “{draft}”", "draft_patient_update", llm=meta)
            self._advance_case(Lifecycle.CLOSED_DELIVERED, "Case complete — equipment on the way.")
            self.pending = None
        elif to == P.DECLINED:
            self.case.patient.state = P.DECLINED
            self._rec("patient", "transition", "Patient declines over cost.", to="Declined")
            self._close_failed("patient declined over cost")
        else:  # CONFUSED / UNREACHABLE / stayed AWAITING_INPUT
            self.case.patient.state = to if to in (P.CONFUSED, P.UNREACHABLE) else P.AWAITING_INPUT
            self.pending["hint"] = "Reply unclear — re-explain the ~$400 cost and ask if she wants to proceed."

    def _fb_patient(self, text):
        r = brain._consent_fallback(text)  # pure rules
        return {"consents": P.CONSENTED, "declines": P.DECLINED}.get(r["decision"], P.AWAITING_INPUT), {}, r.get("reason", "")
