import json
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"


def run(script, payload, tmp_path, env=None):
    cmd = ["bash"] if script.endswith(".sh") else [sys.executable]
    return subprocess.run(
        cmd + [str(HOOKS / script)], input=json.dumps(payload),
        text=True, capture_output=True,
        env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
             "TMPDIR": str(tmp_path),
             **(env or {})},
    )


def say(prompt, tmp_path, session="s1"):
    return run("toggle.py", {"session_id": session, "prompt": prompt},
               tmp_path).stdout


def explore(tmp_path, session="s1"):
    return run("guard_expensive.sh", {
        "session_id": session, "tool_name": "Agent",
        "tool_input": {"subagent_type": "Explore"}}, tmp_path).returncode


def grep(tmp_path, session="s1"):
    return run("guard_inline.py", {
        "session_id": session, "prompt_id": "p1", "tool_name": "Grep",
        "tool_input": {}}, tmp_path, env={"FRUGAL_INLINE_BUDGET": "0"}).returncode


def test_default_is_active(tmp_path):
    assert "FRUGAL ROUTING ACTIVE" in say("fix the login bug", tmp_path)
    assert explore(tmp_path) == 2
    assert grep(tmp_path) == 2


def test_off_phrases_switch_session_off_and_open_guards(tmp_path):
    for i, phrase in enumerate(("stop frugal", "Frugal off please",
                                "disable frugal for now", "pause frugal",
                                "don't use frugal this session",
                                "do not use frugal")):
        session = f"s{i}"
        out = say(phrase, tmp_path, session)
        assert "FRUGAL OFF" in out and "ROUTING ACTIVE" not in out, phrase
        assert explore(tmp_path, session) == 0, phrase
        assert grep(tmp_path, session) == 0, phrase


def test_off_persists_until_switched_on(tmp_path):
    say("frugal off", tmp_path)
    assert "FRUGAL OFF" in say("now refactor the parser", tmp_path)
    assert explore(tmp_path) == 0
    out = say("ok, frugal on again", tmp_path)
    assert "FRUGAL ROUTING ACTIVE" in out and "back on" in out
    assert explore(tmp_path) == 2
    assert grep(tmp_path) == 2


def test_off_is_per_session(tmp_path):
    say("stop frugal", tmp_path, "s1")
    assert "FRUGAL ROUTING ACTIVE" in say("hello", tmp_path, "s2")
    assert explore(tmp_path, "s2") == 2


def test_mentioning_frugal_does_not_toggle(tmp_path):
    for prompt in ("add opus to frugal", "how frugal is this approach?",
                   "is the frugal offer still open", "stop being so frugal"):
        assert "FRUGAL ROUTING ACTIVE" in say(prompt, tmp_path), prompt


def test_missing_session_or_garbage_fails_open(tmp_path):
    assert "FRUGAL ROUTING ACTIVE" in run(
        "toggle.py", {"prompt": "frugal off"}, tmp_path).stdout
    assert not list(tmp_path.iterdir())  # no shared flag for unknown sessions
    proc = subprocess.run([sys.executable, str(HOOKS / "toggle.py")],
                          input="not json", text=True, capture_output=True)
    assert proc.returncode == 0 and "FRUGAL ROUTING ACTIVE" in proc.stdout


def test_flag_without_session_id_switches_nothing_off(tmp_path):
    # `frugal-off-None` is one fixed name in a temp directory that may be
    # shared; it must not disable the guards for payloads with no session id
    (tmp_path / "frugal-off-None").touch()
    assert run("guard_expensive.sh", {
        "tool_name": "Agent", "tool_input": {"subagent_type": "Explore"}},
        tmp_path).returncode == 2
    assert run("guard_inline.py", {
        "prompt_id": "p1", "tool_name": "Grep", "tool_input": {}},
        tmp_path, env={"FRUGAL_INLINE_BUDGET": "0"}).returncode == 2
    sys.path.insert(0, str(HOOKS))
    from toggle import is_off
    assert not is_off(None)


def test_state_files_are_not_written_through_a_symlink(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (tmp_path / "frugal-off-s1").symlink_to(victim)
    (tmp_path / "frugal-inline-s2-p1").symlink_to(victim)
    say("frugal off", tmp_path)
    grep(tmp_path, session="s2")
    assert victim.read_text() == "keep"
