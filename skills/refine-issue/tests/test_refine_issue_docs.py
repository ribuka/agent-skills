"""Tests that refine-issue keeps its output format and pre-publish checks.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_MD = SKILL_DIR / "SKILL.md"
TEMPLATE = SKILL_DIR / "references" / "issue-template.md"
IMPLEMENT = SKILL_DIR / "references" / "implement.md"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _section(text: str, heading: str) -> str:
    return text.split(f"\n{heading}\n", 1)[1].split("\n#", 1)[0]


def test_output_format_matches_template() -> None:
    output_format = _section(SKILL_MD.read_text(encoding="utf-8"), "## Output format")
    template = TEMPLATE.read_text(encoding="utf-8")
    for label in ("Intent:", "Check:", "Passing:", "[auto]", "## Related issues"):
        assert label in output_format
        assert label in template


def test_skill_does_not_name_its_callers() -> None:
    for path in (SKILL_MD, TEMPLATE, IMPLEMENT):
        text = path.read_text(encoding="utf-8")
        for caller in ("orca-issue-coordinator", "detoxer", "ci-trimmer", "lookback"):
            assert caller not in text


def test_implement_option_continues_in_the_same_session() -> None:
    flat = _flat(SKILL_MD)
    inputs = flat.split("## Inputs", 1)[1].split("## Workflow", 1)[0]
    for phrase in ("`--implement`", "combines with `--no-interview`", "both modes"):
        assert phrase in inputs
    step = flat.split("### 10. Implement (only with `--implement`)", 1)[1]
    assert "Without `--implement`, end after step 9." in step
    assert "[implement.md](references/implement.md)" in step
    assert "git switch -c" not in flat
    implement = _flat(IMPLEMENT)
    for phrase in ("saved a markdown file", "in the order they were created",
                   "`git status --porcelain`", "`issue-<number>`", "`issue-<number>-2`",
                   "`git ls-remote --exit-code --heads origin <name>`",
                   "`git switch -c <name> origin/<default-branch>`",
                   "implement-review-merge skill in Standalone mode",
                   "`Closes #<number>`", "was not merged", "stop there"):
        assert phrase in implement
    frontmatter = SKILL_MD.read_text(encoding="utf-8").split("\n---", 1)[0]
    description = frontmatter.split("description:", 1)[1]
    assert "`--implement`" in description


def test_investigation_reads_related_issues_and_prs() -> None:
    step = _flat(SKILL_MD).split("### 2. Investigate the codebase", 1)[1].split("### 3.", 1)[0]
    for phrase in ("`gh issue list`", "`gh pr list`", "Related issues"):
        assert phrase in step


def test_verification_plan_covers_tools_and_measurement_variance() -> None:
    step = _flat(SKILL_MD).split("### 4. Plan how each acceptance criterion is verified", 1)[1]
    step = step.split("### 5.", 1)[0]
    for phrase in ("tool or permission", "attach an image", "at least 3 times",
                   "median", "spread", "`Passing:`"):
        assert phrase in step


def test_pre_publish_checks() -> None:
    step = _flat(SKILL_MD).split("### 6. Write the issue", 1)[1].split("### 7.", 1)[0]
    for phrase in ("consistent with both the Specification and the current code",
                   "count them again", "rests on a file and function you read",
                   "list every path that changes the state",
                   "no \"undecided\" or \"decide before starting\""):
        assert phrase in step


def test_interview_can_be_skipped_without_skipping_checks() -> None:
    step = _flat(SKILL_MD).split("### 5. Interview the user", 1)[1].split("### 6.", 1)[0]
    for phrase in ("`--no-interview`", "Do not skip steps 2–4 or the checks in step 6",
                   "marked `[auto]`", "Do not create a pre-merge check run by a person",
                   "`CONFIRM_BEFORE_PUBLISH`"):
        assert phrase in step
    report = _flat(SKILL_MD).split("### 9. Report", 1)[1]
    assert "`[auto]`" in report


def test_template_decisions_and_related_issues_rules() -> None:
    template = _flat(TEMPLATE)
    for phrase in ("inputs it handles poorly", "whether that is accepted",
                   "Never write \"undecided\" or \"decide before starting\"",
                   "decide it for each case", "run-to-run variation"):
        assert phrase in template


def test_verification_plan_covers_baseline_path_and_pr_ci_values() -> None:
    step = _flat(SKILL_MD).split("### 4. Plan how each acceptance criterion is verified", 1)[1]
    step = step.split("### 5.", 1)[0]
    for phrase in ("same entry point, data, and settings", "prototype",
                   "skips or replaces part of the path", "PR's own CI",
                   "pull request comment", "the run that counts"):
        assert phrase in step


def test_template_covers_baseline_path_and_pr_ci_values() -> None:
    template = _flat(TEMPLATE)
    for phrase in ("same entry point", "PR's own CI"):
        assert phrase in template


def test_interview_delegated_partway_marks_only_unasked_points_auto() -> None:
    step = _flat(SKILL_MD).split("### 5. Interview the user", 1)[1].split("### 6.", 1)[0]
    for phrase in ("partway through the interview", "only the points not asked yet",
                   "treat it as the answer to that question"):
        assert phrase in step
    done_when = _flat(SKILL_MD).split("## Done when", 1)[1].split("## Output format", 1)[0]
    assert "partway through the interview" in done_when


def test_interview_asks_about_the_requested_means_first() -> None:
    step = _flat(SKILL_MD).split("### 5. Interview the user", 1)[1].split("### 6.", 1)[0]
    assert "the requested means" in step


def test_section_headings_and_decision_separator_stay_ascii() -> None:
    output_format = " ".join(
        _section(SKILL_MD.read_text(encoding="utf-8"), "## Output format").split())
    assert "section headings" in output_format
    assert "section headings" in _flat(TEMPLATE)
    for heading in ("## Background", "## Goal", "## Specification", "## Related issues",
                    "## Out of scope", "## Implementation plan", "## Acceptance criteria",
                    "## Post-merge checks", "## Decisions"):
        assert heading in output_format
    assert "(`: `)" in output_format
    assert "(`：`)" in output_format
    step = _flat(SKILL_MD).split("### 6. Write the issue", 1)[1].split("### 7.", 1)[0]
    assert "section headings" in step
    assert "`: `" in step


def test_publish_writes_body_with_file_writing_tool() -> None:
    step = _flat(SKILL_MD).split("### 8. Publish", 1)[1].split("### 9.", 1)[0]
    assert "heredoc" in step
    assert "file-writing tool" in step
