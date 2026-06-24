# DME Back-End Coordination — Writeup

Getting a Medicare patient her medical equipment (here: a wheelchair) means juggling four parties who
only talk by phone and portal — the **equipment supplier**, the **doctor** (who must write the order),
**Medicare** (which decides coverage and cost), and the **patient**. Any of them can stall, go silent,
or answer wrong, and today a care advocate chases all four by hand. **This automates that chase.**

> Run it / tests → [README.md](README.md) · design detail → [DESIGN.md](DESIGN.md) · code map → [ARCHITECTURE.md](ARCHITECTURE.md)

## The product — a console the nurse drives
The thing I built for real is a **web console a care advocate (nurse) uses to run a case**. The app is
the brain, memory, and project-manager; the nurse is just the hands and voice:

- The console always shows **the single next action** — e.g. *"Call Dr. Chen's office and request the
  written order,"* then *"Call Lakeshore Medical — do they take Medicare, stock this chair, deliver to
  her ZIP, and bill Medicare directly?"*
- The nurse makes the real call and **pastes what the person said, in plain English.**
- An **LLM agent reads that reply and decides the case's next step**, and the app advances — tracking
  all four fronts at once and surfacing the next thing to do.
- It handles the messy middle on its own: a supplier who says *yes* then **goes silent** (it nudges,
  then gives up and moves to the next one), an order that comes back **with the wrong billing code**
  (it catches it and asks the office to reissue), and a case that gets **truly stuck** (it stops and
  hands a human a clear summary of everything tried, instead of faking progress).
- Every step is written to a **timeline (an audit trail)**, with a scorecard of the outcome and the
  patient's estimated cost.

**Why a console and not a fully automated bot:** you can't yet trust software to make unsupervised
medical phone calls, so the realistic first product **keeps a human in the loop** while the software
removes all the tracking, sequencing, nudging, and memory work — which is where the time actually goes.

*(There's also a hidden "demo mode" that replays scripted cases on a fast-forward clock with no human
involved — it exists only to prove the logic and to power the automated tests.)*

## How I got there (sequencing)
The brief was open-ended on purpose, so I spent the first part **turning it into a bounded problem**,
roughly in this order:

1. **Found the real problem.** The four parties looked like four features to build, but they're really
   *one* thing — moving a single case through a slow, unreliable, back-and-forth world where anyone can
   stall or answer wrong. So the hard part is the **chasing, waiting, and failure-handling**, not
   connecting to any one system. I made that the center of the design.

2. **Got the Medicare details right early,** because they shape the whole flow: this wheelchair needs
   **no pre-approval**; it's **rented and then owned**, not bought outright; and **whether the supplier
   bills Medicare directly** (instead of charging the patient the difference) is the real driver of what
   she pays. Pinning these down first kept the model from being plausible-but-wrong.

3. **Decided the product is a console the nurse drives.** Fully automating live medical phone calls
   isn't trustworthy yet, so the honest first version keeps the nurse as the voice and makes the
   **software the brain** — it tracks every front and always shows the *one next action* to take. I
   designed the whole screen and flow around that single idea.

4. **Mapped the phases and cut hard to a Phase 1.** I sketched what each release should be — *prove the
   loop works for one patient* (now) → *make the agent broader and safer* (next) → *a real,
   multi-patient, always-on system* (later) — and deliberately built only the first: **one case, end to
   end, including the failure cases that actually eat a care advocate's time.** Going wide first would
   have hidden whether the core even works.

5. **Built it with one safety decision, then tested it.** The agent **proposes** each next step and a
   fixed rulebook **checks it**, so it can never make an illegal move; a small test suite pins down
   each scenario's outcome.

## Technology & architecture
**What powers the console today:**
- **Python 3.10+** with **pydantic** (typed domain models + request validation), **FastAPI + uvicorn**
  (the web API), and **litellm** (a provider-agnostic LLM client — default Groq; swap providers by
  changing one model string).
- The **case lives in memory**, and every action is appended to a **log that is the single source of
  truth** — the timeline, scorecard, and "what we tried" summary are all views over that one log.
- A **small state machine** (an explicit map of which step may follow which) plus a **simulated clock**
  — kept hand-rolled on purpose, since they're the core logic and read clearer explicit than behind a
  framework — so a process that takes *days* in real life plays out instantly and identically every run.
- **The agent:** the LLM reads each messy reply and **proposes the next step**; the state-machine map
  **rejects anything illegal**; and with no API key (or if the model errors) it **falls back to simple
  rules** — so it always runs and never sends patient data out unless you opt in.

**What's still left for production, and why** (deliberately out of scope):

| Production choice | Why |
|---|---|
| A durable workflow engine (e.g. Temporal) | A real case runs for **days, with timers and retries, and must survive restarts** — an in-memory clock can't. Durable timers, automatic retries, and crash recovery out of the box. |
| A database / event store (e.g. Postgres) | To **hold many patients' cases and full history** — for recovery and the audit trail healthcare requires. |
| A real front-end + auth (e.g. React) | A proper **multi-user dashboard with logins**, instead of one local page (the API is already FastAPI). |
| Real channels: voice/telephony, fax/portal automation, Medicare's electronic eligibility check | To **replace the mocked phone calls with the real ones** — the only piece the prototype fakes. |

## What I deliberately didn't build (and why)
I built only the **core coordination loop for one patient** and assumed away almost everything around
it — on purpose. The goal was to answer one question, *can software reliably run this back-and-forth?*,
without the surrounding operational surface. What I took for granted:

- **The real connections.** No real phone, fax, supplier portals, or Medicare systems — every party is
  mocked. The hard, interesting part is the *coordination*, not wiring up integrations.
- **A trustworthy supplier directory.** I treat the directory as clean and current; in reality it's
  sparse and stale — no live signal on who's taking new patients, what's in stock, or who actually delivers.
- **Many users.** One operator, no logins, no roles or permissions — not the multi-nurse tool a clinic needs.
- **Intake and case assignment.** I assume the case is already sitting in front of one nurse — there's no
  queue, and no logic for *which* nurse is assigned *which* patient.
- **Nurse availability.** I assume someone is always there to act on the next step right away. In reality
  this unfolds over days and a nurse is juggling many cases at once, so timing and workload are ignored.
- **The variety of coverage.** I assume one plan type (Original Medicare Part B) and one item (this
  manual wheelchair). I skipped supplemental (Medigap) and Medicare Advantage plans, items that *do* need
  pre-approval (e.g. power chairs), and the real per-plan/per-item rules that validate what's covered.
- **Persistence and scale.** Everything is in memory for a single case — no database, no saved history,
  no recovery if the process restarts.
- **A fully autonomous product.** On purpose I kept a **human in the loop** — the agent does the thinking,
  the nurse makes the calls. I did *not* build the version where software places the calls itself; that's
  a trust-and-safety jump for later, not a v1.

Two smaller modeling shortcuts inside the loop itself: **coverage is settled up front** (a real
eligibility check is an instant lookup, not a call) and the **patient's cost is a single fixed estimate**
(a real formula, but with stand-in numbers, and not yet adjusted for which supplier is chosen).

None of these changes the answer to the core question, so each was the right thing to cut for a prototype.

## What's next
**With one more day — harden this slice.** Today the case runs in a straight line and assumes a lot, so:
- Move to a **provider-agnostic LLM layer** with validated outputs, and add the safety rails above.
- **Let the path bend back on itself:** make the coverage logic real, **finalize the patient's cost
  once the supplier is chosen** (a supplier who won't bill Medicare directly makes it cost more), and
  let the case **reconsider** — if a cheaper supplier appears late, switch to it instead of blindly
  committing to the first match.
- Handle **more starting cases** and more failure scenarios.

**With two weeks — make it an operational product**, in this order:
1. the **multi-patient dashboard + automatic email/text nudges** first — because this is a slow,
   days-long process and a nurse can't sit watching one screen;
2. then **saved state + reliable timers** so it runs unattended;
3. then the **real phone / fax / Medicare connections** to replace the mocks;
4. then **monitoring + a "supplier reliability" signal** the system learns as it works (which suppliers
   actually answer, stock the item, and deliver on time) — turning today's blind directory into a
   ranked one.

**The longer arc — let the software do more of the calling, one step at a time:**
1. **Today** — the nurse is the *voice*, the app is the *brain*: it decides every step; she just dials
   and types what she heard.
2. **Next** — the app also *listens*: it transcribes the calls, and the human mostly **approves**
   instead of typing.
3. **Then** — the app *makes the routine calls itself* (automated voice / web portals), and the human
   only steps in on the cases it flags as tricky.
4. **Eventually** — a *team of specialized agents* (one for orders, one for suppliers, one for coverage,
   one for the patient) runs most cases end to end, with people overseeing only the genuinely hard ones.

The point: **the core never changes as this grows** — only *who makes the call* and *how much we trust
the agent to act on its own*. Each step is a swap-in, not a rewrite.
