"""LLM client via **litellm** (provider-agnostic). Default provider: Groq.

litellm lets us swap providers by changing only the model string — `groq/...`, `gpt-4o-mini`,
`gemini/...`, `ollama/llama3.2` — without touching anything else. Every call is wrapped by the
brain (brain.py) with a deterministic fallback, so a missing key / network error / bad model never
breaks a run; it just degrades to rules.
"""
from __future__ import annotations

import json
import os
import time

import litellm

litellm.telemetry = False
litellm.suppress_debug_info = True

DEFAULT_MODEL = os.environ.get("GROQ_MODEL", "groq/llama-3.3-70b-versatile")
_FAST = "groq/llama-3.1-8b-instant"

# A DIFFERENT model per decision node. Two reasons: (1) accuracy — heavier judgment (PCP order,
# patient) gets the stronger model; (2) provider rate limits are PER MODEL, so spreading nodes
# across models gives each its own bucket → far fewer 429s → far fewer fallbacks.
# Every entry is env-overridable (GROQ_MODEL_ORDER, GROQ_MODEL_SUPPLIER, ...) with any litellm model.
NODE_MODELS = {
    "order":    os.environ.get("GROQ_MODEL_ORDER", DEFAULT_MODEL),    # legal/SWO judgment → strong
    "patient":  os.environ.get("GROQ_MODEL_PATIENT", DEFAULT_MODEL),  # consent nuance → strong
    "supplier": os.environ.get("GROQ_MODEL_SUPPLIER", _FAST),         # high volume, simpler → fast
    "coverage": os.environ.get("GROQ_MODEL_COVERAGE", _FAST),
    "draft":    os.environ.get("GROQ_MODEL_DRAFT", _FAST),
}


def model_for(node: str) -> str:
    return NODE_MODELS.get(node, DEFAULT_MODEL)


# Toggled off by run.py --no-llm; also off when no key is present.
_DISABLED = False


def disable() -> None:
    global _DISABLED
    _DISABLED = True


def _key() -> str | None:
    """Groq key from env, or a local gitignored `.groq_key` file (lets the preview server, which
    can't be given env vars, still enable the LLM). env wins. (Only used for groq/ models.)"""
    k = os.environ.get("GROQ_API_KEY")
    if k:
        return k
    try:
        root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))  # dme/core/llm.py → repo root
        with open(os.path.join(root, ".groq_key")) as f:
            return f.read().strip() or None
    except OSError:
        return None


def available() -> bool:
    # default models are groq/*, so we gate on the Groq key. (Other providers read their own env keys.)
    return (not _DISABLED) and bool(_key())


class LLMError(Exception):
    pass


def _complete(system: str, user: str, model: str | None, *, json_mode: bool) -> tuple[str, dict]:
    model = model or DEFAULT_MODEL
    if "/" not in model:                       # tolerate bare names in env overrides → default to groq
        model = f"groq/{model}"
    kwargs: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "timeout": 25,
        "num_retries": 1,                      # litellm retries transient errors (429/5xx) for us
    }
    if model.startswith("groq/"):
        kwargs["api_key"] = _key()
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    t0 = time.time()
    try:
        resp = litellm.completion(**kwargs)
    except Exception as e:                     # litellm raises provider/network/rate-limit errors
        raise LLMError(str(e)[:200]) from e
    latency_ms = int((time.time() - t0) * 1000)
    content = resp.choices[0].message.content
    tokens = getattr(getattr(resp, "usage", None), "total_tokens", None)
    return content, {"model": model, "tokens": tokens, "latency_ms": latency_ms}


def chat_json(system: str, user: str, model: str | None = None) -> tuple[dict, dict]:
    """Return (parsed_json, meta). meta = {model, tokens, latency_ms}."""
    content, meta = _complete(system, user, model, json_mode=True)
    return json.loads(content), meta


def chat_text(system: str, user: str, model: str | None = None) -> tuple[str, dict]:
    content, meta = _complete(system, user, model, json_mode=False)
    return content.strip(), meta
