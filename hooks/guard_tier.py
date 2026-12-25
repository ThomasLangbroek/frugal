#!/usr/bin/env python3
"""PreToolUse guard (matcher: Agent): `analyst` only where it saves money.

analyst runs on opus. Under a main loop above Opus that is roughly half the
rate for the same bounded thinking; under an Opus or lower main loop it costs
the same or more than reasoning inline, so the spawn is denied. Allowed when
the spawn pins a cheaper tier (Agent `model`: haiku or sonnet), when
FRUGAL_ALLOW_EXPENSIVE=1 (context isolation is worth it to you), when the
session is switched off, or when the main-loop model cannot be read.
Fail-open: any error allows.
"""
import json
import os
import sys

from log_metrics import main_model_from
from toggle import flag_path

ABOVE_OPUS = ("fable", "mythos")


def pays(main_model):
    """True if an opus worker is cheaper than this main loop. Unknown: True."""
    return not main_model or any(t in main_model for t in ABOVE_OPUS)


def main():
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input") or {}
    agent = tool_input.get("subagent_type") or ""
    if agent.split(":")[-1] != "analyst":
        return 0
    if os.environ.get("FRUGAL_ALLOW_EXPENSIVE") == "1":
        return 0
    if tool_input.get("model") in ("haiku", "sonnet"):
        return 0
    if os.path.exists(flag_path(payload.get("session_id"))):
        return 0
    main_model = main_model_from(payload.get("transcript_path") or "")
    if pays(main_model):
        return 0
    sys.stderr.write(
        f"frugal: blocked '{agent}'. The main loop runs {main_model}; an opus "
        "worker saves nothing over reasoning inline at that tier. Do this "
        "reasoning yourself. If you need the isolated context (parallel "
        "reviews), the user can set FRUGAL_ALLOW_EXPENSIVE=1.\n")
    return 2


if __name__ == "__main__":
    try:
        code = main()
    except Exception:
        code = 0
    sys.exit(code)
