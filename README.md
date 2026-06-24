# DME Back-End Coordination

Automates the coordination a care advocate does to get a Medicare patient her durable medical
equipment — across the supplier, the PCP (who writes the order), Medicare, and the patient.

The product is a **nurse console**: the app holds the case state and an LLM agent decides the next
step; the nurse just makes the calls and pastes what each party said.

> Design rationale → [DESIGN.md](DESIGN.md) · code-flow map → [ARCHITECTURE.md](ARCHITECTURE.md)

## Run the UI
This is a [uv](https://docs.astral.sh/uv/) project (deps live in `pyproject.toml`):
```bash
cd dme-coordination
uv sync                       # create the venv + install pydantic · fastapi · uvicorn · litellm
uv run python server.py       # → http://localhost:8000
```
Python 3.10+. Two modes in the UI: **Interactive** (you take the calls) and **Watch** (replay a
scripted scenario on a simulated clock).

<details><summary>No uv? Use pip instead</summary>

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # mirrors pyproject.toml
python3 server.py                 # → http://localhost:8000
```
</details>

## Enable the LLM (optional)
It runs with **no key** (falls back to deterministic rules). To turn the agent on, get a free
[Groq](https://console.groq.com) key and either:
```bash
GROQ_API_KEY=gsk_...  uv run python server.py    # env var (preferred)
```
…or put the key in a `.groq_key` file in this folder.
> ⚠️ Don't commit or share `.groq_key` — it holds a live key.

## Tests
```bash
uv run pytest                # 47 tests, runs offline (no API key needed)
```

## Layout
```
dme/core/        shared: states, models, transitions (the FSM map), brain, llm, eventlog, intake, clock
dme/autonomous/  scripted sim engine — used by the tests and Watch mode
dme/console/     the nurse console (the product)
server.py        starts the web UI
web/index.html   the single-page UI it serves
run.py           CLI runner — `uv run python run.py --list` to see scenarios, `-s H1` to run one
tests/           pytest suite
pyproject.toml   project + deps (uv); uv.lock pins exact versions
```
