"""Tests that SKILL.md and references/ keep their mechanical promises.

Only checks that break silently: referenced paths exist, scripts are called
with `uv run --no-project`, options passed to a script exist in its argument
definitions, and the cross-skill contracts with quota-guard and
implement-review-merge hold. The instruction wording is not pinned, except the
prohibitions that SKILL.md must show before any reference is read.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SKILL_DIR.parent
QUOTA_GUARD_MD = SKILLS_ROOT / "quota-guard" / "SKILL.md"
IMPLEMENT_MD = SKILLS_ROOT / "implement-review-merge" / "SKILL.md"
WORKER_MD = IMPLEMENT_MD.parent / "references" / "worker.md"

# `references/<file>.md` named as Orca's own (loaded through the Orca CLI).
ORCA_REFERENCE = re.compile(r"(?:Orca's `|--reference )references/[\w.-]+\.md")
OWN_REFERENCE = re.compile(r"(?<![\w/])references/([\w.-]+\.md)")
SKILL_DIR_PATH = re.compile(r"<skill-dir>/(scripts/[\w.-]+)")
INSTALLED_PATH = re.compile(r"~/\.agents/skills/([\w.-]+)((?:/[\w.-]+)*)")
DOC_LINK = re.compile(r"\]\(([\w./-]+\.md)\)")
# Read only in the situation each covers (a script's guide output, or a step of SKILL.md).
SITUATION_REFERENCES = ("quota-check.md", "start-failures.md", "unfound-terminal.md",
                        "run-completion.md", "asking-the-user.md", "added-issues.md",
                        "remaining-criteria.md")
# A script name, then its arguments up to the end of the code span or line.
SCRIPT_CALL = re.compile(r"(?P<dir>[^\s`\"]*?)(?P<name>\b[\w-]+\.py)\"?(?P<args>[^`\n]*)")
OPTION = re.compile(r"(?<![\w-])--[a-z][\w-]*")
# The leading name strings of an `add_argument(...)` call.
ARGUMENT_NAMES = re.compile(r"""add_argument\(\s*((?:["'][^"']*["']\s*,\s*)+)""")


def docs() -> list[Path]:
    return [SKILL_DIR / "SKILL.md", *sorted((SKILL_DIR / "references").glob("*.md"))]


def flat(doc: Path) -> str:
    return re.sub(r"\s+", " ", doc.read_text(encoding="utf-8"))


def test_referenced_paths_exist() -> None:
    checked = 0
    for doc in docs():
        text = ORCA_REFERENCE.sub("", flat(doc))
        paths = [SKILL_DIR / "references" / name for name in OWN_REFERENCE.findall(text)]
        paths += [SKILL_DIR / rel for rel in SKILL_DIR_PATH.findall(text)]
        paths += [SKILLS_ROOT / name / rel.lstrip("/") for name, rel in INSTALLED_PATH.findall(text)]
        for path in paths:
            assert path.exists(), (doc.name, str(path.relative_to(SKILLS_ROOT)))
        checked += len(paths)
    assert checked > 0


def test_doc_links_resolve_and_skill_md_links_every_situation_reference() -> None:
    for doc in docs():
        for link in DOC_LINK.findall(flat(doc)):
            assert (doc.parent / link).is_file(), (doc.name, link)
    linked = set(DOC_LINK.findall(flat(SKILL_DIR / "SKILL.md")))
    assert {f"references/{name}" for name in SITUATION_REFERENCES} <= linked


def test_review_limit_options_are_restart_merge_and_stop() -> None:
    text = (SKILL_DIR / "references" / "review-limit.md").read_text(encoding="utf-8")
    assert re.findall(r"^\| [^|]+ \| `([\w-]+)` \|$", text, re.M) == ["restart", "merge", "stop"]


@pytest.mark.parametrize("prohibition", [
    "Never call `AskUserQuestion`, `request_user_input_async`, or another input UI yourself.",
    "do not rerun the start until you have read [Start failures](references/start-failures.md)",
    "Do not add or dispatch Issues that appear during the Run",
    "never merge without the draft comment for the remaining criteria",
    "Never create an Issue for the remaining criteria",
    "Never create an Issue yourself",
    "delete the Run's temporary files only with `cleanup_run.py`",
])
def test_skill_md_shows_the_prohibitions_before_any_reference_is_read(prohibition: str) -> None:
    assert prohibition in flat(SKILL_DIR / "SKILL.md")


def test_script_calls_use_uv_run_no_project() -> None:
    called = 0
    for doc in docs():
        text = doc.read_text(encoding="utf-8")
        called += len(re.findall(
            r"uv run --no-project\s+(?:<skill-dir>/scripts/|~/\.agents/skills/)", text))
        bare = re.findall(r"uv run\s+(?:<skill-dir>/scripts/|~/\.agents/skills/)\S*", text)
        assert bare == [], (doc.name, bare)
    assert called > 0


def resolve_script(directory: str, name: str) -> Path:
    """Resolve a script by the skill directory it is named under."""
    installed = re.search(r"~/\.agents/skills/([\w.-]+)/", directory)
    if installed:
        return SKILLS_ROOT / installed.group(1) / "scripts" / name
    own = SKILL_DIR / "scripts" / name
    if directory.startswith("<skill-dir>/") or own.is_file():
        return own
    # A placeholder directory (e.g. `<quota-guard>`): the name must be unique.
    found = sorted(SKILLS_ROOT.glob(f"*/scripts/{name}"))
    assert len(found) == 1, (directory + name, found)
    return found[0]


def test_documented_script_options_exist() -> None:
    checked = 0
    for doc in docs():
        for line in doc.read_text(encoding="utf-8").splitlines():
            for call in SCRIPT_CALL.finditer(line):
                # Options after a bare `--` pass through to another command.
                args = re.sub(r"(?:^|\s)--(?:\s.*)?$", "", call["args"])
                options = OPTION.findall(args)
                if not options:
                    continue
                script = resolve_script(call["dir"], call["name"])
                defined = {name for names in ARGUMENT_NAMES.findall(script.read_text(encoding="utf-8"))
                           for name in re.findall(r"[\"'](--[\w-]+)[\"']", names)}
                for option in options:
                    assert option in defined, (doc.name, call["name"], option)
                checked += len(options)
    assert checked > 0


def test_sync_line_formats_match_the_worker_contract() -> None:
    # A bare `sync:` names the lines, not a format.
    formats = set(re.findall(r"`(sync: [^`]+)`", flat(SKILL_DIR / "SKILL.md")))
    assert formats
    worker = flat(WORKER_MD)
    for line in formats:
        assert f"`{line}`" in worker or f"`{line} " in worker, line


def test_docs_do_not_name_quota_guard_storage_paths() -> None:
    for doc in docs():
        text = doc.read_text(encoding="utf-8")
        for path in ("quota-guard/checkpoints", ".claude/quota-guard", ".codex/quota-guard"):
            assert path not in text, (doc.name, path)


def test_quota_guard_does_not_name_this_skill() -> None:
    assert "orca-issue-coordinator" not in QUOTA_GUARD_MD.read_text(encoding="utf-8")


def test_followup_candidates_use_the_table_of_the_implement_skill() -> None:
    header = re.compile(r"\| # \| 候補 \|.*\|")
    completion = (SKILL_DIR / "references" / "run-completion.md").read_text(encoding="utf-8")
    defined = header.findall(IMPLEMENT_MD.read_text(encoding="utf-8"))
    assert len(defined) == 1
    assert header.findall(completion) == defined


def test_every_followup_candidate_gets_a_value() -> None:
    completion = flat(SKILL_DIR / "references" / "run-completion.md")
    assert "Every row has a value and no empty cell." in completion
    assert "start its 理由 with `Coordinator の評価: `" in completion
    for phrase in ("without that line", "without a `起票の価値:` line", "Do not rate"):
        assert phrase not in completion, phrase
    # The other places where a candidate starts carry a value too.
    references = SKILL_DIR / "references"
    assert "**起票の価値**：<高|中|低>（Coordinator の評価: " in flat(references / "remaining-criteria.md")
    assert "`follow-up candidates:` with the table" in flat(references / "review-limit.md")
    # A diagnosis that forgot the field is not repeated, so its findings are read from the text.
    assert "Each `outside-diff` must finding in a review diagnosis that its `follow-up candidates:` lacks" in completion


def test_only_the_pre_dispatch_check_gets_an_inline_spec() -> None:
    # Briefs and handoffs go through `--spec-file`; only one short brief is inline.
    inline = [(doc.name, line.strip()) for doc in docs()
              for line in doc.read_text(encoding="utf-8").splitlines()
              for _ in re.findall(r'--spec "', line)]
    assert len(inline) == 1, inline
    name, line = inline[0]
    assert name == "SKILL.md" and '--task-title "pre-dispatch check"' in line, inline
