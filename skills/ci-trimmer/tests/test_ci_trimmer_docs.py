"""Tests that ci-trimmer keeps its configuration, early exit, safety rules, and skips.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_MD = SKILL_DIR / "SKILL.md"
CONFIG = SKILL_DIR / "config.conf"
REFERENCES = SKILL_DIR / "references"
CAUSE_AND_FILING = REFERENCES / "cause-and-filing.md"

CONFIG_KEYS = (
    "ISSUE_LABEL",
    "MAX_ISSUES_PER_RUN",
    "CONFIRM_BEFORE_PUBLISH",
    "IMPLEMENT_FILED_ISSUES",
    "IMPLEMENT_WITH",
    "LOCAL_PROFILING",
)


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _step(number: int, path: Path = SKILL_MD) -> str:
    body = re.split(rf"### {number}\. ", _flat(path), maxsplit=1)[1]
    return re.split(r"### \d+\. ", body, maxsplit=1)[0]


def _section(heading: str) -> str:
    body = _flat(SKILL_MD).split(f"## {heading} ", 1)[1]
    return re.split(r" ## [A-Z]", body, maxsplit=1)[0]


def _config() -> dict[str, str]:
    values = {}
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def test_config_defines_exactly_the_documented_keys() -> None:
    assert set(_config()) == set(CONFIG_KEYS)
    configuration = _section("Configuration")
    for key in CONFIG_KEYS:
        assert f"| `{key}` |" in configuration


def test_config_defaults() -> None:
    assert _config() == {
        "ISSUE_LABEL": "ci-trimmer",
        "MAX_ISSUES_PER_RUN": "1",
        "CONFIRM_BEFORE_PUBLISH": "false",
        "IMPLEMENT_FILED_ISSUES": "false",
        "IMPLEMENT_WITH": "new-session",
        "LOCAL_PROFILING": "true",
    }


def test_rules_keep_steps_1_to_8_read_only() -> None:
    rules = _section("Rules")
    assert "Steps 1-8 are read-only on the code" in rules
    assert "never edit, format, or commit files, push, or create a branch or pull request" in rules
    assert "Code changes happen only in step 9, and only when `IMPLEMENT_FILED_ISSUES` is `true`" \
        in rules
    assert "Judge the signals of step 4 without any fixed number of seconds" in rules
    assert "drop a candidate that saves less than the minimum saving of [triage.md]" in rules


def test_step_4_stops_without_a_signal_before_local_tests() -> None:
    judge = _step(4)
    for signal in ("growing (`growing=yes`)", "a structural imbalance", "a near timeout"):
        assert signal in judge
    assert "If none is present, report the measurement and \"no signal\" and stop here" in judge
    assert "run no tests locally and file nothing" in judge
    assert "Only when step 4 found at least one signal, read [cause-and-filing.md]" \
        in _flat(SKILL_MD)
    signals = _flat(REFERENCES / "signals.md")
    for heading in ("## 1. Growing", "## 2. Structural imbalance", "## 3. Near timeout"):
        assert heading in signals


def test_arguments_skip_their_steps() -> None:
    inputs = _section("Inputs")
    assert "| `--measure-only` | Report the measurement (step 3) and stop" in inputs
    assert "| `--dry-run` | Skip filing and implementing (steps 7 and 9)" in inputs
    assert "Skip with `--measure-only`." in _step(2)
    assert "With `--measure-only`, report only the Measurement section" in _step(3)
    assert "Skip with `--dry-run`" in _step(7, CAUSE_AND_FILING)
    assert "Skip with `--dry-run` or when no issue was filed." in _step(9)


def test_local_profiling_uses_a_work_directory_and_removes_it() -> None:
    assert "work_dir.py" not in _flat(SKILL_MD)
    cause = _step(5, CAUSE_AND_FILING)
    assert "If `LOCAL_PROFILING` is `true`" in cause
    assert ("`uv run --no-project ~/.agents/skills/ci-trimmer/scripts/work_dir.py create "
            "--ref origin/<default-branch>`") in cause
    assert "--durations=0 --durations-min=0" in cause
    assert "~/.agents/skills/ci-trimmer/scripts/pytest_durations.py" in cause
    assert "Finally, also after an error, remove it" in cause
    assert "If `LOCAL_PROFILING` is `false`, use only the CI logs" in cause
    assert "CI numbers for every estimate in seconds" in cause


def test_skill_md_leaves_starting_the_implementation_to_the_guide() -> None:
    text = SKILL_MD.read_text(encoding="utf-8")
    for command in ("implement_issues.py", "agent launch"):
        assert command not in text
    assert "`IMPLEMENT_GUIDE`" in _step(9)
    assert "implement_issues.py" not in _flat(REFERENCES / "implement-orca.md")
    assert "agent launch" not in _flat(REFERENCES / "implement-new-session.md")


def test_implementation_modes() -> None:
    new_session = _flat(REFERENCES / "implement-new-session.md")
    assert ("uv run --no-project ~/.agents/skills/implement-review-merge/scripts/"
            "implement_issues.py") in new_session
    assert "--branch-prefix ci-trimmer --detach" in new_session
    orca = _flat(REFERENCES / "implement-orca.md")
    assert "<orca> agent launch --agent <claude|codex> --surface terminal --json" in orca
    assert "Use the orca-issue-coordinator skill to coordinate GitHub issues" in orca


def test_candidate_kinds_and_marker() -> None:
    candidate = _flat(REFERENCES / "candidate.md")
    assert "<!-- ci-trimmer fingerprint: <kind>:<workflow-file>:<job-group>:<topic> -->" \
        in candidate
    for kind in ("parallelize", "split-job", "shard", "rebalance", "move-step", "test-cost",
                 "cache", "measure"):
        assert f"`{kind}`" in candidate
        assert f"(`{kind}`)" in _flat(REFERENCES / "remedies.md")


def test_signals_leave_out_occasional_jobs_and_flag_a_long_critical_job_alone() -> None:
    signals = _flat(REFERENCES / "signals.md")
    assert "| `job: <job> min= median= max= iqr= runs=<k>/<n>` |" in signals
    assert "A job with `runs=<k>/<n>` where `k < n / 2` is an **occasional job**" in signals
    assert "leave it out of every signal and every estimate" in signals
    assert "- **Long critical job alone:**" in signals
    assert "`critical median - next median >= critical median / 3`" in signals
    assert "occasional jobs left out" in signals


def test_shard_count_is_finite_even_when_no_shard_gets_below_the_next_job() -> None:
    remedies = _flat(REFERENCES / "remedies.md")
    assert "Take the smallest `N` that brings one shard below the next job's median" in remedies
    assert ("When no `N` can (the next job's median is at most the setup, e.g. there is no "
            "other job), take the largest `N` whose step up from `N - 1` shards still saves at "
            "least the minimum saving of [triage.md](triage.md)") in remedies
    assert "the `N` is finite even when `iqr` is 0" in remedies
    assert "When even 2 shards save less than that over 1, there is no `shard` candidate" \
        in remedies


def test_report_shows_the_iqr_and_the_runs_of_each_job() -> None:
    report = _flat(REFERENCES / "report.md")
    assert "| Job | Min | Median | Max | IQR | Runs |" in report
    assert "| <job> | <s> | <s> | <s> | <s> | <k>/<n> |" in report


def test_triage_keeps_the_estimate_rules() -> None:
    triage = _flat(REFERENCES / "triage.md")
    assert "The whole CI time shrinks only down to the **new** critical job" in triage
    assert "Shortening a job that is not critical saves nothing" in triage
    assert "GitHub bills each job rounded up to whole minutes" in triage
    assert "`score = benefit * 2 - cost - risk`" in triage


def test_candidates_are_dropped_below_the_minimum_saving() -> None:
    assert ("The minimum saving is the larger of `iqr` on the critical job's `job:` line and "
            "30 s") in _flat(REFERENCES / "triage.md")
    with_max_min = {path.name for path in SKILL_DIR.rglob("*.md")
                    if "max - min" in _flat(path)}
    assert with_max_min == {"signals.md", "report.md"}


def test_every_reference_is_linked_from_skill_md() -> None:
    skill = SKILL_MD.read_text(encoding="utf-8")
    for path in sorted(REFERENCES.glob("*.md")):
        assert f"(references/{path.name})" in skill
