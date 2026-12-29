import re
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "agents"
EXPECTED = {
    "scout": "haiku",
    "extractor": "haiku",
    "researcher": "haiku",
    "mechanic": "sonnet",
    "builder": "sonnet",
    "analyst": "opus",
    "sage": "fable",
}
# model tier is one axis, thinking is another: a session at high effort
# otherwise makes a haiku scout deliberate over a grep
EXPECTED_EFFORT = {
    "scout": "low",
    "extractor": "low",
    "researcher": "low",
    "mechanic": "low",
    "builder": "medium",
    "analyst": "high",
    "sage": "high",
}
FOOTER_KEYS = ["RESULT:", "CHECKS-RUN:", "UNCERTAINTIES:", "ESCALATE:"]


def frontmatter(name):
    text = (AGENTS / f"{name}.md").read_text()
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert match, f"{name}.md missing frontmatter"
    fields = dict(
        line.split(":", 1)
        for line in match.group(1).splitlines()
        if ":" in line
    )
    return {k.strip(): v.strip() for k, v in fields.items()}, match.group(2)


def test_all_agents_exist_with_correct_model():
    for name, model in EXPECTED.items():
        fields, _ = frontmatter(name)
        assert fields["name"] == name
        assert fields["model"] == model
        assert len(fields["description"]) > 40


def test_all_agents_pin_effort():
    for name, effort in EXPECTED_EFFORT.items():
        fields, _ = frontmatter(name)
        assert fields.get("effort") == effort, (
            f"{name}.md effort is {fields.get('effort')!r}, expected {effort!r}")


def test_all_agents_carry_footer_contract():
    for name in EXPECTED:
        _, body = frontmatter(name)
        for key in FOOTER_KEYS:
            assert key in body, f"{name}.md body missing {key}"


def test_readonly_agents_cannot_edit():
    for name in ("scout", "extractor", "researcher", "analyst", "sage"):
        fields, _ = frontmatter(name)
        tools = fields.get("tools", "")
        assert "Edit" not in tools and "Write" not in tools


def test_writing_agents_carry_reply_cap():
    # the reply is re-ingested at main-loop rates; cap it on every tier
    # whose output is not already compression-ruled (scout/extractor are)
    for name in ("researcher", "mechanic", "builder", "analyst", "sage"):
        _, body = frontmatter(name)
        assert "Reply cap:" in body, f"{name}.md missing reply cap"


def test_researcher_cannot_read_local_files():
    # web access plus local file access lets a hostile page tell the worker
    # to read a file and send it out in a URL
    text = (Path(__file__).resolve().parent.parent
            / "agents" / "researcher.md").read_text()
    tools = next(line for line in text.splitlines() if line.startswith("tools:"))
    for tool in ("Read", "Grep", "Glob", "Bash"):
        assert tool not in tools
