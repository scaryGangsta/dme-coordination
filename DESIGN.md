# DME Back-End Coordination — Design & Working Notes

> Take-home: automate the coordination a care advocate does to get a Medicare patient their
> durable medical equipment (DME), across **supplier / PCP / insurance / patient**.
> Internal working doc: defines a time-boxed **Phase 1**, the full problem space, the **autonomy
> roadmap**, the **interaction contract**, **observability**, a **solution-space** comparison, a
> **free/OSS tech plan**, and what we cut. Acronyms → Appendix B glossary.
>
> **Implementing Phase 1?** The load-bearing sections are **§2, §4, §6, §8, §11** — the rest is
> context / roadmap that answers the brief's "how you decided."
>
> **Phase 1 ships two artifacts:** (1) the autonomous **coordination engine**, and (2) the
> **nurse console** (§7 L1) — the operator UI a care advocate uses to _resolve a live case_: the app
> is the brain + memory + state machine, the nurse is the hands and voice. The scripted scenarios are
> the engine's **test suite**, and double as the "Watch" demo of where autonomy is heading.

---

## 1. The problem, reframed

The brief lists **four coordination surfaces** (supplier research, PCP order, insurance auth,
patient updates). The trap is building four features. They are **four phases of one thing**:

> Advancing a **single case** through a slow, unreliable, asynchronous world where every party
> (supplier, PCP, Medicare, patient) is reachable only by messy channels, and any of them can
> stall, go silent, or answer wrong.

So the core is small: a **case** with explicit state · a **loop + simulated clock** that advances
it and handles waiting/timeouts/nudges/retries (_where every failure mode lives_) · an **advocate
brain** invoked only where judgment or language is needed.

**What's actually being tested** is modeling _async, unreliable coordination_ — so the
**simulated clock and failure injection ARE the product**, not scaffolding.

---

## 2. Phase 1 — definition of done

A **headless Python program** that runs **Eleanor Martinez's single case end-to-end** against
**mocked** parties, driven by a **simulated clock**, printing a **readable case timeline** + a
structured JSON event log.

**Done = all of:**

1. `run.py --scenario {H1, SUP-SILENT, ORD-WRONGCODE, CMP-DEADLOCK}` each runs to a terminal
   state with zero unhandled exceptions;
2. every state transition appears in `events.json` **with a rationale**;
3. the escalation scenario emits a human-readable "what we tried" summary;
4. runs **identically with and without an LLM key** (deterministic-fallback parity);
5. an end-of-run **scorecard** prints (fields locked in §11 → _Phase-1 contracts_);
6. a **nurse can drive a live case to a terminal state in the web console** — the app shows the next
   action, she pastes each party's reply, and an **LLM agent proposes the next state** which the
   transition map guards before the case advances;
7. the scripted scenarios act as **test cases** — each pins a failure mode to a deterministic
   terminal outcome (a `pytest` suite asserts them — **47 tests**, incl. transition-map conformance).

> Success test: a reviewer runs one command, reads the timeline, and understands _exactly what
> the system did and why at each step._

### Decisions locked (from scoping)

| Question      | Phase 1 decision                                                                                                           | Deferred                                         |
| ------------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| Brain design  | autonomous engine = **deterministic FSM**; console = **hybrid agent** (LLM proposes the next state, the FSM map guards it) | multi-agent (coordinator + specialists)          |
| Scope shape   | **End-to-end thin slice**, happy first then edge                                                                           | Remaining edge scenarios                         |
| World realism | **Scripted/randomized** responses                                                                                          | LLM role-plays counterparties                    |
| Stack         | **Python** — CLI **and** a **FastAPI** web console; **pydantic** models, **litellm** LLM client                            | richer FE framework if needed                    |
| Frontend      | **Operator (nurse) web console** + CLI timeline + JSON log                                                                 | richer dashboard; multi-case queue; patient view |

### Cross-cutting assumptions (Phase 1; revisit later)

1. **One item per case** (Eleanor: one K0001 manual wheelchair). Multi-item later.
2. **Original Medicare Part B**, no Medigap. (Medicare Advantage = different rules → later.)
3. **No prior authorization for K0001.** PA is required only for _power_ mobility (Group 3 power
   wheelchairs, e.g. K0856/K0861), not a standard manual wheelchair — so the PA path exists in the
   model only for future power-chair cases.
4. **Cost model** = annual **Part B deductible** first ($283, 2026), then **20% coinsurance**.
   A K0001 is a **capped-rental** item _by default_ (Medicare pays 80% of a monthly rental for up to
   13 months, then title transfers), but the beneficiary may instead **elect lump-sum purchase** (the
   supplier must offer the choice). Phase 1 surfaces capped rental as the default and keeps `purchase`
   as a selectable cost basis.
5. **"Accept assignment" matters.** DME has **no limiting charge**: a non-participating, _non-assigned_
   supplier can bill Eleanor the full amount above Medicare's allowance, on top of the 20%. So
   assignment status is a real selection criterion, not a detail.
6. **DMEPOS Competitive Bidding is in a gap period** (no active rounds as of 2026; standard
   wheelchairs not in the next round) → any enrolled supplier may serve Eleanor. When a CBA is
   active, only contract suppliers in her ZIP may furnish K0001 (future supplier filter).
7. **The directory is the only supplier source**, sparse (name/phone/address only).
8. **Outcomes are eventually structured** — a human enters them (§8 templates) or the LLM parses
   them. The _core_ never assumes a clean API exists.
9. **A human is always available** for escalation; the agent's job is to minimize it.

---

## 3. The four systems and all their states

Four **external actors**, each a sub-track. `normal` · `⚠ failure` · `■ terminal-bad` (→ correction loop or escalation).

### 3.1 Supplier (search-level + per-supplier)

**Search:** `NOT_STARTED → SEARCHING → CANDIDATE_SELECTED → … → CONFIRMED` · ⚠ `CANDIDATES_EXHAUSTED` (■ escalate)
**Enrollment** (what "enrolled" means): active **PTAN** / Medicare supplier number + **DMEPOS accreditation** + surety bond.

| Per-supplier state                                                              | Meaning                                               |
| ------------------------------------------------------------------------------- | ----------------------------------------------------- |
| `QUEUED` → `CONTACTED_AWAITING` → `REACHED`                                     | working the list                                      |
| ⚠ `NO_ANSWER`                                                                   | voicemail → callback                                  |
| ⚠ `DECLINED_NOT_ACCEPTING` / `_OUT_OF_STOCK` / `_OUT_OF_AREA` / `_NOT_ENROLLED` | can't serve → next                                    |
| `ACCEPTS_ASSIGNMENT` (participating) vs. ⚠ `NON_ASSIGNED_COST_RISK`             | cost lever (assumption #5) — weight down non-assigned |
| `TENTATIVE_YES`                                                                 | yes + ETA                                             |
| ⚠ `WENT_SILENT` (yes then quiet) / ⚠ `FELL_THROUGH` (confirmed then cancels)    | → nudge / reopen                                      |
| `CONFIRMED` → `DELIVERED`                                                       | committed → delivered                                 |

### 3.2 PCP / Written order (the artifact = an **SWO**, communicated as a **WOPD**)

`NOT_REQUESTED → REQUEST_SENT → ACKNOWLEDGED → IN_PROGRESS → RECEIVED → VALID`
⚠ `UNACKNOWLEDGED` (fell in a hole) · ⚠ `STALLED` · ⚠ `LOST` · ⚠ `INVALID_WRONG_CODE` (K0003≠K0001) ·
⚠ `INVALID_MISSING_INFO` (missing SWO element / F2F / WOPD timing) · `CORRECTION_REQUESTED` · ■ `REFUSED`

### 3.3 Insurance / Medicare

`UNKNOWN → ELIGIBILITY_ACTIVE → ITEM_COVERED → DEDUCTIBLE_CHECKED → COST_BASIS_SET(rental|purchase) → CODING_VALIDATED → COST_ESTIMATED`
⚠ `WRONG_PLAN` (Medicare Advantage) · ■ `ELIGIBILITY_INACTIVE` · ■ `ITEM_NOT_COVERED` ·
⚠ `ABN_REQUIRED` (coverage uncertain) · `PA_*` states **retained for future power-mobility only — not on Eleanor's path** (assumption #3).

### 3.4 Patient

`INFORMED → AWAITING_INPUT → RESPONSIVE → CONSENTED → NOTIFIED_DELIVERY → CONFIRMED_RECEIPT`
⚠ `UNREACHABLE` · ⚠ `CONFUSED` · ⚠ `ABN_PRESENTED → ABN_ACKNOWLEDGED` · ■ `DECLINED` (can't afford share) · ■ `DISENGAGED`

---

## 4. Case lifecycle (the deterministic backbone)

High-level case state = the **auditable backbone** (never the LLM). The three _resource_ tracks
(supplier, order, coverage) run as _logical_ concurrency inside `Coordinating` and **join** at
`ReadyToMatch`; patient **consent** — solicited once the real cost is known — is the final gate
into `SchedulingDelivery`. (Concurrency & idempotency mechanics → §11.)

The full per-track **legal-transition map is `dme/transitions.py`** — the single source of truth.
The autonomous engine follows it deterministically; the agentic console lets the **LLM propose** the
next state and uses the map to **guard** every proposal (§10).

```mermaid
stateDiagram-v2
    [*] --> IntakeComplete
    IntakeComplete --> Coordinating
    Coordinating --> ReadyToMatch: order==VALID AND supplier==CONFIRMED AND coverage==COST_ESTIMATED
    Coordinating --> Escalated: any track terminal-bad OR stalls past thresholds
    ReadyToMatch --> SchedulingDelivery: patient==CONSENTED
    SchedulingDelivery --> DeliveryScheduled
    SchedulingDelivery --> Coordinating: scheduling failed → rework
    DeliveryScheduled --> ClosedDelivered
    Escalated --> ClosedFailed
    Escalated --> Coordinating: human unblocks (future)
    ClosedDelivered --> [*]
    ClosedFailed --> [*]
```

### Time model — the simulated clock (and why "3 hours" is unrelated)

Getting Eleanor her wheelchair takes **days to weeks in real life**, and most of that is _waiting_
— for a supplier callback, for the signed order. The product's key behaviors are _about_ that
waiting: "2 days, no callback → nudge"; "a week → escalate." **Time is the medium, not a detail** —
the failure modes only exist because time passes.

A demo can't make a reviewer wait real days. So `now` is just a **number** the program keeps
("sim-day 0"). Nothing sleeps. When the system must wait, it records _"at sim-day 2, check the
callback"_ on a schedule (a heap of `(fire_at, action)`). To advance time the engine **jumps `now`
to the next scheduled item** and runs it (which may schedule more). Days replay in milliseconds,
identically every run.

> Mental model: **a to-do list with due-dates you can fast-forward.** Tiny to build (a number + a
> heap); in production it's swapped for **real durable timers** (Temporal / Step Functions, §9-D)
> with the coordination logic unchanged. It is the only honest way to both _show_ and _test_
> time-based behavior without waiting days.

**Three independent timescales — keep them separate.** Phase 1 is _the most credible product slice
we can build in a 3-hour budget_ — **not** a demo that runs for 3 hours.

| Timescale                  | What it is                                      | Magnitude                |
| -------------------------- | ----------------------------------------------- | ------------------------ |
| **Build time**             | how long _we_ spend coding Phase 1              | **3 hours** (our budget) |
| **Simulated process time** | the patient's real journey the case represents  | days–weeks               |
| **Demo runtime**           | how long the program runs to print the timeline | milliseconds             |

---

## 5. Scenario catalog

A scenario is **the set of answers each party gives at each interaction point** — i.e. a path
through the state space. Scenarios are the **test suite**: each pins a failure mode to a
deterministic terminal outcome. The _same_ scenario can drive three consumers — **(1)** an automated
test runner (assert the terminal state), **(2)** the autonomous **Watch** demo (replayed on the sim
clock), **(3)** the live **nurse console** (a human pastes the answers). `★` = built in Phase 1.

| Group    | ID                                                              | What happens                                                                  | System behavior                                                                                                                  |
| -------- | --------------------------------------------------------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Happy    | ★ `H1`                                                          | clean order + first supplier confirms (assignment-accepting) + clean coverage | straight to delivery                                                                                                             |
|          | `H2`                                                            | first few suppliers decline cleanly; Nth confirms                             | search advances candidate-by-candidate                                                                                           |
| Supplier | `SUP-NOACCEPT` / `-OOS` / `-AREA`                               | declines                                                                      | next candidate                                                                                                                   |
|          | `SUP-NONASSIGNED`                                               | only non-assigned supplier available                                          | surface higher cost → patient consent or keep searching                                                                          |
|          | `SUP-NOANSWER`                                                  | voicemail                                                                     | callback → next                                                                                                                  |
|          | ★ `SUP-SILENT`                                                  | tentative yes → silent                                                        | nudge w/ backoff → abandon → next                                                                                                |
|          | `SUP-FELLTHROUGH`                                               | confirmed → cancels                                                           | reopen search                                                                                                                    |
|          | `SUP-EXHAUSTED`                                                 | none can serve                                                                | ■ escalate                                                                                                                       |
|          | `SUP-CBA-RESTRICTED` _(roadmap)_                                | active competitive-bidding area                                               | filter to contract suppliers only                                                                                                |
| Order    | `ORD-UNACK` / `-STALLED` / `-LOST`                              | request stuck                                                                 | nudge → resend → received                                                                                                        |
|          | ★ `ORD-WRONGCODE`                                               | returns K0003 not K0001                                                       | validate catches → correction loop                                                                                               |
|          | `ORD-MISSINGINFO`                                               | missing SWO element / F2F / WOPD timing                                       | request addendum                                                                                                                 |
|          | `ORD-REFUSED`                                                   | PCP won't sign                                                                | ■ escalate                                                                                                                       |
| Coverage | `COV-ABN` _(roadmap)_                                           | coverage uncertain (thin docs / borderline necessity)                         | coverage flags `ABN_REQUIRED` → supplier issues **ABN** → patient `ABN_PRESENTED→ABN_ACKNOWLEDGED` → consent-with-ABN or decline |
|          | `COV-INACTIVE` / `-NOTCOVERED`                                  | hard blocks                                                                   | ■ escalate / loop                                                                                                                |
|          | `COV-ADVANTAGE`                                                 | actually Medicare Advantage                                                   | branch → escalate (Phase 1)                                                                                                      |
|          | `COV-PA-REQUIRED` _(future, power mobility only — not Eleanor)_ | power chair needs PA                                                          | submit → await → approve                                                                                                         |
| Patient  | `PAT-UNREACHABLE` / `-DISENGAGED`                               | goes quiet                                                                    | retry → escalate                                                                                                                 |
|          | `PAT-CONFUSED`                                                  | doesn't get cost (deductible + monthly coinsurance)                           | clarify → consent                                                                                                                |
|          | `PAT-DECLINES`                                                  | can't afford share                                                            | ■ close / explore assistance                                                                                                     |
| Compound | `CMP-MULTI`                                                     | wrong code AND supplier silent                                                | both tracks concurrently                                                                                                         |
|          | ★ `CMP-DEADLOCK`                                                | everything stalls                                                             | ■ escalate w/ full "what we tried" summary                                                                                       |

**Phase 1 builds 7 scenarios** — the core four (`H1`, `SUP-SILENT`, `ORD-WRONGCODE`, `CMP-DEADLOCK`)
plus `SUP-DECLINE-CHAIN`, `ORD-LOST`, `PAT-DECLINES` — all asserted by the `pytest` suite.

---

## 6. Failure modes → mechanism (the core IP)

Every failure mode reduces to: **schedule a follow-up, observe, nudge with backoff, then
abandon-and-reroute or escalate.** Thresholds are config so the demo runs fast.

| Failure mode                 | Detection                                | Engine response                                      |
| ---------------------------- | ---------------------------------------- | ---------------------------------------------------- |
| Supplier can't serve         | gateway `DECLINE`                        | mark declined → next candidate                       |
| Only non-assigned supplier   | assignment flag = No                     | surface cost risk → patient consent / keep searching |
| Supplier yes then silent     | follow-up tick, no confirmation          | nudge (attempt++); after N → next                    |
| Order falls in a hole        | no ACK within SLA                        | nudge; after N resend; after M escalate              |
| Order is wrong               | `validate_order`: code/SWO element fails | correction loop until valid or escalate              |
| Coverage uncertain           | coverage check ambiguous                 | trigger **ABN** path → patient consent or escalate   |
| Coverage denied / ineligible | hard `NOT_COVERED`/`INACTIVE`            | ■ escalate                                           |
| Patient declines for cost    | `PAT-DECLINES`                           | explore assistance → ■ close                         |
| Patient goes quiet           | required ack missing                     | retry on backoff; proceed-with-note or escalate      |

---

## 7. The automation spectrum — where humans plug in

Autonomy is a **dial, not a switch**. Crucial property: **the core (state machine + event log +
scheduler + brain) is identical at every level.** What changes is only (a) the **gateway
implementation** (who/what contacts the actor) and (b) the **brain's authority** (recommend vs.
act). Climbing = swapping the gateway + raising authority, _not_ rebuilding.

| Lvl    | Name                                    | Makes contact                         | Parses response                            | Decides next | Drafts comms                                 | Human's job               |
| ------ | --------------------------------------- | ------------------------------------- | ------------------------------------------ | ------------ | -------------------------------------------- | ------------------------- |
| L0     | Manual (today)                          | Human                                 | Human                                      | Human        | Human                                        | everything                |
| **L1** | **System-of-record + next-best-action** | Human (nurse)                         | **Templates (§8)** — form = classifier     | **App**      | App drafts, human sends                      | the _hands & voice_       |
| L2     | Co-pilot                                | Human                                 | **App** (speech→text + LLM onto §8 schema) | App          | App drafts, human approves                   | speak + approve           |
| L3     | Supervised autonomy                     | **App** (voice AI / portal RPA)       | App                                        | App          | App sends (auto low-risk, approve high-risk) | supervise exception queue |
| L4     | Full multi-agent                        | App (coordinator + specialist agents) | App                                        | App          | App                                          | oversight & audit only    |

**L1 is where the product starts — and it's what Phase 1 builds** (the operator console, §11 / §14). The nurse is the actuator; our app is the **brain, memory,
scheduler**: who to call next + what to ask (§8), suppliers **one at a time**, capture structured
response, compute next step, fire nudges, draft order + patient messages for approval. The human
only does the **messy human interaction**.

**L4 end-state**: a **Coordinator agent** + **specialist agents** (Supplier / Order / Coverage /
Patient), microservices-style, parallel, each improvable, escalating only on true edge cases.

> **UI — built in Phase 1.** L1–L2 need a **nurse/operator UI** (next-best-action + contact prompt +
> response capture) — the first real _product_ surface. Phase 1 builds a working version
> (`web/index.html` + `server.py`, §11/§14): the nurse picks _Interactive_, the console names who to
> call and what to ask, she pastes each reply, and an **LLM agent proposes the next state** (guarded by the transition map) to advance the case.
> The _Watch_ mode replays the test scenarios on the sim clock alongside it.

---

## 8. Interaction contract — templated Q&A per touchpoint

Templates attach to **interaction points** (the moments we contact an actor), not every state.
Each answer maps **deterministically to a transition** — so the form _can be_ the classifier (no
LLM), and the _same schema_ is asked by the voice agent at L3 and owned by a specialist agent at L4.
Define once → protocol for every level. _(As built, the console goes further than pure L1: the nurse
pastes the reply as **free text** and an **LLM agent proposes the next state** (`brain.agent_decide`),
constrained to this schema's legal transitions and guarded by `dme/transitions.py`, with keyword rules
as the fallback. So the contract below is at once the form, the agent's choice-set, and the guardrail.)_

**`INT-SUP-QUAL` — supplier qualification**
| Question | Options | → transition |
|---|---|---|
| Reached someone? | Reached / No answer / Callback / Wrong # | no-answer → `NO_ANSWER` (callback) |
| Accepting new Medicare Part B patients? | Yes / No | No → `DECLINED_NOT_ACCEPTING` |
| Stock K0001 (standard manual wheelchair)? | In stock / Out / Can order (lead **\_) / Don't carry | Out/Don't → `DECLINED_OUT_OF_STOCK` |
| Serve ZIP `\_\_\_**`? | Yes / No | No → `DECLINED_OUT_OF_AREA`|
| **Accept Medicare assignment for K0001?** | Yes (participating) / No (non-assigned) | No → flag`NON_ASSIGNED_COST_RISK`, weight down |
| Earliest delivery date? | date / unknown | feeds ETA |
| Outcome | Tentative yes / Declined / Callback | all-green → `TENTATIVE_YES` + "will confirm by \_\_\_" |

**`INT-SUP-FOLLOWUP` — supplier nudge (after silence)**
| Question | Options | → transition |
|---|---|---|
| Reached? | Reached / Voicemail | voicemail → re-nudge (attempt++) |
| K0001 delivery still on track? | Confirmed (date) / Delayed (new date) / Can't fulfill / Still checking | confirmed → `CONFIRMED`; can't → `FELL_THROUGH` → next |

**`INT-PCP-REQUEST` — request the written order (SWO)**
| Question | Options | → transition |
|---|---|---|
| Reached / channel? | Front desk / Nurse / Portal / Voicemail / Fax | — |
| Confirmed receipt of the request? | Yes (in queue) / No / Unsure | Yes → `ACKNOWLEDGED` |
| Verbal order in chart confirmed? | Yes / No / Will check | informs validity |
| Expected turnaround for signed SWO? | date / unknown | sets SLA timer |
| Reference / ticket # | text | traceability |

**`INT-PCP-FOLLOWUP` — order nudge**
| Question | Options | → transition |
|---|---|---|
| Status of the signed SWO? | Signed (sending) / In progress / Not started / No record | no-record → `LOST` (resend); signed → `RECEIVED` |

**`INT-ORDER-VALIDATE` — validate a received order against the six SWO elements + WOPD** (app-led)
| Question | Options | → transition |
|---|---|---|
| Beneficiary name / **MBI** present? | Yes / No | No → `INVALID_MISSING_INFO` |
| Item description present & = "standard manual wheelchair"? | Yes / No | No → `INVALID_WRONG_CODE` |
| **HCPCS = K0001?** | Yes / No (code = \_\_\_) | No → `INVALID_WRONG_CODE` → `CORRECTION_REQUESTED` |
| **Quantity** present (or explicitly N/A)? | Yes / N/A / No | No → `INVALID_MISSING_INFO` |
| Treating practitioner **name + NPI** present? | Yes / No | No → `INVALID_MISSING_INFO` |
| **Order date** present? | Yes / No | No → `INVALID_MISSING_INFO` |
| Practitioner **signature** present? | Yes / No | No → `INVALID_MISSING_INFO` |
| **F2F** encounter in chart, order within 6 mo of it **AND before delivery** (WOPD)? | Yes / No | No → `INVALID_MISSING_INFO` |
| (all yes) | → `VALID` | |

**`INT-COVERAGE` — eligibility, coverage, cost**
| Question | Options | → transition |
|---|---|---|
| Part B active? | Yes / No | No → ■ `ELIGIBILITY_INACTIVE` |
| Plan type? | Original Medicare / Advantage | Advantage → ⚠ `WRONG_PLAN` |
| K0001 covered? | Yes / No | No → ■ `ITEM_NOT_COVERED` |
| Prior auth required? | **No for K0001** (PA = Group 3 power wheelchairs, e.g. K0856/K0861) | n/a this case |
| Annual Part B deductible met? | Yes / No ($283 remaining, 2026) | feeds cost |
| Cost basis | **Capped rental** (13-mo 80/20 → ownership) / Purchase | feeds cost |
| Coverage certain, or ABN needed? | Certain / Uncertain | uncertain → ⚠ `ABN_REQUIRED` |

**`INT-PATIENT` — outreach (status / consent / cost)**
| Question | Options | → transition |
|---|---|---|
| Reached? | Reached / Voicemail / No answer | not reached → ⚠ `UNREACHABLE` |
| Understood plan & cost (deductible + 20% monthly rental coinsurance)? | Yes / Needs clarification | needs → ⚠ `CONFUSED` |
| (if ABN) Acknowledges potential full liability? | Yes / No | Yes → `ABN_ACKNOWLEDGED` |
| Consent to proceed? | Yes / No / Undecided | Yes → `CONSENTED`; No → ■ `DECLINED` |
| Preferred delivery window? | text | feeds scheduling |

**`INT-DELIVERY` — schedule & confirm**
| Question | Options | → transition |
|---|---|---|
| Delivery date confirmed with supplier? | Yes (date) / No | Yes → `DeliveryScheduled` |
| Patient notified of window? | Yes / No | → `NOTIFIED_DELIVERY` |
| (post) Patient confirms receipt? | Yes / No / Issue | Yes → `CONFIRMED_RECEIPT` → `ClosedDelivered` |

---

## 9. Solution space — every way to build this

Stars relative (★–★★★).

| #   | Approach                                          | Auditable | Flexible | Build now | Prod-scale | HC-safety | Verdict                       |
| --- | ------------------------------------------------- | --------- | -------- | --------- | ---------- | --------- | ----------------------------- |
| A   | **FSM + LLM at nodes**                            | ★★★       | ★        | low       | ★★         | ★★★       | **Phase 1 choice**            |
| B   | Autonomous agent + tools (ReAct)                  | ★         | ★★★      | low       | ★          | ★         | prototype only                |
| C   | Multi-agent (coordinator + specialists)           | ★★        | ★★★      | high      | ★★★        | ★★        | **L4 end-state**              |
| D   | Durable workflow engine (Temporal/Step Functions) | ★★★       | ★★       | high      | ★★★        | ★★★       | **prod infra target**         |
| E   | Pure rules / RPA, no LLM                          | ★★★       | ✗        | med       | ★          | ★★★       | L1 ceiling, too brittle       |
| F   | Hybrid: LLM proposes, FSM guards                  | ★★★       | ★★       | med-high  | ★★★        | ★★★       | **built — the console brain** |

- **A** — predictable, auditable, safe, deterministic demo; rigid (new path = edit FSM). _Chosen: minimal honest core, a strict subset of D+F — nothing here is thrown away._
- **B** — flexible, fast; non-deterministic, **bad at timing** (the nudge/SLA logic that is the actual hard part), hard to audit. _Backbone rejected._
- **C** — clean separation, parallel; overkill now, emergent failures. _Right destination, wrong start._
- **D** — durable timers/retries/long-running state **for free** — exactly this problem's shape; heavy infra for a demo. **_Long-run infra target._** Our `Clock+Scheduler+EventLog` is a dependency-free miniature of it.
- **E** — deterministic, cheap; can't handle unstructured language (the whole point). _L1 ceiling._
- **F** — flexible **and** safe (LLM proposes, the `transitions.py` map guards). **_Built: the console's `agent_decide` brain_** — the agent decides every track's next state, the map blocks any illegal move, rules back it up with no key.

**Long-run optimum = D hosting F (already running in the console), decomposed into C at scale.** The migration is clean _because_
of two Phase-1 choices: the **gateway interface boundary** and the **event log as source of
truth**. Phase 1 is the seed of the end-state, not a detour.

---

## 10. Where AI is used (and where it is deliberately not)

The console is **agentic**: for every track the **LLM proposes the next state** and the transition
map guards it. The autonomous engine keeps deterministic transitions (it's the test reference).

| Node                                      | Job                                                                                                                      | How                                                                                                                               | Why an LLM                                                         |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| `agent_decide`                            | **for each track** (supplier · PCP order · coverage · patient): current state + observation → **propose the next state** | LLM picks from the _legal_ next states only (`transitions.py`); `is_legal()` guards; **rule fallback** with no key / illegal pick | reads messy free-text replies and makes the judgment a regex can't |
| `classify_response` / `_consent_fallback` | the rule fallback: free-text → outcome                                                                                   | keyword rules                                                                                                                     | deterministic backstop for `agent_decide`                          |
| `validate_order`                          | received order vs SWO intent → issue?                                                                                    | code/element rules (the agent's fallback for the order track)                                                                     | catches the wrong-code / missing-element cases                     |
| `draft_patient_update`                    | compose the patient message (consent + delivery)                                                                         | LLM, template fallback                                                                                                            | empathy, plain language                                            |

**Deliberately NOT the LLM (the guardrails):** the **transition map** (what's legal), the **scheduler /
timeouts**, and the **cost arithmetic** — all deterministic. The agent may _propose_, but an illegal
move is rejected and logged. That's how the console is agentic **and** auditable.

> Every LLM call is **optional with a deterministic fallback**, so the demo runs end-to-end
> **without an API key** (the tests pin that fallback). The LLM enriches; it is never a hard
> dependency. (Also a PHI control — §13.) Each node picks its own model (`llm.model_for`,
> env-overridable `GROQ_MODEL_*`) — better fit per task, and it spreads Groq's per-model rate limits.

---

## 11. Architecture

```
+-------------------+        +------------------------+
|   Scenario config |  --->  |     Orchestrator       |   advance tick:
| (who answers how, |        |  (lifecycle + tracks)  |   - run actionable tracks
|  delays, failures)|        +-----------+------------+   - fire scheduled follow-ups
+-------------------+                    |                - check join / escalate
                                         v
            +------------+   +-----------+-----------+   +------------------+
            |   Clock    |   |        Brain          |   |   World gateways |
            | (sim time) |   | classify / validate / |   | SupplierGateway  |
            +------------+   | draft / choose  (LLM  |   | PCPGateway       |
            +------------+   |  optional + fallback) |   | MedicareGateway  |
            | Scheduler  |   +-----------------------+   | PatientGateway   |
            | (timers)   |                               +--------+---------+
            +------------+                                        |
                    \________________  EventLog  ________________/
                                  (append-only, source of truth)
                                         |
                                  +------v-------+
                                  |   Renderer   |  pretty CLI timeline + events.json
                                  +--------------+
```

Two load-bearing choices (§9): the **gateway interface boundary** (the seam autonomy increases
along) and the **event log as source of truth** (auditable, replayable, UI-ready, _and the
substrate for all observability in §12_).

**Concurrency model (logical, not threads).** "Concurrent tracks" means cooperative advancement
on a virtual clock, single-threaded — no `asyncio`. Each tick the orchestrator (1) fires due
timers in sim-time order, then (2) advances each actionable track **in a fixed track order**,
with a defined **tie-break for same-timestamp events**, so runs are fully reproducible (e.g. two
tracks completing on the same tick → the join fires deterministically).

**Determinism & auditability (built); idempotency (roadmap).** Built: transitions are **guarded by the
explicit map** — an illegal move is rejected and the state held — and the engine is **deterministic**,
so the same scenario yields an identical event stream every run (a test asserts this). The
**append-only event log is the source of truth** — the timeline, scorecard, and "what we tried"
summary are all projections over it. _Not_ built yet: true **idempotency keys** on events/actions, an
**event-sourcing reducer** that rebuilds state by folding the log, and durable dedup / exactly-once
delivery / dead-letter — deferred, since a single in-memory case needs none of it.

### Project layout

```
dme-coordination/
  dme/core/        SHARED — states · models · transitions (the FSM map) · eventlog · clock
                   · brain (agent_decide + fallbacks) · llm (Groq) · intake (directory + cost basis)
  dme/autonomous/  SIM ENGINE (deterministic, the test/demo reference)
                   — orchestrator (tick loop) · gateways (mocked world) · scenarios · render (CLI)
  dme/console/     THE PRODUCT (agentic) — interactive (nurse session; agent_decide drives every track)
  server.py        web entry — serves web/index.html + JSON API (Watch + Interactive)
  run.py           CLI entry (autonomous scenarios)
  web/index.html · tests/ (pytest) · data/ · *.md
```

The split mirrors the architecture: **`core`** is shared, **`autonomous`** is the deterministic
sim engine (tests/Watch), **`console`** is the agentic product. Neither engine imports the other
— shared bits (directory loader, cost constants) live in `core/intake.py`.
**Two engines, one core.** `orchestrator.py` (autonomous, sim clock, **deterministic** — the test
reference) and `interactive.py` (nurse console, **agentic** — `agent_decide` drives every track,
map-guarded) share the same states, transition map, brain, and event log. Both are covered by
`pytest` (47 tests, incl. a conformance check that the engine only ever makes _legal_ transitions).
Making the autonomous engine agentic too — so _Watch_ also runs the LLM — is the next step.

### Technology & libraries (free-first)

> Everything free / OSS. Every LLM call is optional with a deterministic fallback, so the repo
> **runs with zero keys and zero external services**; a free LLM is purely additive.

**Free LLMs — yes, they work.** The LLM nodes (§10) are small, bounded tasks even small models
handle. Three tiers: **(default) no LLM** — deterministic fallbacks, always runs · **(showcase)
hosted free key** — Groq or Google Gemini Flash · **(offline) Ollama** (`llama3.2`/`qwen2.5`).

| Concern               | Phase-1 pick (free/OSS)                   | Alternatives                            | Notes                                  |
| --------------------- | ----------------------------------------- | --------------------------------------- | -------------------------------------- |
| Language              | Python 3.11+                              | —                                       | matches prod                           |
| Models + validation   | **pydantic v2**                           | stdlib `dataclasses`                    | also validates LLM JSON                |
| State machine         | **hand-rolled** (Enum + transition table) | `transitions`, `python-statemachine`    | hand-roll = transparent + auditable    |
| Sim clock + scheduler | **hand-rolled virtual clock + `heapq`**   | `simpy`                                 | sim time, not wall clock               |
| LLM client            | **`litellm`** (provider-agnostic)         | `groq`, `google-generativeai`, `ollama` | one string swaps free providers        |
| Structured LLM output | **`instructor` + pydantic**               | manual JSON + retry                     | validated models, auto-retry           |
| Terminal rendering    | **`rich`**                                | stdlib `print`                          | the timeline _is_ the demo             |
| CLI args              | stdlib `argparse`                         | `typer`                                 | `run.py --scenario H1`                 |
| CSV                   | stdlib `csv`                              | pandas (overkill)                       | tiny file                              |
| Config / secrets      | `python-dotenv`                           | env vars                                | optional LLM key                       |
| Tests                 | `pytest` (if time)                        | —                                       | deterministic scenarios → easy asserts |
| Concurrency           | **none — synchronous + sim clock**        | `asyncio`                               | logical concurrency only (above)       |

**Deferred (free, not Phase 1):** `temporalio` (durable workflow, D), `Streamlit`/`React` (richer UI),
`LangGraph` (F), `CrewAI`/`AutoGen`/`pydantic-ai` (multi-agent, C), `Celery`+Redis (queues).

> **As built:** runtime deps are **pydantic** (models + request validation), **FastAPI + uvicorn**
> (the web API), and **litellm** (provider-agnostic LLM client; default Groq) — see `requirements.txt`.
> The **state machine, simulated clock, event log, and CLI renderer stay hand-rolled** on purpose:
> they're the core logic and read clearer explicit than behind a framework. (`instructor`, `rich`,
> `typer`, `python-dotenv` from the table are easy adds, not used yet.)

### Phase-1 contracts (constants · schemas · fallbacks)

Everything an implementer needs that the prose above leaves implicit. **Defaults are
scenario-overridable.**

**Thresholds** (sim-days unless noted):
| Knob | Default | Scenario |
|---|---|---|
| supplier silence → nudge interval | +2 | `SUP-SILENT` |
| supplier max nudges → abandon → next | 2 | `SUP-SILENT` |
| order ACK SLA | 3 | `ORD-*` |
| order resend after | 2 un-acked nudges | `ORD-*` |
| order escalate after | 3 nudges **or** 10 days | `ORD-*` |
| correction round-trips → escalate | 2 | `ORD-WRONGCODE` |
| per-case deadline (dead-case → escalate) | 14 | `CMP-DEADLOCK` |
| candidate exhaustion → escalate | 0 `QUEUED` left | `SUP-EXHAUSTED` |

**Event schema** (the append-only log; as built):
`seq:int · sim_ts:float(day) · track:{supplier|order|coverage|patient|case} · actor ·
type:{action|observation|decision|transition|llm|note} · summary:str · rationale:str · from_state ·
to_state · payload:dict · llm:{model,tokens,latency_ms,fallback_used}|null`
(add `case_id` + an `idempotency_key` when it goes multi-case / durable.)

**Scenario-config format** — a declarative dict keyed by `interaction_point`. Worked `SUP-SILENT`:

```python
SUP_SILENT = {
  "seed": 42,
  "suppliers": {                      # directory order = call order
    "S1": {"INT-SUP-QUAL":     {"answer": "tentative_yes", "delay_days": 1},
           "INT-SUP-FOLLOWUP": {"answer": "silent"}},                 # never confirms → nudges fire
    "S2": {"INT-SUP-QUAL":     {"answer": "tentative_yes", "delay_days": 1, "accepts_assignment": True},
           "INT-SUP-FOLLOWUP": {"answer": "confirmed", "delivery_day": 7}},
  },
  "pcp":      {"INT-PCP-REQUEST": {"answer": "acknowledged", "turnaround_days": 2},
               "order": {"code": "K0001", "valid": True}},
  "coverage": {"eligible": True, "plan": "original", "covered": True, "deductible_met": False},
  "patient":  {"INT-PATIENT": {"answer": "consents", "delay_days": 1}},
}
```

**Scorecard contract** (locked fields): `outcome:{ClosedDelivered|ClosedFailed} · sim_days_elapsed ·
suppliers_contacted · nudges_sent · corrections_requested · escalated:{bool,reason} · est_patient_cost`.

**Escalation "what we tried" summary** — a **deterministic projection over the event log (no LLM)**:
per track → `{attempts, last_state, last_rationale, blocking_reason}`, then a one-line case verdict.
Pure function of the event stream → testable.

**Deterministic fallbacks for the §10 LLM nodes** (so the demo runs with no key):
| Node | Fallback (no key / illegal proposal) |
|---|---|
| `agent_decide` (per track) | the rule classifiers below pick the next state instead — the **same map guard** still applies |
| `validate_order` | rules only: `code==K0001` + SWO-element presence checks |
| `choose_next_supplier` | next un-tried supplier in **directory order** today (assignment-weighted ranking is a roadmap item) |
| `draft_patient_update` | fixed template strings (LLM rewrites them when a key is present) |
| `classify_response` / `_consent_fallback` | keyword rules when no key; the autonomous scenarios feed canned utterances, the console feeds the nurse's free text — both classify to the same outcomes |

---

## 12. Observability — logging, metrics, alarms, triggers

**The event log IS the log.** Every action/observation/decision/transition is already an
append-only event (case_id, track, actor, sim-timestamp, payload, **+ rationale**) — business
metrics are _projections over the stream_, not a bolted-on system.

**Logging:** _audit trail_ (every transition **with its why** — the healthcare audit requirement

- replay), and _engineering logs_ (per gateway call latency/ok-fail; per LLM call model/tokens/
  cost/latency/**fallback-used?**; scheduler ticks) — every line keyed `case_id + track + step`.

| Business metrics (product + data moat)                                           | Engineering metrics                                 |
| -------------------------------------------------------------------------------- | --------------------------------------------------- |
| time-to-delivery; per-stage durations                                            | cases/day, active cases, queue depth/track          |
| escalation rate + reason distribution                                            | gateway latency & error rate per integration        |
| nudges/case; wrong-code rate per PCP                                             | LLM cost/case, tokens/case, **fallback rate**       |
| **per-supplier: response / yes / silence / fell-through / on-time / assignment** | scheduler health: overdue follow-ups, missed timers |
| patient reachability / consent / decline-for-cost                                | classification-confidence distribution (L2+)        |

**Alarms** (triggers that page a human): case SLA breach · escalation/decline/wrong-code spike
(systemic — e.g. stale directory) · gateway down / error spike · LLM cost or fallback spike ·
**dead-case detector** (no activity for X).

**Triggers** (first-class — the scheduler + transition guards _are_ the trigger system):
_time_ (follow-up due → nudge) · _state_ (terminal-bad → escalate+notify) · _threshold_ (attempts
exhausted → reroute/escalate) · _join_ (preconditions met → schedule delivery) · _data-feedback_
(supplier confirmed/delivered → update reliability score → feeds `choose_next_supplier`).

> Observability **scales with autonomy**: L3+ needs every autonomous action logged with rationale,
> guardrail-trip logs, human-override logs, and confidence thresholds routing low-confidence
> decisions to a human. The **per-supplier "data moat" is a roadmap property** (needs case
> volume) — Phase 1 just lays the event substrate. **Phase 1 ships:** the event log + an
> end-of-run scorecard (fields → §11 _Phase-1 contracts_).

---

## 13. Security & PHI (HIPAA) — noted, not built in Phase 1

Eleanor's data is **PHI**. Phase 1 is local, single-case, no persistence, so exposure is minimal —
but the design already assumes:

- **(a)** the event log is the system of record → encrypted at rest + access-audited in prod (the
  audit trail doubles as the **HIPAA access log**);
- **(b)** LLM nodes either run **locally (Ollama)** or send **minimized / de-identified** payloads
  — the deterministic-fallback design (§10) means we can run with **zero PHI leaving the box**;
- **(c)** a **BAA** is required before any hosted LLM / telephony / EDI vendor touches PHI;
- **(d)** **minimum-necessary** applies to every gateway payload.

This is why "every LLM call has a deterministic fallback" is a **compliance feature**, not just a
demo convenience.

---

## 14. Demo walkthrough

**The nurse console (the L1 product):**

```bash
uv sync                                          # one-time: create venv + install deps
GROQ_API_KEY=gsk_…  uv run python server.py      # → http://localhost:8000   (LLM optional)
```

Open it → **Interactive — you take the calls**: the console names who to call and what to ask, you
paste each party's reply, an **LLM agent proposes the next state** (map-guarded) and the case advances
until it resolves (delivered / escalated / declined). **Watch — autonomous engine** replays any scenario on
the sim clock. (No key? It runs on keyword rules and the badge reads "LLM off".)

**The engine + test scenarios (CLI):**

```bash
uv run python run.py --scenario H1            # happy path
uv run python run.py --scenario SUP-SILENT    # supplier goes silent
uv run python run.py --scenario ORD-WRONGCODE # wrong billing code
uv run python run.py --scenario CMP-DEADLOCK  # everything stalls → escalation
# optional AI path: set LLM_PROVIDER=groq|gemini|ollama + key; reruns prove fallback parity
```

What the reviewer should see (timeline highlights):

- **`H1`** → request SWO → SWO valid → supplier qualified (accepts assignment, K0001 in stock) →
  coverage cleared (deductible + 20% rental coinsurance) → patient consents → delivery scheduled →
  `ClosedDelivered`. Scorecard: 1 supplier, 0 nudges, 0 corrections.
- **`SUP-SILENT`** → supplier `TENTATIVE_YES` → silence → nudge ×N (sim-days advancing) → abandon →
  next candidate → `CONFIRMED`. Timeline shows the backoff clearly.
- **`ORD-WRONGCODE`** → SWO returns K0003 → `validate_order` flags mismatch → `CORRECTION_REQUESTED`
  → corrected K0001 → `VALID`. Shows the validation gate working.
- **`CMP-DEADLOCK`** → suppliers exhausted + order won't come → `Escalated` with a human-readable
  "what we tried" summary in the timeline and `events.json`.

---

## 15. Cut list (deliberately out of Phase 1)

Real channels (voice/fax/portal) · real integrations (Medicare 270/271, supplier systems) ·
persistence/DB · auth/multi-tenant/security · multi-case queue/dashboard (the console runs one case
at a time) · **_durable_** idempotency / dead-letter (the keying + pure-reducer discipline _is_ in §11) · full observability
stack (event log + scorecard only). Each adds engineering surface without testing the core
question — and each is a clean roadmap item.

---

## 16. Roadmap

**+1 day:** (1) **LLM role-plays counterparties** → "calls" become unstructured dialogue parsed
via `classify_response` onto the §8 schema (_only gateways change_); (2) remaining scenarios
(`SUP-*`, `ORD-*`, `COV-ABN`, `PAT-*`); (3) real LLM `draft_*`; (4) fully **unify the two engines** so
one scenario object replays through _both_ the autonomous clock and the nurse console; (5) **make the
flow non-linear & supplier-smart** — finalize the patient cost _after_ the supplier is chosen
(assignment-aware, so a non-assigned supplier raises it); **rank candidates** by the signals we already
have (accepts-assignment → in-stock → soonest delivery) instead of plain directory order; and let the
case **backtrack** (switch to a cheaper / assignment-accepting supplier that surfaces late) instead of
committing on first match; (6) swap the bespoke LLM client for **litellm** + adopt pydantic/instructor;
tighten guardrails (confidence-gated handoff).

**+2 weeks:** (1) make the **autonomous engine agentic too** (the console already runs approach F — LLM proposes, map guards — so _Watch_ would use the LLM as well); (2) **Operator UI v1 — a multi-patient dashboard** (full L1): one nurse tracking _many_ cases at once (worklist + per-case status), since nudging is a slow async process nobody can sit and watch — with **email/SMS nudging on timers** so follow-ups fire without the nurse on the page;
(3) **persistence + reliability**: durable event store, retry/backoff/dead-letter, idempotency, and
**event-sourced replay** (rebuild any case's state by folding its event log — true audit + time-travel debugging);
(4) **real adapters** behind gateways: telephony/voice, portal/fax RPA, Medicare 270/271 EDI;
(5) **observability stack** (§12); (6) power-mobility prior-auth + competitive-bidding supplier filter.

**Beyond — data moat & autonomy climb.** The directory is sparse _on purpose_; the system
**generates the missing stock / responsiveness / assignment data** as it works → learned supplier
ranking. In parallel climb the ladder (§7): L1 → L3 supervised → L4 multi-agent (C) on durable infra (D).

---

## Appendix A — How this doc answers the brief

| Brief asks for                                  | Covered in                                                     |
| ----------------------------------------------- | -------------------------------------------------------------- |
| Supplier research                               | §3.1, §5 (`SUP-*`), §8 `INT-SUP-*`, §10 `choose_next_supplier` |
| PCP order tracking & nudging                    | §3.2, §5 (`ORD-*`), §6, §8 `INT-PCP-*` / `INT-ORDER-VALIDATE`  |
| Insurance authorization                         | §3.3, §5 (`COV-*`), §8 `INT-COVERAGE`                          |
| Patient status callback                         | §3.4, §5 (`PAT-*`), §8 `INT-PATIENT`                           |
| Sequencing ("what you built & how you decided") | §2 (decisions), §9 (solution space), §14 (demo)                |
| Technology & architecture                       | §11                                                            |
| The cut list                                    | §15                                                            |
| What's next (1 day / 2 weeks)                   | §16                                                            |

## Appendix B — Glossary

**DME / DMEPOS** durable medical equipment (prosthetics/orthotics/supplies) · **HCPCS** billing code
system · **K0001** standard manual wheelchair · **PCP** primary care provider · **SWO** Standard
Written Order · **WOPD** Written Order Prior to Delivery · **F2F** face-to-face encounter · **NPI**
provider ID · **MBI** Medicare Beneficiary Identifier · **PTAN** provider transaction access /
Medicare supplier number · **DME MAC** the regional DME claims contractor · **ABN** Advance
Beneficiary Notice · **CBP / DMEPOS Competitive Bidding** contract-supplier program by area ·
**PA** prior authorization · **Part B** Medicare medical insurance (covers DME) · **Medigap**
supplemental plan · **capped rental** pay 80/20 monthly ×13 → ownership · **accept assignment**
supplier takes Medicare's allowed amount as full payment (no balance billing) · **270/271** the
X12 EDI eligibility-inquiry/response pair · **FSM** finite state machine.
