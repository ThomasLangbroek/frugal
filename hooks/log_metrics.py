#!/usr/bin/env python3
"""SubagentStop hook: enforce the reply cap, then append one metrics line.

Reads the hook payload on stdin. A frugal worker whose final reply runs over
its cap is sent back once (exit 2) to shorten it: the reply is re-ingested at
main-loop rates, and the cap in the agent prompt alone does not hold. The cap
lives here rather than in a second hook so a rejected stop writes no metrics
record and the run is logged once.

Otherwise sums token usage from the subagent transcript and appends a jsonl
record. Must never break a session: every error is swallowed and exits 0;
only the deliberate over-cap rejection exits 2.
"""
import json
import os
import sys
import time
from datetime import datetime

# Words allowed in a worker's final reply: the cap its prompt states plus
# room for the footer. extractor has no way to write a file, so its cap is
# the loosest. FRUGAL_REPLY_CAP_WORDS overrides all of them; 0 disables.
REPLY_CAPS = {"scout": 300, "extractor": 800, "researcher": 600,
              "mechanic": 250,
              "builder": 350, "analyst": 500, "sage": 600}


def over_cap(payload):
    """(words, cap) if this stop should be sent back to shorten, else None."""
    if payload.get("stop_hook_active"):
        return None  # already sent back once: never loop a worker
    cap = REPLY_CAPS.get((payload.get("agent_type") or "").split(":")[-1])
    override = os.environ.get("FRUGAL_REPLY_CAP_WORDS")
    if override is not None and cap is not None:
        try:
            cap = int(override)
        except ValueError:
            pass
    if not cap or cap <= 0:
        return None
    from toggle import flag_path
    if os.path.exists(flag_path(payload.get("session_id"))):
        return None  # frugal switched off this session
    reply = payload.get("last_assistant_message")
    if not isinstance(reply, str):
        reply = last_reply(payload.get("agent_transcript_path") or "")
    words = len(reply.split())
    return (words, cap) if words > cap else None


def last_reply(path, tail_bytes=262144):
    """Text of the last assistant message in a transcript, '' if unreadable."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - tail_bytes))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            message = json.loads(line).get("message") or {}
        except (json.JSONDecodeError, AttributeError):
            continue
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        text = " ".join(b.get("text", "") for b in content or []
                        if isinstance(b, dict) and b.get("type") == "text")
        if text.strip():
            return text
    return ""


USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def entry_ts(entry):
    raw = entry.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_transcript(path):
    totals = dict.fromkeys(USAGE_KEYS, 0)
    by_id = {}
    model = None
    first_ts = last_ts = None
    # the LAST response's output is (approximately) the reply the main
    # loop re-ingests; intermediate turns' output stays in the worker
    final = None  # ("id", msg_id) or ("direct", output_tokens)
    try:
        # transcripts are UTF-8; without this Windows decodes as cp1252, which
        # has no mapping for 0x81/0x8D/0x8F/0x90/0x9D and dies on smart quotes
        handle = open(path, encoding="utf-8")
    except OSError:
        return totals, model, None, 0
    with handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = entry_ts(entry)
            if ts is not None:
                first_ts = ts if first_ts is None else first_ts
                last_ts = ts
            message = entry.get("message")
            if not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if isinstance(usage, dict):
                model = message.get("model") or model
                # one API response spans several transcript lines whose
                # usage snapshots grow as output streams; per response
                # (message id) only the largest snapshot is the bill.
                # Lines without an id are assumed distinct responses.
                msg_id = message.get("id")
                if msg_id is None:
                    for key in USAGE_KEYS:
                        value = usage.get(key)
                        if isinstance(value, (int, float)):
                            totals[key] += value
                    out = usage.get("output_tokens")
                    if isinstance(out, (int, float)):
                        final = ("direct", out)
                    continue
                bucket = by_id.setdefault(msg_id, dict.fromkeys(USAGE_KEYS, 0))
                for key in USAGE_KEYS:
                    value = usage.get(key)
                    if isinstance(value, (int, float)):
                        bucket[key] = max(bucket[key], value)
                final = ("id", msg_id)
    for bucket in by_id.values():
        for key in USAGE_KEYS:
            totals[key] += bucket[key]
    if final is None:
        handoff = 0
    elif final[0] == "id":
        handoff = by_id[final[1]]["output_tokens"]
    else:
        handoff = final[1]
    duration_ms = None
    if first_ts is not None and last_ts is not None:
        duration_ms = int(round((last_ts - first_ts) * 1000))
    return totals, model, duration_ms, handoff


def main_model_from(path, tail_bytes=65536):
    """Last assistant model in the main session transcript: the main-loop
    model at the time this worker ran. Tail-read only, so the hook stays
    cheap however long the session grows."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - tail_bytes))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            message = json.loads(line).get("message") or {}
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(message, dict) and message.get("role") == "assistant" \
                and message.get("model"):
            return message["model"]
    return None


def main_spend(payload):
    """Cumulative main-loop spend for the session so far, in USD. Shares the
    budget thermostat's incremental scanner and per-session state file, so
    the transcript is never re-read from the top.

    ponytail: stored in dollars at today's prices, unlike the token counts
    beside it, so a later price fix does not reprice it. Store main-loop
    token totals instead if that drift ever shows up in the report.
    """
    try:
        from guard_budget import main_loop_spend, read_state, write_state
        session_id = payload.get("session_id")
        spend, state = main_loop_spend(
            payload.get("transcript_path") or "", read_state(session_id))
        write_state(session_id, state)
        return round(spend, 4)
    except Exception:
        return None


def main():
    payload = json.load(sys.stdin)
    # agent_transcript_path is the subagent's own transcript;
    # transcript_path is the MAIN session's. Never bill the main
    # session as a subagent run: no agent transcript, no record.
    agent_transcript = payload.get("agent_transcript_path")
    if not agent_transcript or not payload.get("agent_type"):
        return  # typeless stops are internal machinery, not routed work
    try:
        over = over_cap(payload)
    except Exception:
        over = None
    if over:
        sys.stderr.write(
            f"frugal: your reply is {over[0]} words; the cap for "
            f"{payload['agent_type']} is {over[1]}. It is re-read at "
            "main-loop rates. Send it again within the cap: path:line "
            "pointers instead of quoted content, no preamble, no repeated "
            "context, footer kept. Reply with the shortened version only.\n")
        sys.exit(2)
    totals, model, duration_ms, handoff = parse_transcript(
        agent_transcript)
    record = {
        "ts": round(time.time(), 3),
        "session_id": payload.get("session_id"),
        "agent_id": payload.get("agent_id"),
        "agent_type": payload.get("agent_type"),
        "model": model,
        "main_model": main_model_from(payload.get("transcript_path") or ""),
        "duration_ms": duration_ms,
        "handoff_output_tokens": handoff,
        "main_spend_usd": main_spend(payload),
        **totals,
    }
    path = os.environ.get("FRUGAL_METRICS_PATH") or os.path.expanduser(
        "~/.claude/frugal/metrics.jsonl"
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as handle:
        handle.write(json.dumps(record) + "\n")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        pass
    sys.exit(0)
