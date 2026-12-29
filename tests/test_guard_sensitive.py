import json
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "hooks" / "guard_sensitive.py"
ENV = {"PATH": "/usr/bin:/bin:/usr/local/bin"}

IBAN_RULE = [{"name": "pii", "patterns": [r"\bNL\d{2}[A-Z]{4}\d{10}\b"],
              "allow_agents": []}]


def run_guard(payload, env=None):
    return subprocess.run(
        ["python3", str(SCRIPT)],
        input=json.dumps(payload),
        text=True, capture_output=True,
        env={**ENV, **(env or {})},
    )


def spawn(prompt, agent="frugal:extractor"):
    return {"tool_name": "Agent",
            "tool_input": {"subagent_type": agent, "prompt": prompt}}


def write_config(tmp_path, data):
    cfg = tmp_path / "sensitivity.json"
    cfg.write_text(data if isinstance(data, str) else json.dumps(data))
    return {"FRUGAL_SENSITIVITY_CONFIG": str(cfg)}


def test_no_config_allows(tmp_path):
    env = {"FRUGAL_SENSITIVITY_CONFIG": str(tmp_path / "missing.json")}
    proc = run_guard(spawn("NL12ABCD3456789012"), env=env)
    assert proc.returncode == 0


def test_matching_pattern_blocks(tmp_path):
    env = write_config(tmp_path, IBAN_RULE)
    proc = run_guard(spawn("pay out to NL12ABCD3456789012 please"), env=env)
    assert proc.returncode == 2
    assert "pii" in proc.stderr


def test_allow_agents_bypasses(tmp_path):
    rule = [{"name": "pii", "patterns": [r"\bNL\d{2}[A-Z]{4}\d{10}\b"],
             "allow_agents": ["frugal:extractor"]}]
    env = write_config(tmp_path, rule)
    proc = run_guard(spawn("NL12ABCD3456789012", agent="frugal:extractor"), env=env)
    assert proc.returncode == 0


def test_non_matching_allows(tmp_path):
    env = write_config(tmp_path, IBAN_RULE)
    proc = run_guard(spawn("summarise the changelog for me"), env=env)
    assert proc.returncode == 0


def test_path_glob_blocks(tmp_path):
    rule = [{"name": "keys", "paths": ["*.pem"], "allow_agents": []}]
    env = write_config(tmp_path, rule)
    proc = run_guard(spawn("read config/tls/server.pem and summarise"), env=env)
    assert proc.returncode == 2
    assert "keys" in proc.stderr


def test_unparseable_config_blocks(tmp_path):
    env = write_config(tmp_path, "{ this is not json")
    proc = run_guard(spawn("anything"), env=env)
    assert proc.returncode == 2
    assert "fail closed" in proc.stderr


def test_invalid_regex_blocks(tmp_path):
    rule = [{"name": "bad", "patterns": ["("], "allow_agents": []}]
    env = write_config(tmp_path, rule)
    proc = run_guard(spawn("anything"), env=env)
    assert proc.returncode == 2
    assert "invalid regex" in proc.stderr


def test_non_agent_tool_ignored(tmp_path):
    env = write_config(tmp_path, IBAN_RULE)
    proc = run_guard({"tool_name": "Bash",
                      "tool_input": {"command": "echo NL12ABCD3456789012"}},
                     env=env)
    assert proc.returncode == 0


def test_garbage_input_allows():
    proc = subprocess.run(["python3", str(SCRIPT)], input="not json",
                          text=True, capture_output=True, env=ENV)
    assert proc.returncode == 0


def test_rules_dict_form(tmp_path):
    env = write_config(tmp_path, {"rules": IBAN_RULE})
    proc = run_guard(spawn("NL12ABCD3456789012"), env=env)
    assert proc.returncode == 2


PATH_RULE = [{"name": "secrets", "paths": ["secrets/**", "*.pem", ".env"]}]


def test_path_glob_matches_however_the_path_is_written(tmp_path):
    # the gate only matched a bare relative token, so every other spelling
    # of the same path went to the worker
    env = write_config(tmp_path, PATH_RULE)
    for prompt in ("read secrets/key.txt",
                   "read /repo/secrets/key.txt",
                   "read ./secrets/key.txt",
                   "read `secrets/key.txt`.",
                   'read "id_rsa.pem",',
                   "read /repo/.env",
                   "see certs/id_rsa.pem:10-20",
                   r"read C:\repo\secrets\key.txt",
                   "summarise every file in the secrets directory"):
        proc = run_guard(spawn(prompt), env=env)
        assert proc.returncode == 2, f"not blocked: {prompt}"


def test_path_glob_leaves_unrelated_paths_alone(tmp_path):
    env = write_config(tmp_path, PATH_RULE)
    proc = run_guard(spawn("read src/app.py:12 and docs/environment.md"), env=env)
    assert proc.returncode == 0


def test_wrongly_typed_rule_fields_block(tmp_path):
    # these raised TypeError, exited 1 and let the spawn through; a string
    # allow_agents was a substring test that allowed any agent named in it
    for rule in ({"name": "p", "patterns": [123]},
                 {"name": "p", "paths": [1]},
                 {"name": "p", "patterns": "NL"},
                 {"name": "p", "patterns": ["NL"],
                  "allow_agents": "frugal:extractor-and-more"}):
        env = write_config(tmp_path, [rule])
        proc = run_guard(spawn("NL12ABCD3456789012"), env=env)
        assert proc.returncode == 2, f"not blocked: {rule}"
        assert "fail closed" in proc.stderr


def test_runaway_regex_blocks_instead_of_hanging(tmp_path, monkeypatch):
    import importlib.util
    import io
    import signal
    import pytest
    if not hasattr(signal, "SIGALRM"):
        pytest.skip("no SIGALRM on this platform")
    spec = importlib.util.spec_from_file_location("guard_sensitive", SCRIPT)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    monkeypatch.setattr(guard, "REGEX_SECONDS", 1)
    monkeypatch.setenv("FRUGAL_SENSITIVITY_CONFIG", write_config(
        tmp_path, [{"name": "p", "patterns": ["(a+)+$"]}]
    )["FRUGAL_SENSITIVITY_CONFIG"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(spawn("a" * 40 + "b"))))
    try:
        assert guard.main() == 2
    finally:
        signal.alarm(0)
