# Code flow — how it all fits together

A map of the codebase and the two end-to-end flows. (Deep design rationale lives in
[DESIGN.md](DESIGN.md); this doc is "what calls what.")

## The whole thing in 4 sentences
1. A **case** advances through a **state machine** — one small FSM per track (supplier / order /
   coverage / patient).
2. **Two engines** drive it: `interactive.py` (the **nurse console** — human-paced, the product) and
   `orchestrator.py` (the **autonomous** sim-clock engine — the test/demo reference).
3. At every step the **brain** (`agent_decide`) asks the **LLM to propose the next state**, the
   **transition map** (`transitions.py`) **guards** the choice, and a **rule fallback** covers no-key
   / errors.
4. Everything is recorded as an **append-only event log**, which the CLI renders as a timeline and the
   web UI renders as a live snapshot.

---

## What each file does

| File | Role (one line) |
|---|---|
| **`dme/core/`** | **shared by both engines** |
| `core/states.py` | every state enum per track + `Lifecycle` — the vocabulary |
| `core/models.py` | dataclasses: `Case`, `Supplier`, `Order`, `Coverage`, `Patient`, `Event` |
| `core/transitions.py` | **the legal-transition map** (`from → [allowed to]`) + `is_legal()` guard + state meanings |
| `core/brain.py` | **`agent_decide`** (LLM proposes next state) · `validate_order` · `draft_patient_update` · `*_fallback` rules |
| `core/llm.py` | **litellm** client (provider-agnostic; default Groq) · per-node `model_for()` · key from env/`.groq_key` |
| `core/eventlog.py` | append-only `EventLog` + projections: `scorecard()`, `escalation_summary()`, `compact_llm()` (UI event encoder) |
| `core/clock.py` | simulated `Clock` + heap `Scheduler` |
| `core/intake.py` | supplier-directory loader + Medicare cost constants (shared, so neither engine imports the other) |
| **`dme/autonomous/`** | **the sim engine — deterministic, the test/demo reference** |
| `autonomous/orchestrator.py` | sim-clock tick loop, one handler per scheduled event |
| `autonomous/gateways.py` | mocked world (scripted supplier utterances) |
| `autonomous/scenarios.py` | the 7 scenario configs (test fixtures + Watch demo) |
| `autonomous/render.py` | ANSI timeline + scorecard for the CLI |
| **`dme/console/`** | **the agentic L1 product** |
| `console/interactive.py` | nurse session — `agent_decide` drives every track; copy in the `PROMPTS` table, logic in `_do_*` / `_fb_*` per interaction |
| **entrypoints / assets** | |
| `server.py` · `run.py` | web entry (serves `web/index.html` + JSON API) · CLI entry |
| `web/index.html` · `tests/` | the console UI · `pytest` (scenario outcomes, console flows, map conformance) |

```mermaid
flowchart TD
  CLI["run.py (CLI)"] --> ORCH
  WEB["server.py (web API)"] --> SESS
  ORCH["dme/autonomous<br/>orchestrator · sim clock"] --> CORE
  SESS["dme/console<br/>interactive · agentic"] --> CORE
  subgraph CORE["dme/core (shared)"]
    BRAIN["brain.py<br/>agent_decide + fallbacks"]
    TRANS["transitions.py<br/>legal-transition map + guard"]
    SM["states · models · clock · intake"]
    LOG["eventlog.py<br/>append-only log"]
  end
  BRAIN --> LLMC["llm.py → Groq"]
  BRAIN --> TRANS
  ORCH --> WORLD["gateways.py<br/>scripted mocks"]
  LOG --> REND["render.py → CLI timeline"]
  LOG --> SNAP["snapshot → web/index.html"]
```

---

## The one pattern that repeats everywhere

Most of the "if/else and methods" is **the same three-step move, once per track**. Internalize this
and the whole codebase reads easily:

```mermaid
flowchart LR
  OBS["observation<br/>(what the party said)"] --> AD["brain.agent_decide"]
  AD -- "LLM proposes a<br/>legal next state" --> G{"is_legal?<br/>(transitions.py)"}
  AD -. "no key / error /<br/>illegal pick" .-> FB["rule fallback<br/>(_fb_* / _classify_fallback)"]
  FB --> G
  G -- legal --> APPLY["set the track's state<br/>+ log the event"]
  G -- illegal --> HOLD["hold current state"]
  APPLY --> ROUTE["route → next pending action"]
```

So each track's **copy lives in the `PROMPTS` table** and its **logic is two small methods** — `_do_*`
(handle the reply + route) and `_fb_*` (the deterministic fallback). The next action shown to the
nurse is built by `_set_pending(kind, …)` from that table; a few tracks wrap it in a small
`_pending_*` / `_begin_*` method that also flips state first (this regularity is why there look like
"a lot" of methods — it's a grid, not a mess):

| Track | set the next action | handle the reply | deterministic fallback |
|---|---|---|---|
| PCP order request | `_pending_pcp_request` | `_do_pcp_request` | `_fb_pcp_request` |
| PCP follow-up | `_set_pending("pcp_followup")` | `_do_pcp_followup` | `_fb_pcp_followup` |
| Supplier qualify | `_begin_supplier` | `_do_qualify` | `_fb_qualify` |
| Supplier follow-up | `_set_pending("supplier_followup")` | `_do_followup` | `_fb_followup` |
| Order validation | `_pending_order` | `_do_order` | `_fb_order` |
| Patient consent | `_pending_patient` | `_do_patient` | `_fb_patient` |

`_decide()` (in `interactive.py`) is the shared helper that runs the diagram above; each `_do_*`
just calls it and then routes on the returned state.

---

## Flow 1 — the nurse console (the product)

```mermaid
sequenceDiagram
  actor Nurse
  participant UI as web/index.html
  participant S as server.py
  participant Sess as Session (interactive.py)
  participant Brain as brain.agent_decide
  Nurse->>UI: Start a live case
  UI->>S: POST /api/start
  S->>Sess: Session()
  Note over Sess: seed → coverage decided (agent),<br/>order request queued
  Sess-->>UI: snapshot {pending:"Call PCP office", tracks}
  loop until case is terminal
    Nurse->>UI: paste what the party said
    UI->>S: POST /api/respond {text}
    S->>Sess: respond(text)
    Sess->>Brain: agent_decide(track, state, text, allowed)
    Brain-->>Sess: next state  (or None → rule fallback)
    Note over Sess: apply transition,<br/>compute next pending action
    Sess-->>UI: snapshot {pending, tracks, events, scorecard}
  end
```

Concrete happy path (what the nurse clicks through):
`Call PCP office` → `Acknowledged` → `Call supplier` → `TentativeYes` → `Follow up` → `Confirmed` →
`Enter order code` → `Valid` → `Call patient` → `Consented` → **`ClosedDelivered`**.
Each arrow is one `agent_decide` (LLM-proposed, map-guarded).

**Order of the worklist** (sequenced because one nurse works one thing at a time): coverage is decided
automatically at intake; then PCP order request → supplier search → order-code validation → patient
consent. The "join" — order `Valid` + supplier `Confirmed` + coverage `CostEstimated` + patient
`Consented` — is what reaches a terminal state.

---

## Flow 2 — the autonomous engine (tests / Watch)

Same states, same brain, but **driven by a simulated clock** instead of a human. No real waiting —
days compress to milliseconds.

```mermaid
flowchart TD
  SEED["seed: schedule order.request, coverage.check,<br/>supplier.contact(0), case.deadline"] --> POP{"scheduler empty<br/>OR case terminal?"}
  POP -- no --> FIRE["pop earliest event<br/>(advance sim clock to it)"]
  FIRE --> H["run its handler:<br/>classify_response / validate_order / set state"]
  H --> ADV["_maybe_advance():<br/>join → ReadyToMatch, or escalate"]
  ADV --> POP
  POP -- yes --> END["render.py: timeline + scorecard"]
```

A `scenario` (e.g. `SUP-SILENT`) is just scripted answers per interaction point; the gateways
(`gateways.py`) replay them on the clock. The 7 scenarios are the **test suite** — `pytest` asserts
each one's terminal outcome and that the engine only ever makes **legal** transitions.

---

## Why there are two engines (not one)
They share the entire core (states, transition map, brain, event log) and differ only in **who
supplies the input and how time passes**:

| | autonomous (`orchestrator.py`) | nurse console (`interactive.py`) |
|---|---|---|
| input | scripted gateway answers | the nurse's free text |
| time | simulated clock + scheduler | human-paced, one action at a time |
| brain | rule classifiers (deterministic) | `agent_decide` (LLM proposes, map guards) |
| purpose | **reproducible tests + Watch demo** | **the shippable L1 product** |

Fully merging them (one scenario object replaying through *both*) is the documented next step
([DESIGN.md §16](DESIGN.md)).

---

## Cleanup done in this pass
Removed now-unused code surfaced while tracing: `brain.classify_patient` + its prompt (the console
uses the pure-rule `_consent_fallback`), `states.TERMINAL_BAD` (no callers), and `Supplier.eta_days`
(never read). 47 tests still green.
