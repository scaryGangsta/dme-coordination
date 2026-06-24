"""Timeline renderer — the demo's "care advocate's notebook" (§ DESIGN.md).

Plain stdlib + ANSI colors, so it runs with zero dependencies. The event log is
the source of truth; this is just a view over it.
"""
from __future__ import annotations

import os
import sys

from ..core.eventlog import EventLog, escalation_summary, scorecard
from ..core.models import Case

_USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if _USE_COLOR else s


TRACK_COLOR = {"supplier": "36", "order": "33", "coverage": "35", "patient": "32", "case": "1;34"}
TYPE_GLYPH = {"action": "→", "observation": "👂", "decision": "🤔", "transition": "✦",
              "llm": "🧠", "note": "•"}


def render(case: Case, log: EventLog, scenario_name: str, scenario_desc: str) -> None:
    bar = "─" * 78
    print()
    print(_c("1;37", f"┌{bar}┐"))
    print(_c("1;37", f"  DME COORDINATION  ·  scenario: {scenario_name}"))
    print(f"  {scenario_desc}")
    print(_c("1;37", f"  Patient: {case.patient.name} ({case.patient.age}) · "
                     f"{case.equipment_desc} [{case.equipment_code}] · PCP: {case.pcp_name}"))
    print(_c("1;37", f"└{bar}┘"))
    print(_c("1;37", "\n  TIMELINE  (sim-days — the program runs in milliseconds)\n"))

    last_day = None
    for e in log.events:
        day = int(e.sim_ts)
        day_label = f"day {day:>2}" if day != last_day else "      "
        last_day = day
        glyph = TYPE_GLYPH.get(e.type, "•")
        track = _c(TRACK_COLOR.get(e.track, "37"), f"{e.track:<8}")
        line = f"  {_c('90', day_label)} │ {track} {glyph} {e.summary}"
        print(line)
        meta_bits = []
        if e.rationale:
            meta_bits.append(_c("90", f"      ↳ {e.rationale}"))
        if e.llm:
            if e.llm.get("fallback_used"):
                meta_bits.append(_c("90", f"      ↳ [deterministic fallback: {e.llm.get('error','no key')}]"))
            elif e.llm.get("model"):
                meta_bits.append(_c("90", f"      ↳ [{e.llm['model']} · {e.llm.get('tokens','?')} tok · "
                                          f"{e.llm.get('latency_ms','?')}ms]"))
        for m in meta_bits:
            print(m)

    sim_days = int(log.events[-1].sim_ts) if log.events else 0
    sc = scorecard(case, sim_days, log)
    outcome = sc["outcome"]
    ok = outcome == "ClosedDelivered"
    color = "1;32" if ok else ("1;33" if case.escalated else "1;31")
    print(_c("1;37", f"\n┌{bar}┐"))
    print("  " + _c(color, f"OUTCOME: {outcome}") + _c("90", f"   ({sim_days} sim-days)"))
    print(f"  suppliers contacted: {sc['suppliers_contacted']}   "
          f"nudges: {sc['nudges_sent']}   corrections: {sc['corrections_requested']}")
    cost = sc["est_patient_cost"]
    print(f"  est. patient cost: " + (f"${cost:.0f}" if cost is not None else "—") +
          f"   LLM calls: {sc['llm_calls']} (fallbacks: {sc['llm_fallbacks']})")
    if case.escalated:
        print(_c("1;33", "\n  ⚠ ESCALATED TO HUMAN — what we tried:"))
        for line in escalation_summary(case, log):
            print(_c("90", f"    • {line}"))
    print(_c("1;37", f"└{bar}┘\n"))
