"""Tests that review-reset keeps its mechanical promises.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILLS_ROOT = SKILL_DIR.parent
INSTALLED_PATH = re.compile(r"~/\.agents/skills/([\w.-]+(?:/[\w.-]+)*)")
# A skill named in prose, e.g. "the `refine-issue` skill".
NAMED_SKILL = re.compile(r"`([a-z][a-z-]*)`\s+skill\b")
CALLERS = ("implement-review-merge", "orca-issue-coordinator")


def docs() -> list[Path]:
    return sorted(SKILL_DIR.rglob("*.md"))


def test_referenced_paths_and_skills_exist() -> None:
    paths: list[str] = []
    skills: list[str] = []
    for doc in docs():
        text = doc.read_text(encoding="utf-8")
        paths += INSTALLED_PATH.findall(text)
        skills += NAMED_SKILL.findall(text)
    assert paths and skills
    for name in paths + skills:
        assert (SKILLS_ROOT / name).exists(), name


def test_skill_does_not_name_its_callers() -> None:
    for doc in docs():
        text = doc.read_text(encoding="utf-8")
        for caller in CALLERS:
            assert caller not in text, (doc.name, caller)


def test_callers_use_only_defined_modes_and_recommendations() -> None:
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    modes = set(re.findall(r"^\| `(\w+) <pr>`", skill, re.M))
    assert modes == {"midway", "limit", "prepare"}
    for caller in CALLERS:
        text = "\n".join(path.read_text(encoding="utf-8")
                         for path in sorted((SKILLS_ROOT / caller).rglob("*.md")))
        used = set(re.findall(r"`(\w+) <pr>`", text))
        assert used and used <= modes, (caller, used)
        for value in ("restart", "merge", "extra-review", "stop"):
            assert f"`{value}`" in text and f"`{value}`" in skill, (caller, value)


def test_every_midway_recommendation_is_handled_by_the_implementer() -> None:
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    offered = re.findall(r"^\d\. `([\w-]+)`:", skill.split("\n`midway`:", 1)[1].split("\n### ", 1)[0], re.M)
    assert offered == ["decide", "simplify", "continue"]
    caller = (SKILLS_ROOT / "implement-review-merge" / "SKILL.md").read_text(encoding="utf-8")
    midway = caller.split("\n#### Midway diagnosis\n", 1)[1].split("\n### ", 1)[0]
    assert set(re.findall(r"^- `([\w-]+)`:", midway, re.M)) == set(offered)
