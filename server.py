#!/usr/bin/env python3
"""Web UI for the DME coordination engine — FastAPI + uvicorn.

    python3 server.py                          # → http://localhost:8000
    GROQ_API_KEY=gsk_... python3 server.py      # enables the LLM (litellm → Groq)

Two modes in the UI:
  - Watch:       pick a scripted scenario, watch the autonomous engine run on the sim clock.
  - Interactive: YOU play the supplier/PCP/patient; the app runs the LLM agent + state machine (L1).
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dme.autonomous.orchestrator import run_scenario
from dme.autonomous.scenarios import SCENARIOS, get
from dme.console.interactive import Session
from dme.core import llm
from dme.core.eventlog import EventLog, compact_llm, escalation_summary, scorecard

HTML_PATH = os.path.join(os.path.dirname(__file__), "web", "index.html")
SESSIONS: dict[str, Session] = {}
_counter = 0

app = FastAPI(title="DME Coordination Console")


def scripted_payload(name: str) -> dict:
    sc = get(name)
    log = EventLog()
    case = run_scenario(sc, log)
    days = int(log.events[-1].sim_ts) if log.events else 0
    return {
        "desc": sc["desc"],
        "events": [[int(e.sim_ts), e.track, e.type, e.summary, e.to_state, e.rationale, compact_llm(e.llm)]
                   for e in log.events],
        "scorecard": scorecard(case, days, log),
        "escalation": escalation_summary(case, log) if case.escalated else None,
    }


# ---- request bodies (pydantic — FastAPI validates them) ----
class ScriptedBody(BaseModel):
    scenario: str


class RespondBody(BaseModel):
    id: str
    text: Optional[str] = None
    silent: Optional[bool] = None


@app.get("/")
def index():
    return FileResponse(HTML_PATH)


@app.get("/api/scenarios")
def scenarios():
    return {"scenarios": [{"name": n, "desc": c["desc"]} for n, c in SCENARIOS.items()],
            "llm": llm.available()}


@app.post("/api/scripted")
def scripted(body: ScriptedBody):
    if body.scenario not in SCENARIOS:
        raise HTTPException(status_code=404, detail="unknown scenario")
    return scripted_payload(body.scenario)


@app.post("/api/start")
def start():
    global _counter
    _counter += 1
    sid = str(_counter)
    SESSIONS[sid] = Session()
    return {"id": sid, **SESSIONS[sid].snapshot()}


@app.post("/api/respond")
def respond(body: RespondBody):
    s = SESSIONS.get(body.id)
    if not s:
        raise HTTPException(status_code=400, detail="unknown session")
    s.respond(body.model_dump(exclude_none=True))
    return {"id": body.id, **s.snapshot()}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    llm_on = "ON" if llm.available() else "OFF (set GROQ_API_KEY to enable)"
    print(f"DME coordination UI  →  http://localhost:{port}    [LLM {llm_on}]")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
