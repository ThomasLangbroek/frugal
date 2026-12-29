#!/usr/bin/env python3
"""PreToolUse sensitivity gate (matcher: Agent).

Runs before tier selection. Some data must never be delegated to a worker
regardless of how cheap the task is; task type says nothing about that, so it
cannot live in the routing decision table. This gate is the separate step: it
inspects the Agent spawn payload and blocks the delegation when sensitive
content is headed to a worker that is not explicitly allowed to receive it.

Config: $FRUGAL_SENSITIVITY_CONFIG, else <cwd>/.claude/frugal-sensitivity.json.
No config file means the gate is OFF (exit 0) -- it is opt-in, because a plugin
that blocked all delegation out of the box would be broken.

Config format (a JSON list of rules, or {"rules": [...]}):
    [
      {
        "name": "pii",
        "patterns": ["\\bNL\\d{2}[A-Z0-9]{10,}\\b"],
        "paths": ["secrets/**", "*.pem"],
        "allow_agents": []
      }
    ]
A rule matches when any regex in `patterns` matches the spawn text OR any glob
in `paths` matches a path-like token in it. On match, if the target agent is
not in `allow_agents`, the spawn is blocked (exit 2).

Fail CLOSED -- the deliberate exception to frugal's fail-open hooks. A config
that exists but will not parse, a malformed rule, a regex that will not compile
or runs past REGEX_SECONDS, or any other error once a config exists, blocks
the delegation: a false negative here leaks data, a false positive only makes
you do the work inline. Only "no config at all" is inert.

The gate reads the spawn text only. It cannot see what a worker opens once it
runs, so a brief that never names the path or the data passes.
"""
import fnmatch
import json
import os
import re
import signal
import sys

REGEX_SECONDS = 5  # a config comes from the repository; its regex may never return


def config_path(payload):
    env = os.environ.get("FRUGAL_SENSITIVITY_CONFIG")
    if env:
        return env
    cwd = payload.get("cwd") or os.getcwd()
    return os.path.join(cwd, ".claude", "frugal-sensitivity.json")


def collect_strings(value, out):
    """Every string value reachable in the tool_input, so sensitive data is
    caught wherever it sits (prompt, description, nested fields)."""
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            collect_strings(v, out)
    elif isinstance(value, list):
        for v in value:
            collect_strings(v, out)


def block(msg):
    print(f"frugal: {msg}", file=sys.stderr)
    return 2


def path_candidates(text):
    """Every form of each path-like token a glob should be tried against.

    A path reaches a worker quoted, in backticks, absolute, with ./ in front
    or as a `path:line` pointer, and a directory is often named without its
    slash, so each token is also tried without its wrapping, as every
    trailing part of itself, and with a slash appended.
    """
    out = set()
    for tok in re.split(r"[\s`'\"()\[\]{}<>,;=]+", text):
        tok = re.sub(r":\d+(?:-\d+)?$", "", tok.rstrip(".:!?")).replace("\\", "/")
        parts = [p for p in tok.split("/") if p not in ("", ".")]
        for i in range(len(parts)):
            tail = "/".join(parts[i:])
            out.update((tail, tail + "/"))
        if tok:
            out.add(tok)
    return out


def string_list(rule, key):
    """The rule's list of strings under `key`; None if it is anything else."""
    value = rule.get(key)
    if value is None:
        value = []
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


def _timed_out(signum, frame):
    raise TimeoutError


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0  # unparseable hook input: nothing to gate, fail open
    if payload.get("tool_name", "") != "Agent":
        return 0

    path = config_path(payload)
    if not os.path.exists(path):
        return 0  # gate is opt-in

    try:
        if hasattr(signal, "SIGALRM"):  # not on Windows
            signal.signal(signal.SIGALRM, _timed_out)
            signal.alarm(REGEX_SECONDS)
        return gate(path, payload)
    except Exception:
        return block(
            f"sensitivity gate could not evaluate {path} (malformed rule, or "
            "a pattern that did not finish); refusing to delegate (fail "
            "closed). Fix the file, or delete it to disable the gate.")


def gate(path, payload):
    try:
        with open(path) as f:
            config = json.load(f)
    except Exception:
        return block(
            f"sensitivity config at {path} is unreadable; refusing to delegate "
            "(fail closed). Fix the file, or delete it to disable the gate.")

    rules = config.get("rules") if isinstance(config, dict) else config
    if not isinstance(rules, list):
        return block(
            f"sensitivity config at {path} must be a list of rules or "
            '{"rules": [...]}; refusing to delegate (fail closed).')

    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("subagent_type") or "general-purpose"
    strings = []
    collect_strings(tool_input, strings)
    text = "\n".join(strings)
    candidates = path_candidates(text)

    for rule in rules:
        if not isinstance(rule, dict):
            return block(
                f"malformed rule in {path} (not an object); refusing to "
                "delegate (fail closed).")
        name = rule.get("name", "unnamed")
        allow, patterns, globs = (
            string_list(rule, key)
            for key in ("allow_agents", "patterns", "paths"))
        if allow is None or patterns is None or globs is None:
            return block(
                f"rule '{name}' in {path}: allow_agents, patterns and paths "
                "must each be a list of strings; refusing to delegate (fail "
                "closed).")

        hit = False
        for pat in patterns:
            try:
                if re.search(pat, text):
                    hit = True
                    break
            except re.error:
                return block(
                    f"rule '{name}' in {path} has an invalid regex; refusing "
                    "to delegate (fail closed).")
        if not hit:
            for glob in globs:
                if any(fnmatch.fnmatch(c, glob) for c in candidates):
                    hit = True
                    break

        if hit and target not in allow:
            return block(
                f"sensitivity rule '{name}' matched content in this Agent "
                f"spawn, and '{target}' is not in its allow_agents. This data "
                "must not be delegated; handle it inline in the main loop. "
                f"(Rule and allow-list live in {path}.)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
