"""pytest bootstrap: put the repo on sys.path and force the deterministic (no-LLM) path
so the suite is fast, offline, and reproducible regardless of GROQ_API_KEY / .groq_key."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from dme.core import llm  # noqa: E402

llm.disable()
