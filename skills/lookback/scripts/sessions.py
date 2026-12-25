#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# ///
"""Find and condense past Claude Code / Codex sessions that used a skill.

Commands:

  find <skill> [--since <ref|date>] [--agent claude|codex|all] [--limit N]
      Resolve the installed skill, fix the review window, and list the
      sessions that invoked the skill inside it, newest first.

      The window starts when the skill took its current form: the commit time
      of the newest first-parent commit at HEAD of the skill's checkout that
      changed the skill directory (tests/ excluded), or the latest time an
      uncommitted change in it (edit, new file, rename, or deletion) can have
      happened, whichever is later. Outside git, the newest modification time of a file in the
      skill directory (tests/ excluded). --since <ref|date> replaces it.

      Output (exit 0), one `key: value` line each, then the sessions:
        skill_dir: <resolved skill directory>
        repo: <git top level of the skill's checkout, or empty>
        since: <ISO 8601 UTC>
        basis: commit <sha> <subject> | uncommitted <path> | mtime <path> | --since <value>
        sessions: <count found> (<count listed>)
        unreadable: <count of log files that could not be read>
        session: <agent>\t<path>\t<first invocation>\t<invocations>\t<cwd>

  find --all [--since <ref|date>] [--agent claude|codex|all] [--limit N]
      The same for every installed skill whose checkout is the repository of
      the current directory (worktrees of one repository are the same
      repository). Each skill keeps its own window and its own limit N; every
      log file is scanned once.

      Output (exit 0); each skill's sessions follow its line, newest first:
        repo: <git top level of the skills' checkout>
        skills: <count>
        unreadable: <count of log files that could not be read>
        skill: <name>\t<skill_dir>\t<since>\t<basis>\t<found>\t<listed>
        session: <name>\t<agent>\t<path>\t<first invocation>\t<invocations>\t<cwd>
        skill_error: <name>\t<why its window cannot be fixed>

  digest <path> [--from <ISO 8601>] [--max-chars N]
      Print a condensed transcript of one session file: user and assistant
      text, tool calls with shortened input, and failed tool results.

Codex logs are read both plain (.jsonl) and compressed (.jsonl.zst, needs
Python 3.14 or later); of a log present in both forms, only the plain one.

An invocation is an explicit skill call (Claude Code: the Skill tool or a
`/<skill>` command; Codex: an injected `<skill>` block) or, for Codex, a tool
call that reads the skill's SKILL.md. Invocations after the session's first
lookback invocation are ignored: that part of the session reviews the skill
rather than uses it.

Exit 1 with `error: ...` on stderr when the skill is not installed, an
argument is invalid, --all finds no repository or no skill of it, or digest
cannot read its file. A log that find cannot read is only counted.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SELF_NAME = "lookback"
INSTALL_ROOTS = (Path.home() / ".agents" / "skills", Path.home() / ".claude" / "skills")
CLAUDE_ROOT = Path.home() / ".claude" / "projects"
CODEX_ROOT = Path.home() / ".codex" / "sessions"
EXCLUDED_DIRS = ("tests", "__pycache__")
SCAN_WORKERS = 4
TEXT_LIMIT = 600
TOOL_INPUT_LIMIT = 300


class LookbackError(Exception):
    """An argument or the environment does not allow the command to run."""


class UnreadableLog(LookbackError):
    """A session file cannot be opened or decompressed."""


@dataclass
class Window:
    skill_dir: Path
    repo: str
    since: datetime
    basis: str


@dataclass
class Session:
    agent: str
    path: Path
    first: datetime
    count: int
    cwd: str


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(text: str) -> datetime | None:
    try:
        return _utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def _git(repo: Path, *args: str) -> str | None:
    """Run git in repo and return stdout, or None when it fails."""
    git = shutil.which("git")
    if git is None:
        return None
    result = subprocess.run([git, "-C", str(repo), *args], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", check=False)
    return result.stdout.rstrip() if result.returncode == 0 else None


def resolve_skill_dir(skill: str, roots: tuple[Path, ...] = INSTALL_ROOTS) -> Path:
    """Return the real directory of the installed skill."""
    for root in roots:
        candidate = root / skill
        if (candidate / "SKILL.md").is_file():
            return candidate.resolve()
    raise LookbackError(f"skill not installed: {skill} (looked in {', '.join(map(str, roots))})")


def _common_dir(path: Path) -> Path | None:
    """Return the git directory all worktrees of path's repository share, or None."""
    common = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).resolve() if common else None


def repo_skills(cwd: Path, roots: tuple[Path, ...] = INSTALL_ROOTS) -> dict[str, Path]:
    """Return {name: real directory} of the installed skills in cwd's repository, by name."""
    common = _common_dir(cwd)
    if common is None:
        raise LookbackError(f"--all needs a git checkout as the current directory: {cwd}")
    installed: dict[str, Path] = {}
    for root in roots:
        for entry in root.iterdir() if root.is_dir() else ():
            if (entry / "SKILL.md").is_file():
                installed.setdefault(entry.name, entry.resolve())
    skills = {name: path for name, path in sorted(installed.items()) if _common_dir(path) == common}
    if not skills:
        raise LookbackError(f"no installed skill belongs to the repository of {cwd}")
    return skills


def _skill_files(skill_dir: Path) -> Iterator[Path]:
    for path in skill_dir.rglob("*"):
        rel = path.relative_to(skill_dir).parts
        if path.is_file() and rel[0] not in EXCLUDED_DIRS and "__pycache__" not in rel:
            yield path


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)


def resolve_since(value: str, checkout: Path | None) -> datetime:
    """Return the time --since names: a date, or the commit time of one commit in checkout."""
    start = _parse_time(value)
    if start is None and checkout:
        sha = _git(checkout, "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}") or ""
        if re.fullmatch(r"[0-9a-f]{40,64}", sha):  # not a range or an exclusion
            start = _parse_time(_git(checkout, "log", "-1", "--format=%cI", sha, "--") or "")
    if start is None:
        raise LookbackError(f"--since is neither a date nor a commit: {value}")
    return start


def fix_window(skill_dir: Path, since: str | None = None) -> Window:
    """Return the review window of the skill (see the module docstring)."""
    top = _git(skill_dir, "rev-parse", "--show-toplevel")
    repo = str(Path(top).resolve()) if top else ""
    if since:
        start = resolve_since(since, Path(repo) if repo else None)
        return Window(skill_dir, repo, start, f"--since {since}")
    if not repo:
        newest = max(_skill_files(skill_dir), key=lambda p: p.stat().st_mtime)
        return Window(skill_dir, repo, _mtime(newest), f"mtime {newest}")
    rel = skill_dir.relative_to(Path(repo)).as_posix()
    pathspec = [rel, *(f":(exclude){rel}/{name}" for name in EXCLUDED_DIRS)]
    line = _git(Path(repo), "log", "-1", "--first-parent", "--format=%H%x09%cI%x09%s",
                "HEAD", "--", *pathspec)
    if not line:
        raise LookbackError(f"no commit at HEAD touches {rel}; pass --since")
    sha, committed, subject = line.split("\t", 2)
    start, basis = _parse_time(committed), f"commit {sha[:12]} {subject}"
    for path, changed in _uncommitted_changes(Path(repo), pathspec, skill_dir):
        if changed > start:
            start, basis = changed, f"uncommitted {path}"
    return Window(skill_dir, repo, start, basis)


def _nearest_dir_mtime(path: Path, stop: Path) -> datetime:
    """Return the modification time of the nearest existing directory above path."""
    parent = path.parent
    while not parent.is_dir() and parent != stop:
        parent = parent.parent
    return _mtime(parent if parent.is_dir() else stop)


def _uncommitted_changes(repo: Path, pathspec: list[str], skill_dir: Path) -> Iterator[tuple[Path, datetime]]:
    """Yield each uncommitted change in the skill with the latest time it can have happened.

    A file's own mtime dates an edit. A deletion, or a file that appeared
    (untracked, renamed, copied), also changes its directory, whose mtime is
    then the bound; a deleted directory falls back to the nearest existing
    ancestor. These bounds are never earlier than the change.
    """
    status = _git(repo, "status", "--porcelain=v1", "-z",
                  "--untracked-files=all", "--", *pathspec) or ""
    entries = iter(status.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        code, path = entry[:2], repo / entry[3:]
        times = []
        if "R" in code or "C" in code:
            old = repo / next(entries, "")
            times.append(_nearest_dir_mtime(old, skill_dir))
        if path.is_file():
            times.append(_mtime(path))
        if not path.is_file() or "?" in code or "R" in code or "C" in code:
            times.append(_nearest_dir_mtime(path, skill_dir))
        yield path, max(times)


def _claude_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content
                         if isinstance(item, dict) and item.get("type") == "text")
    return ""


def _claude_invoked(record: dict) -> list[str]:
    """Return the skill names a Claude Code transcript record invokes."""
    message = record.get("message") or {}
    if record.get("type") == "user":
        return re.findall(r"<command-name>/([\w:.-]+)</command-name>", _claude_text(message.get("content")))
    if record.get("type") == "assistant" and isinstance(message.get("content"), list):
        return [item.get("input", {}).get("skill", "") for item in message["content"]
                if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "Skill"]
    return []


def _codex_invoked(record: dict) -> list[str]:
    """Return the skill names a Codex rollout record invokes or reads."""
    payload = record.get("payload") or {}
    if record.get("type") != "response_item":
        return []
    if payload.get("type") == "message" and payload.get("role") == "user":
        text = "\n".join(item.get("text", "") for item in payload.get("content") or []
                         if isinstance(item, dict))
        return re.findall(r"<skill>\s*<name>([\w:.-]+)</name>", text)
    if payload.get("type") in ("function_call", "custom_tool_call"):
        args = str(payload.get("arguments") or payload.get("input") or "")
        return re.findall(r"skills[\\/]+([\w.-]+)[\\/]+SKILL\.md", args)
    return []


def _is_compressed(path: Path) -> bool:
    return path.suffix == ".zst"


def _read_log(path: Path) -> bytes:
    """Return the content of a session file, decompressed when it is a .zst file."""
    try:
        data = path.read_bytes()
        if not _is_compressed(path):
            return data
        from compression import zstd  # Python 3.14+; plain logs do not need it
    except (OSError, ImportError) as error:
        raise UnreadableLog(f"cannot read {path}: {error}") from error
    try:
        return zstd.decompress(data)
    except zstd.ZstdError as error:
        raise UnreadableLog(f"cannot read {path}: {error}") from error


def _records(path: Path) -> Iterator[dict]:
    for line in _read_log(path).splitlines():
        try:
            record = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            yield record


def scan_file(path: Path, agent: str, windows: dict[str, datetime]) -> dict[str, Session]:
    """Return {skill: its invocations in the file} for each skill invoked since its window start.

    Raise UnreadableLog when the file has to be read but cannot be.
    """
    current = list(windows)
    if not _is_compressed(path):  # a compressed file can be older than its last record
        try:
            modified = _mtime(path)
        except OSError as error:
            raise UnreadableLog(f"cannot read {path}: {error}") from error
        current = [skill for skill, since in windows.items() if modified >= since]
    data = _read_log(path) if current else b""
    wanted = {skill for skill in current if skill.encode() in data}
    if not wanted:
        return {}
    invoked = _claude_invoked if agent == "claude" else _codex_invoked
    needles = [name.encode() for name in wanted | {SELF_NAME}]
    found: dict[str, Session] = {}
    cwd = ""
    for line in data.splitlines():
        if cwd and not any(needle in line for needle in needles):
            continue
        try:
            record = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        cwd = cwd or record.get("cwd") or (record.get("payload") or {}).get("cwd") or ""
        names = invoked(record)
        if SELF_NAME in names:
            wanted &= {SELF_NAME}
            if not wanted:
                break
        stamp = _parse_time(str(record.get("timestamp", "")))
        for skill in wanted.intersection(names):
            if stamp is None or stamp < windows[skill]:
                continue
            session = found.setdefault(skill, Session(agent, path, stamp, 0, ""))
            session.count += 1
    for session in found.values():
        session.cwd = cwd
    return found


def _scan_job(job: tuple[Path, str, dict[str, datetime]]) -> dict[str, Session] | None:
    """Return scan_file's result, or None when the file cannot be read."""
    try:
        return scan_file(*job)
    except UnreadableLog:
        return None


def _log_files(agent: str, root: Path) -> list[Path]:
    """Return the agent's session files under root, each session once."""
    if agent == "claude":
        return list(root.glob("*/*.jsonl"))
    plain = list(root.glob("**/rollout-*.jsonl"))
    known = set(plain)
    return plain + [path for path in root.glob("**/rollout-*.jsonl.zst") if path.with_suffix("") not in known]


def find_sessions(windows: dict[str, datetime], agent: str, claude_root: Path = CLAUDE_ROOT,
                  codex_root: Path = CODEX_ROOT, workers: int = SCAN_WORKERS) -> tuple[dict[str, list[Session]], int]:
    """Return {skill: sessions that invoked it since its window start, newest first}
    and the number of files that could not be read.

    Every file is scanned once for all skills, in up to `workers` processes
    (1: in this process).
    """
    found: dict[str, list[Session]] = {skill: [] for skill in windows}
    if not windows:
        return found, 0
    jobs = [(path, name, windows) for name, root in (("claude", claude_root), ("codex", codex_root))
            if agent in (name, "all") and root.is_dir() for path in _log_files(name, root)]
    if workers == 1 or len(jobs) < 2:
        results = [_scan_job(job) for job in jobs]
    else:
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:
            results = list(pool.map(_scan_job, jobs, chunksize=8))
    for result in results:
        for skill, session in (result or {}).items():
            found[skill].append(session)
    for sessions in found.values():
        sessions.sort(key=lambda s: s.first, reverse=True)
    return found, results.count(None)


def _short(text: str, limit: int) -> str:
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " …"


def _claude_digest(record: dict) -> Iterator[str]:
    kind = record.get("type")
    if kind not in ("user", "assistant") or record.get("isMeta") or record.get("isSidechain"):
        return
    message = record.get("message") or {}
    content = message.get("content")
    if kind == "user" and isinstance(content, str):
        yield f"USER: {_short(content, TEXT_LIMIT)}"
        return
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and item.get("text", "").strip():
            yield f"{'USER' if kind == 'user' else 'ASSISTANT'}: {_short(item['text'], TEXT_LIMIT)}"
        elif item.get("type") == "tool_use":
            yield f"TOOL {item.get('name')}: {_short(json.dumps(item.get('input'), ensure_ascii=False), TOOL_INPUT_LIMIT)}"
        elif item.get("type") == "tool_result" and item.get("is_error"):
            yield f"TOOL ERROR: {_short(_claude_text(item.get('content')) or str(item.get('content')), TEXT_LIMIT)}"


def _codex_digest(record: dict) -> Iterator[str]:
    payload = record.get("payload") or {}
    if record.get("type") != "response_item":
        return
    kind = payload.get("type")
    if kind == "message" and payload.get("role") in ("user", "assistant"):
        text = "\n".join(item.get("text", "") for item in payload.get("content") or []
                         if isinstance(item, dict))
        if text.strip() and not text.lstrip().startswith(("<environment_context>", "<skill>", "# AGENTS.md")):
            yield f"{payload['role'].upper()}: {_short(text, TEXT_LIMIT)}"
    elif kind in ("function_call", "custom_tool_call"):
        args = str(payload.get("arguments") or payload.get("input") or "")
        yield f"TOOL {payload.get('name')}: {_short(args, TOOL_INPUT_LIMIT)}"
    elif kind in ("function_call_output", "custom_tool_call_output"):
        output = str(payload.get("output") or "")
        if re.search(r"exit[ _]code\W{0,3}[1-9]", output, re.I):
            yield f"TOOL ERROR: {_short(output, TEXT_LIMIT)}"


def digest(path: Path, start: datetime | None, max_chars: int) -> str:
    """Return a condensed transcript of the session file."""
    agent_digest = _codex_digest if path.name.startswith("rollout-") else _claude_digest
    lines: list[str] = []
    total = 0
    for record in _records(path):
        stamp = _parse_time(str(record.get("timestamp", "")))
        if start and (stamp is None or stamp < start):
            continue
        for line in agent_digest(record):
            entry = f"[{_iso(stamp) if stamp else '?'}] {line}"
            total += len(entry) + 1
            if total > max_chars:
                lines.append(f"… truncated at {max_chars} characters; rerun with --from to read further")
                return "\n".join(lines)
            lines.append(entry)
    return "\n".join(lines)


def _print_skill(skill: str, since: str | None, agent: str, limit: int) -> None:
    """Print the window and the sessions of one skill."""
    window = fix_window(resolve_skill_dir(skill, INSTALL_ROOTS), since)
    found, unreadable = find_sessions({skill: window.since}, agent, CLAUDE_ROOT, CODEX_ROOT, SCAN_WORKERS)
    sessions = found[skill]
    print(f"skill_dir: {window.skill_dir}")
    print(f"repo: {window.repo}")
    print(f"since: {_iso(window.since)}")
    print(f"basis: {window.basis}")
    print(f"sessions: {len(sessions)} ({min(len(sessions), limit)})")
    print(f"unreadable: {unreadable}")
    for s in sessions[:limit]:
        print(f"session: {s.agent}\t{s.path}\t{_iso(s.first)}\t{s.count}\t{s.cwd}")


def _print_all_skills(since: str | None, agent: str, limit: int) -> None:
    """Print the windows and the sessions of every skill of the current repository."""
    skills = repo_skills(Path.cwd(), INSTALL_ROOTS)
    repo = str(Path(_git(next(iter(skills.values())), "rev-parse", "--show-toplevel") or "").resolve())
    # A commit is resolved once, here: the skills' checkout can be at another HEAD.
    start = resolve_since(since, Path.cwd()) if since else None
    windows: dict[str, Window] = {}
    errors: dict[str, str] = {}
    for name, skill_dir in skills.items():
        try:
            windows[name] = (Window(skill_dir, repo, start, f"--since {since}") if start
                             else fix_window(skill_dir))
        except LookbackError as error:
            errors[name] = str(error)
    found, unreadable = find_sessions({name: window.since for name, window in windows.items()},
                                      agent, CLAUDE_ROOT, CODEX_ROOT, SCAN_WORKERS)
    print(f"repo: {repo}")
    print(f"skills: {len(skills)}")
    print(f"unreadable: {unreadable}")
    for name in skills:
        if name in errors:
            print(f"skill_error: {name}\t{errors[name]}")
            continue
        window, sessions = windows[name], found[name]
        basis = " ".join(window.basis.split())
        print(f"skill: {name}\t{window.skill_dir}\t{_iso(window.since)}\t{basis}"
              f"\t{len(sessions)}\t{min(len(sessions), limit)}")
        for s in sessions[:limit]:
            print(f"session: {name}\t{s.agent}\t{s.path}\t{_iso(s.first)}\t{s.count}\t{s.cwd}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("find", help="fix the window and list sessions that used the skill")
    find.add_argument("skill", nargs="?")
    find.add_argument("--all", action="store_true", help="every installed skill of the current repository")
    find.add_argument("--since")
    find.add_argument("--agent", choices=("claude", "codex", "all"), default="all")
    find.add_argument("--limit", type=int, default=10)
    dig = sub.add_parser("digest", help="print a condensed transcript of one session")
    dig.add_argument("path", type=Path)
    dig.add_argument("--from", dest="start")
    dig.add_argument("--max-chars", type=int, default=60000)
    opts = parser.parse_args()
    try:
        if opts.command == "find":
            if opts.all == bool(opts.skill):
                raise LookbackError("find takes either a skill or --all")
            if opts.all:
                _print_all_skills(opts.since, opts.agent, opts.limit)
            else:
                _print_skill(opts.skill, opts.since, opts.agent, opts.limit)
        else:
            if not opts.path.is_file():
                raise LookbackError(f"no such session file: {opts.path}")
            start = _parse_time(opts.start) if opts.start else None
            if opts.start and start is None:
                raise LookbackError(f"--from is not an ISO 8601 time: {opts.start}")
            print(digest(opts.path, start, opts.max_chars))
    except LookbackError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
