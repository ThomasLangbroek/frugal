import json
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"


def main_transcript(tmp_path, model):
    path = tmp_path / "main.jsonl"
    path.write_text(json.dumps(
        {"message": {"role": "assistant", "model": model}}) + "\n")
    return str(path)


def spawn(tmp_path, main_model, agent="frugal:analyst", env=None, **tool_input):
    return subprocess.run(
        [sys.executable, str(HOOKS / "guard_tier.py")],
        input=json.dumps({
            "session_id": "s1", "tool_name": "Agent",
            "transcript_path": (main_transcript(tmp_path, main_model)
                                if main_model else ""),
            "tool_input": {"subagent_type": agent, **tool_input}}),
        text=True, capture_output=True,
        env={"TMPDIR": str(tmp_path), **(env or {})})


def test_analyst_allowed_above_opus(tmp_path):
    assert spawn(tmp_path, "claude-fable-5-2").returncode == 0


def test_analyst_blocked_on_opus_or_lower_main_loop(tmp_path):
    for model in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
        proc = spawn(tmp_path, model)
        assert proc.returncode == 2, model
        assert model in proc.stderr and "inline" in proc.stderr


def test_unknown_main_model_fails_open(tmp_path):
    assert spawn(tmp_path, None).returncode == 0
    proc = subprocess.run([sys.executable, str(HOOKS / "guard_tier.py")],
                          input="not json", text=True, capture_output=True)
    assert proc.returncode == 0


def test_other_agents_untouched(tmp_path):
    for agent in ("frugal:builder", "frugal:scout", "frugal:sage", "Explore"):
        assert spawn(tmp_path, "claude-opus-5-6", agent).returncode == 0, agent


def test_escapes(tmp_path):
    opus = "claude-opus-5-6"
    assert spawn(tmp_path, opus, model="sonnet").returncode == 0
    assert spawn(tmp_path, opus,
                 env={"FRUGAL_ALLOW_EXPENSIVE": "1"}).returncode == 0
    (tmp_path / "frugal-off-s1").touch()
    assert spawn(tmp_path, opus).returncode == 0


def test_reminder_states_whether_analyst_pays(tmp_path):
    def remind(model):
        return subprocess.run(
            [sys.executable, str(HOOKS / "toggle.py")],
            input=json.dumps({"session_id": "s1", "prompt": "hi",
                              "transcript_path": main_transcript(tmp_path, model)}),
            text=True, capture_output=True,
            env={"TMPDIR": str(tmp_path)}).stdout
    assert "claude-fable-5-2" in remind("claude-fable-5-2")
    assert "cheaper" in remind("claude-fable-5-2")
    assert "blocked" in remind("claude-opus-5-6")


def test_wired_in_hooks_json():
    hooks = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
    assert any("guard_tier.py" in h["command"]
               for b in hooks["PreToolUse"] if b.get("matcher") == "Agent"
               for h in b["hooks"])
