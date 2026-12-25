"""Tests that lookback documents its settings and gates implementation behind them.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_MD = SKILL_DIR / "SKILL.md"
CONFIG = SKILL_DIR / "config.conf"
REFERENCES = SKILL_DIR / "references"

CONFIG_KEYS = (
    "MAX_SESSIONS",
    "MAX_PARALLEL_READERS",
    "MAX_ISSUES_PER_RUN",
    "ISSUE_LABEL",
    "CONFIRM_BEFORE_PUBLISH",
    "IMPLEMENT_FILED_ISSUES",
    "IMPLEMENT_WITH",
)


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _section(heading: str) -> str:
    return _flat(SKILL_MD).split(f"## {heading}", 1)[1].split(" ## ", 1)[0]


def _step(number: int) -> str:
    body = re.split(rf"### {number}\. ", _flat(SKILL_MD), maxsplit=1)[1]
    return re.split(r"### \d+\. ", body, maxsplit=1)[0]


def _config() -> dict[str, str]:
    values = {}
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def test_config_defines_exactly_the_documented_keys() -> None:
    assert set(_config()) == set(CONFIG_KEYS)
    configuration = _section("Configuration")
    for key in CONFIG_KEYS:
        assert f"`{key}`" in configuration


def test_implementation_is_off_by_default() -> None:
    config = _config()
    assert config["IMPLEMENT_FILED_ISSUES"] == "false"
    assert config["IMPLEMENT_WITH"] == "new-session"


def test_analysis_and_filing_stay_read_only() -> None:
    rules = _section("Rules")
    for phrase in ("Steps 1-7 are read-only on every skill and every repository",
                   "Code changes happen only in step 8",
                   "only when `IMPLEMENT_FILED_ISSUES` is `true`"):
        assert phrase in rules
    description = SKILL_MD.read_text(encoding="utf-8").split("---", 2)[1]
    assert "Never edits the skill itself" in description


def test_step_8_runs_only_when_enabled() -> None:
    assert "If `IMPLEMENT_FILED_ISSUES` is `false`, stop here." in _step(7)
    implement = _step(8)
    assert implement.startswith("Implement (only when `IMPLEMENT_FILED_ISSUES` is `true`)")
    for phrase in ("Skip this step with `--dry-run` or when step 6 filed no issue",
                   "highest score first", "is not implemented"):
        assert phrase in implement


def test_dry_run_skips_filing_and_implementing() -> None:
    assert ("| `--dry-run` | Skip filing and implementing (steps 6 and 8); "
            "report every finding as unfiled. |") in _section("Inputs")


def test_skill_md_leaves_starting_the_implementation_to_the_guide() -> None:
    text = SKILL_MD.read_text(encoding="utf-8")
    for command in ("implement_issues.py", "agent launch"):
        assert command not in text
    assert "`IMPLEMENT_GUIDE`" in _step(8)
    assert "implement_issues.py" not in _flat(REFERENCES / "implement-orca.md")
    assert "agent launch" not in _flat(REFERENCES / "implement-new-session.md")


def test_implementation_modes() -> None:
    new_session = _flat(REFERENCES / "implement-new-session.md")
    for phrase in ("detached, and do not wait for it", "one at a time",
                   "implement-review-merge skill in Standalone mode",
                   "`lookback/issue-<number>`", "its own git worktree",
                   "stops at the first issue that is not merged",
                   "comments the reason on that issue",
                   "~/.agents/skills/implement-review-merge/scripts/implement_issues.py",
                   "--agent <claude|codex> --base <default-branch> --branch-prefix lookback"
                   " --detach", "--repo <repo> --issues <number> <number> ...",
                   "`started: <pid>`", "`summary: <path>`", "exit 1",
                   "the issues stay filed", "this session's work ends here"):
        assert phrase in new_session
    orca = _flat(REFERENCES / "implement-orca.md")
    for phrase in ("a new Orca agent that runs the orca-issue-coordinator skill",
                   "do not wait for it", "`ORCA_CLI_COMMAND`",
                   "<orca> agent launch --agent <claude|codex> --surface terminal --json",
                   "Use the orca-issue-coordinator skill to coordinate GitHub issues",
                   "`journaled`", "`handed-to-terminal`", "`result.launch.outcome.handle`",
                   "this session's work ends here", "the issues stay filed"):
        assert phrase in orca


def test_skill_does_not_name_other_skills_internals() -> None:
    text = SKILL_MD.read_text(encoding="utf-8")
    assert "implement-review-merge/config" not in text
    assert "UNATTENDED_" not in text


def test_linked_references_exist() -> None:
    for doc in (SKILL_MD, *(SKILL_DIR / "references").glob("*.md")):
        for target in re.findall(r"\]\(([\w./-]+\.md)\)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).is_file(), f"{doc.name}: {target}"


def test_documented_script_options_exist() -> None:
    script = "sessions.py"
    calls = [match for doc in (SKILL_MD, *(SKILL_DIR / "references").glob("*.md"))
             for match in re.findall(r"uv run --no-project ~/\.agents/skills/lookback/scripts/"
                                     + re.escape(script) + r"\s+\\\s+(find|digest)([^\n]*)",
                                     doc.read_text(encoding="utf-8"))]
    assert {command for command, _ in calls} == {"find", "digest"}
    for command, arguments in calls:
        usage = subprocess.run([sys.executable,
                                str(SKILL_DIR / "scripts" / script), command, "--help"],
                               capture_output=True, text=True, encoding="utf-8", check=True).stdout
        for option in re.findall(r"--[a-z-]+", arguments):
            assert option in usage, f"{command}: {option}"
