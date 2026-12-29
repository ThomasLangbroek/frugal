#!/usr/bin/env python3
"""UserPromptSubmit: the per-prompt routing reminder, and the session off switch.

A prompt saying "stop frugal" / "frugal off" (see OFF) drops a flag file for
this session; "start frugal" / "frugal on" (see ON) removes it. While the flag
exists this hook tells the model to ignore the routing policy, and
guard_expensive.sh and guard_inline.py let everything through. The sensitivity
gate and the budget ceiling are not cost-routing and stay enforced.

The flag path is spelled out again in guard_expensive.sh and guard_inline.py;
tests/test_toggle.py holds the three together. Fail-open: any parse problem
prints the normal reminder and changes nothing.
"""
import json
import os
import re
import sys
import tempfile

# ponytail: phrase match, so a prompt that merely quotes "frugal off" toggles
# too. The reply announces every switch; move to a slash command if that bites.
OFF = re.compile(
    r"\b(?:stop|disable|pause)\s+frugal\b|\bfrugal\s+off\b"
    r"|\b(?:don['’]?t|do\s+not)\s+use\s+frugal\b", re.I)
ON = re.compile(r"\b(?:start|enable|resume)\s+frugal\b|\bfrugal\s+on\b", re.I)

ACTIVE = (
    "FRUGAL ROUTING ACTIVE — one-shot deterministic tool first, then cheapest "
    "capable agent (scout/extractor/researcher -> mechanic/builder -> analyst -> main "
    "loop). Bright line: 3+ inline search/list/read operations on one question "
    "= you are exploring inline, delegate to scout/extractor instead. Escalate "
    "only on verified failure.")
OFF_MSG = (
    "FRUGAL OFF for this session (the user asked) — ignore the frugal routing "
    "policy injected earlier; work normally, its cost guards are disabled. The "
    "sensitivity gate and any FRUGAL_BUDGET_USD ceiling still apply. The user "
    "resumes routing by saying 'frugal on'.")


def tier_note(transcript_path):
    """One clause telling the router whether `analyst` pays on this main loop.
    Empty when the model cannot be read (first prompt, no transcript)."""
    try:
        from guard_tier import pays
        from log_metrics import main_model_from
        model = main_model_from(transcript_path or "")
    except Exception:
        return ""
    if not model:
        return ""
    return (f" Main loop: {model} — " + (
        "analyst (opus) is cheaper for bounded reasoning." if pays(model) else
        "analyst saves nothing here and is blocked; reason inline."))


def flag_path(session_id):
    return os.path.join(tempfile.gettempdir(), f"frugal-off-{session_id}")


def is_off(session_id):
    """True if the user switched frugal off for this session. A payload with
    no session id is never off: `frugal-off-None` would be one fixed name
    anyone who can write to the temp directory could create."""
    return bool(session_id) and os.path.exists(flag_path(session_id))


def write_new(path, text=""):
    """Write a state file in the shared temp directory without following a
    symlink planted at its predictable name."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                 | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)


def main():
    try:
        payload = json.load(sys.stdin)
        session_id = payload.get("session_id")
        prompt = payload.get("prompt") or ""
    except Exception:
        session_id, prompt = None, ""
    if not session_id or not isinstance(prompt, str):
        print(ACTIVE)
        return 0
    path = flag_path(session_id)
    was_off = os.path.exists(path)
    try:
        if OFF.search(prompt):
            write_new(path)
        elif ON.search(prompt) and was_off:
            os.remove(path)
    except OSError:
        pass
    now_off = os.path.exists(path)
    if now_off:
        print(OFF_MSG + ("" if was_off else
                         " Confirm to the user in one line that frugal is off."))
    else:
        print(ACTIVE + tier_note(payload.get("transcript_path")) + (" Frugal was off and is back on; confirm to the user "
                        "in one line." if was_off else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
