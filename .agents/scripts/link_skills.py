"""Make the skills of this repository visible under ~/.agents/skills.

Skills refer to each other as `~/.agents/skills/<name>/...`, which does not exist
where the repository was only cloned (e.g. a Claude Code cloud session). Run this
once there. For each `skills/<name>/` with a SKILL.md, it creates the symbolic
link `~/.agents/skills/<name>`. Whatever is already at that path stays as it is,
so running it again, or on a machine that is already set up, changes nothing.

Output (stdout), one line per skill:
  linked: <name>           the link was created
  ok: <name>               the path already leads to this repository's skill
  kept: <name> (<path>)    something else is there, and was left alone
  error: <name>: <reason>  no link could be created, or what was left alone has
                           no readable SKILL.md
Exit codes: 0 without an error line, 1 otherwise.

Run with: uv run --no-project .agents/scripts/link_skills.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


def readable_skill(path: Path) -> bool:
    """Whether the path is a skill an agent can read."""
    try:
        with (path / "SKILL.md").open("rb"):
            return True
    except OSError:
        return False


def link_skill(source: Path, installed: Path) -> str:
    """Link one skill unless something is at its path; return its output line."""
    name = source.name
    link = installed / name
    try:
        created = not os.path.lexists(link)
        if created:
            installed.mkdir(parents=True, exist_ok=True)
            link.symlink_to(source, target_is_directory=True)
        target = link.resolve()
    except (OSError, RuntimeError) as error:
        return f"error: {name}: {error}"
    if not readable_skill(link):
        return f"error: {name}: cannot read {link / 'SKILL.md'} ({target})"
    if created:
        return f"linked: {name}"
    return f"ok: {name}" if target == source.resolve() else f"kept: {name} ({target})"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    installed = Path.home() / ".agents" / "skills"
    sources = sorted(path.parent for path in SKILLS_DIR.glob("*/SKILL.md"))
    if not sources:
        print(f"error: no skills in {SKILLS_DIR}")
        return 1
    lines = [link_skill(source, installed) for source in sources]
    print("\n".join(lines))
    return 1 if any(line.startswith("error:") for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
