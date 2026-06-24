#!/usr/bin/env python3
"""DME back-end coordination — Phase 1 demo entrypoint.

    python run.py --scenario H1
    python run.py --list
    python run.py --scenario SUP-SILENT --no-llm     # force deterministic fallbacks
    python run.py --all                              # run every scenario

LLM (optional): set GROQ_API_KEY to let the LLM classify supplier replies and
draft patient messages. With no key it runs identically on deterministic rules.
"""
from __future__ import annotations

import argparse
import os
import sys

from dme.core import llm
from dme.core.eventlog import EventLog
from dme.autonomous.orchestrator import run_scenario
from dme.autonomous.render import render
from dme.autonomous.scenarios import SCENARIOS, get


def _run_one(name: str, dump: bool) -> None:
    scenario = get(name)
    log = EventLog()
    case = run_scenario(scenario, log)
    render(case, log, name, scenario["desc"])
    if dump:
        path = f"events_{name}.json"
        with open(path, "w", encoding="utf-8") as f:
            f.write(log.to_json())
        print(f"  (event log written to {path})\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="DME coordination Phase 1 demo")
    ap.add_argument("--scenario", "-s", help="scenario name (see --list)")
    ap.add_argument("--list", "-l", action="store_true", help="list scenarios")
    ap.add_argument("--all", "-a", action="store_true", help="run all scenarios")
    ap.add_argument("--no-llm", action="store_true", help="force deterministic fallbacks")
    ap.add_argument("--dump", action="store_true", help="write events_<name>.json")
    args = ap.parse_args()

    if args.no_llm:
        llm.disable()

    if args.list or (not args.scenario and not args.all):
        print("\nScenarios:")
        for n, c in SCENARIOS.items():
            print(f"  {n:<18} {c['desc']}")
        mode = (f"LLM ON (model={os.environ.get('GROQ_MODEL', llm.DEFAULT_MODEL)})"
                if llm.available() else "LLM OFF (deterministic fallbacks)")
        print(f"\nLLM status: {mode}\n")
        return 0

    print("  [LLM ON — Groq]" if llm.available() else "  [LLM OFF — deterministic fallbacks]")
    if args.all:
        for n in SCENARIOS:
            _run_one(n, args.dump)
    else:
        if args.scenario not in SCENARIOS:
            print(f"Unknown scenario '{args.scenario}'. Use --list.")
            return 1
        _run_one(args.scenario, args.dump)
    return 0


if __name__ == "__main__":
    sys.exit(main())
