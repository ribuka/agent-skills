#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# ///
"""Extract what the user wrote in past Claude Code / Codex sessions of a repository.

Commands (run in any worktree of the repository):

  scan [--since <ISO 8601 date or time>]
      Write the user's messages to files in a new directory under
      ~/.agents/ruminate/scans/, and delete the ones there that `done` has not
      finished for KEEP_DAYS.

      The range starts at --since, else where the last run ended, else
      FIRST_RUN_DAYS ago, and ends when the scan started. A date or a time
      without a zone is local time.

      Output (exit 0), one `key: value` line each:
        repo: <main checkout>
        memory: <Claude Code memory directory of the repository>[ (missing)]
        since: <ISO 8601 UTC>
        until: <ISO 8601 UTC>
        basis: last run | first run (<n> days) | --since
        sessions: <sessions with a message> (claude <n>, codex <n>)
        messages: <messages written> (<n> repeats merged)
        unreadable: <log files that could not be read>
        scan: <ID of this scan>
        file: <path>  (one line per file; none without messages)

  done <scan ID>
      Record the end of that scan as where the next run starts, and delete its
      files. Never moves the record back, and keeps it when the scan
      started later than the record (the messages between were not read).

      Output (exit 0): `mark: <ISO 8601 UTC>` or `mark: kept <ISO 8601 UTC> (<reason>)`.

A session belongs to the repository when its first working directory is inside
one of the repository's worktrees, or has a path component named like the main
checkout (worktrees that were deleted). A session whose log does not tell its
working directory is left out.

A message sent several times is written once, where it came first, with
`(x<times> in <n> sessions: <date of each session>)` behind it. The copy of a
message in a forked session is not a repeat.

Exit 1 with `error: ...` on stderr when the current directory is not in a git
repository, an argument or a setting is invalid, the record is unreadable, or a
file cannot be written or deleted. A log that cannot be read is only counted.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILES = ("config.conf", "config.local.conf")
CONFIG_KEYS = ("FIRST_RUN_DAYS", "MAX_MESSAGE_CHARS")
CLAUDE_ROOT = Path.home() / ".claude" / "projects"
CODEX_ROOTS = (Path.home() / ".codex" / "sessions", Path.home() / ".codex" / "archived_sessions")
STATE = Path.home() / ".agents" / "ruminate"
MARKS = STATE / "marks.json"
SCANS = STATE / "scans"  # one directory per scan, named by its ID; everything here is ruminate's own
SCAN_ID = re.compile(r"(\d{8}T\d{6}Z)-[a-z0-9_]+")
SCAN_FILE = "scan.json"
KEEP_DAYS = 7
FILE_CHARS = 20000
QUOTE_CHARS = 100
SCAN_WORKERS = 4

# Text that agents, hooks, and tools send in the user's place.
AUTOMATIC_PREFIXES = (
    "<command-name>", "<command-message>", "<local-command-", "<bash-", "<task-notification>",
    "<environment_context>", "<user_instructions>", "<INSTRUCTIONS>", "<skill>", "<turn_aborted>",
    "<image", "</image>", "<external_codex_", "# AGENTS.md instructions", "[Request interrupted by user",
    "[User did not answer this question", "Base directory for this skill:",
    "This session is being continued from a previous conversation",
    "You are working inside Orca", "──── From: ",
)
CLAUDE_AUTOMATIC_FLAGS = ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly")
ORCHESTRATION_NOTICE = re.compile(r"You have \d+ orchestration message")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.S)
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
CODEX_REQUEST = re.compile(r"^## My request(?: for Codex)?:[ \t]*$", re.M)
CODEX_ANNOTATIONS = re.compile(r"<response-annotations>\s*(\[.*?\])\s*</response-annotations>", re.S)


class RuminateError(Exception):
    """An argument, a setting, or the environment does not allow the command to run."""


@dataclass
class Repository:
    key: str
    main: Path
    worktrees: list[str]


@dataclass
class Message:
    time: datetime
    agent: str
    path: str
    text: str
    repeats: list[Message] = field(default_factory=list)


@dataclass
class Job:
    agent: str
    path: Path
    since: datetime
    until: datetime
    worktrees: list[str]
    name: str


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_time(text: str) -> datetime | None:
    """Return the time as UTC; one without a zone is local time."""
    try:
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def load_config(skill_dir: Path) -> dict[str, int]:
    """Return the settings from config.conf, then config.local.conf."""
    settings: dict[str, int] = {}
    for name in CONFIG_FILES:
        path = skill_dir / name
        if name != CONFIG_FILES[0] and not (path.exists() or path.is_symlink()):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise RuminateError(f"{path}: cannot read: {error}") from None
        seen: set[str] = set()
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = (part.strip() for part in line.partition("="))
            where = f"{path}: line {number}"
            if not sep:
                raise RuminateError(f"{where}: expected KEY=value")
            if key not in CONFIG_KEYS:
                raise RuminateError(f"{where}: unknown key: {key}")
            if key in seen:
                raise RuminateError(f"{where}: duplicate key: {key}")
            if not (value.isascii() and value.isdecimal() and int(value) >= 1):
                raise RuminateError(f"{where}: {key}={value} is not an integer >= 1")
            seen.add(key)
            settings[key] = int(value)
    missing = [key for key in CONFIG_KEYS if key not in settings]
    if missing:
        raise RuminateError(f"{skill_dir / CONFIG_FILES[0]}: missing keys: {', '.join(missing)}")
    return settings


def _git(cwd: Path, *args: str) -> str:
    git = shutil.which("git")
    if git is None:
        raise RuminateError("git not found")
    result = subprocess.run([git, "-C", str(cwd), *args], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", check=False)
    if result.returncode != 0:
        raise RuminateError(f"git {args[0]} failed in {cwd}: {' '.join(result.stderr.split())}")
    return result.stdout


def _parts(path: str) -> list[str]:
    """Split a path of any platform into components that compare without case."""
    return [part.casefold() for part in re.split(r"[\\/]+", path) if part]


def find_repository(cwd: Path) -> Repository:
    """Return the repository of cwd; all its worktrees give the same one."""
    common = Path(_git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
    listed = [line.removeprefix("worktree ") for line in _git(cwd, "worktree", "list", "--porcelain").splitlines()
              if line.startswith("worktree ")]
    main = common.parent if common.name == ".git" else Path(listed[0]).resolve()
    return Repository("/".join(_parts(str(common))), main, [str(main), *listed])


def belongs(cwd: str, worktrees: Iterable[str], name: str) -> bool:
    """Whether a session that started in cwd is one of the repository."""
    parts = _parts(cwd)
    return name.casefold() in parts or any(
        parts[:len(root)] == root for root in map(_parts, worktrees) if root)


def memory_dir(main: Path) -> Path:
    """Return where Claude Code keeps the memory of the repository."""
    return CLAUDE_ROOT / re.sub(r"[^A-Za-z0-9]", "-", str(main)) / "memory"


def _clean(text: object) -> str:
    """Return what the user wrote in the text, or an empty string when it is automatic."""
    if not isinstance(text, str):
        return ""
    text = REMINDER.sub("", text).strip()
    if text.startswith(("<command-name>", "<command-message>")):
        name, args = COMMAND_NAME.search(text), COMMAND_ARGS.search(text)
        if not args or not args[1].strip():
            return ""
        return f"{name[1].strip() if name else ''} {args[1].strip()}".strip()
    if text.startswith(AUTOMATIC_PREFIXES) or ORCHESTRATION_NOTICE.match(text):
        return ""
    return text


def _texts(content: object, kinds: tuple[str, ...]) -> str:
    """Join the user's own text in a message's content."""
    if isinstance(content, str):
        return _clean(content)
    cleaned = [_clean(item.get("text")) for item in content if isinstance(item, dict)
               and item.get("type") in kinds] if isinstance(content, list) else []
    return "\n".join(text for text in cleaned if text)


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " …"


def _claude_answers(result: dict) -> Iterator[str]:
    """Yield the answers the user typed instead of picking an option."""
    labels: dict[str, list[str]] = {}
    for question in result.get("questions") or []:
        if isinstance(question, dict):
            labels[str(question.get("question"))] = [
                str(option.get("label")) for option in question.get("options") or []
                if isinstance(option, dict) and option.get("label")]
    for question, answer in result["answers"].items():
        text = _clean(answer)
        # A picked option is recorded as its label, alone or before its description or the next one.
        picked = any(text == label or text.startswith((f"{label} — ", f"{label}, "))
                     for label in labels.get(question, ()))
        if text and not picked:
            yield f'(answer to "{_short(question, QUOTE_CHARS)}") {text}'


def claude_messages(record: dict) -> Iterator[str]:
    """Yield what the user wrote in one Claude Code record."""
    if (any(record.get(key) for key in CLAUDE_AUTOMATIC_FLAGS) or record.get("promptSource") == "system"
            or record.get("entrypoint") == "sdk-cli" or not _from_human(record)):
        return
    attachment = record.get("attachment")
    if record.get("type") == "attachment" and isinstance(attachment, dict):
        if (attachment.get("type") == "queued_command" and attachment.get("commandMode") == "prompt"
                and not attachment.get("isMeta") and _from_human(attachment)):
            yield _texts(attachment.get("prompt"), ("text",))
        return
    if record.get("type") != "user":
        return
    result = record.get("toolUseResult")
    if isinstance(result, dict) and isinstance(result.get("answers"), dict):
        yield from _claude_answers(result)
    message = record.get("message")
    yield _texts(message.get("content") if isinstance(message, dict) else None, ("text",))


def _from_human(record: dict) -> bool:
    origin = record.get("origin")
    return not isinstance(origin, dict) or origin.get("kind") in (None, "human")


def codex_messages(record: dict) -> Iterator[str]:
    """Yield what the user wrote in one Codex record."""
    payload = record.get("payload")
    if (record.get("type") != "response_item" or not isinstance(payload, dict)
            or payload.get("type") != "message" or payload.get("role") != "user"):
        return
    text = _texts(payload.get("content"), ("input_text", "text"))
    request = CODEX_REQUEST.search(text)
    if request is None:
        yield text
        return
    for block in CODEX_ANNOTATIONS.findall(text[:request.start()]):
        try:
            annotations = json.loads(block)
        except json.JSONDecodeError:
            yield block
            continue
        for item in annotations:
            if isinstance(item, dict) and str(item.get("annotation") or "").strip():
                yield f"> {_short(str(item.get('text')), QUOTE_CHARS)}\n{item['annotation']}"
    yield _clean(text[request.end():])


def _lines(path: Path) -> Iterator[bytes]:
    """Yield the lines of a session file, decompressed when it is a .zst file."""
    if path.suffix == ".zst":
        from compression import zstd  # Python 3.14+

        try:
            with zstd.open(path, "rb") as file:
                yield from file
        except (zstd.ZstdError, EOFError) as error:
            raise OSError(str(error)) from error
    else:
        with path.open("rb") as file:
            yield from file


def _load(line: bytes) -> dict:
    try:
        record = json.loads(line.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {}
    return record if isinstance(record, dict) else {}


def _human_session(meta: dict) -> bool:
    """Whether a person, not a script or another agent, runs the Codex session."""
    return meta.get("source") != "exec" and not isinstance(meta.get("source"), dict)


def read_session(job: Job) -> list[Message] | None:
    """Return the user's messages of one session file, or None when it cannot be read."""
    extract = claude_messages if job.agent == "claude" else codex_messages
    found: list[Message] = []
    cwd = ""
    try:
        # A compressed log can be older than its last record, so only plain ones are skipped.
        if job.path.suffix != ".zst" and job.path.stat().st_mtime < job.since.timestamp():
            return found
        for line in _lines(job.path):
            if cwd and b'"user"' not in line and b"queued_command" not in line:
                continue
            record = _load(line)
            if not cwd:
                if job.agent == "codex":
                    payload = record.get("payload")
                    if record.get("type") != "session_meta" or not isinstance(payload, dict):
                        continue
                    if not _human_session(payload):
                        return []
                    record = payload
                cwd = str(record.get("cwd") or "")
                if not cwd:
                    continue
                if not belongs(cwd, job.worktrees, job.name):
                    return []
            time = _parse_time(str(record.get("timestamp", "")))
            if time is None or not job.since <= time < job.until:
                continue
            found += [Message(time, job.agent, str(job.path), text) for text in extract(record) if text.strip()]
    except OSError:
        return None
    return found


def log_files() -> list[tuple[str, Path]]:
    """Return every session file of both agents, each session once."""
    files = [("claude", path) for path in CLAUDE_ROOT.glob("*/*.jsonl")]
    for root in CODEX_ROOTS:
        plain = set(root.glob("**/rollout-*.jsonl"))
        files += [("codex", path) for path in plain]
        files += [("codex", path) for path in root.glob("**/rollout-*.jsonl.zst") if path.with_suffix("") not in plain]
    return files


def collect(repository: Repository, since: datetime, until: datetime,
            workers: int) -> tuple[list[Message], int]:
    """Return the messages in time order, repeats kept in the first one, and the unreadable files.

    Files are read in up to `workers` processes (1: in this process).
    """
    jobs = [Job(agent, path, since, until, repository.worktrees, repository.main.name)
            for agent, path in log_files()]
    if workers == 1 or len(jobs) < 2:
        results = [read_session(job) for job in jobs]
    else:
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:
            results = list(pool.map(read_session, jobs, chunksize=16))
    ordered = sorted((message for result in results for message in result or []),
                     key=lambda message: (message.time, message.path))
    unique: dict[str, Message] = {}
    for message in ordered:
        first = unique.setdefault(" ".join(message.text.split()), message)
        if first is not message and message.time not in {known.time for known in (first, *first.repeats)}:
            first.repeats.append(message)
    return list(unique.values()), results.count(None)


def _repeated(message: Message) -> str:
    """Return the mark behind a message that was sent several times."""
    if not message.repeats:
        return ""
    dates: dict[str, str] = {}
    for item in (message, *message.repeats):
        dates.setdefault(item.path, _iso(item.time)[:10])
    sessions = f"{len(dates)} session{'s' if len(dates) > 1 else ''}"
    return f" (x{1 + len(message.repeats)} in {sessions}: {', '.join(dates.values())})"


def render(messages: list[Message], limit: int) -> list[str]:
    """Return the content of the files: messages by session, split at about FILE_CHARS."""
    sessions: dict[tuple[str, str], list[Message]] = {}
    for message in messages:
        sessions.setdefault((message.agent, message.path), []).append(message)
    files, current = [], ""
    for (agent, path), items in sessions.items():
        heading = f"## {agent} {path}\n"
        pending = heading
        for message in items:
            text = message.text.strip()
            text = text if len(text) <= limit else text[:limit] + " …"
            entry = f"[{_iso(message.time)}] {text}{_repeated(message)}\n"
            if current and len(current) + len(pending) + len(entry) > FILE_CHARS:
                files.append(current)
                current, pending = "", heading
            current += pending + entry
            pending = ""
        current += "\n"
    return [*files, current] if current.strip() else files


def read_marks(path: Path) -> dict[str, str]:
    """Return {repository key: end of its last run}."""
    try:
        marks = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise RuminateError(f"{path}: cannot read: {error}") from None
    if not isinstance(marks, dict) or not all(
            isinstance(value, str) and _parse_time(value) for value in marks.values()):
        raise RuminateError(f"{path}: not a record of ruminate runs; fix or remove it")
    return marks


@contextmanager
def _locked_marks() -> Iterator[None]:
    """Hold an exclusive lock between processes on the record of runs.

    On Windows the lock is retried for about 10 seconds and then raises OSError.
    """
    MARKS.parent.mkdir(parents=True, exist_ok=True)
    with MARKS.with_name(f"{MARKS.name}.lock").open("a+b") as stream:
        if sys.platform == "win32":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _delete_unfinished(now: datetime) -> None:
    """Delete the scans that `done` has not finished for KEEP_DAYS."""
    for directory in SCANS.iterdir() if SCANS.is_dir() else ():
        scan_id = SCAN_ID.fullmatch(directory.name)
        started = _parse_time(scan_id[1]) if scan_id else None
        if started and now - started > timedelta(days=KEEP_DAYS):
            try:
                shutil.rmtree(directory)
            except FileNotFoundError:  # another run deleted it first
                pass


def _write_scan(directory: Path, contents: list[str], record: dict[str, str]) -> list[Path]:
    """Write the files of a scan and return the message files; on failure, delete the directory."""
    try:
        (directory / SCAN_FILE).write_text(json.dumps(record), encoding="utf-8")
        files = [directory / f"messages-{number:03d}.md" for number in range(1, len(contents) + 1)]
        for file, content in zip(files, contents):
            file.write_text(content, encoding="utf-8")
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return files


def scan(cwd: Path, since_text: str | None) -> list[str]:
    """Write the user's messages to the files of a new scan and return the output lines."""
    until = datetime.now(timezone.utc)
    settings = load_config(SKILL_DIR)
    repository = find_repository(cwd)
    mark = read_marks(MARKS).get(repository.key)
    if since_text is not None:
        since, basis = _parse_time(since_text), "--since"
        if since is None:
            raise RuminateError(f"--since is not an ISO 8601 date or time: {since_text}")
    elif mark:
        since, basis = _parse_time(mark), "last run"
    else:
        days = settings["FIRST_RUN_DAYS"]
        try:
            since, basis = until - timedelta(days=days), f"first run ({days} days)"
        except OverflowError:
            raise RuminateError(f"FIRST_RUN_DAYS={days} is too large") from None
    messages, unreadable = collect(repository, since, until, SCAN_WORKERS)
    contents = render(messages, settings["MAX_MESSAGE_CHARS"])
    _delete_unfinished(until)
    SCANS.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"{until:%Y%m%dT%H%M%SZ}-", dir=SCANS))
    files = _write_scan(directory, contents, {
        "repository": repository.key, "since": _iso(since), "until": _iso(until)})
    repeats = sum(len(message.repeats) for message in messages)
    sessions = {(item.agent, item.path) for message in messages for item in (message, *message.repeats)}
    claude = sum(agent == "claude" for agent, _ in sessions)
    memory = memory_dir(repository.main)
    return [
        f"repo: {repository.main}",
        f"memory: {memory}{'' if memory.is_dir() else ' (missing)'}",
        f"since: {_iso(since)}",
        f"until: {_iso(until)}",
        f"basis: {basis}",
        f"sessions: {len(sessions)} (claude {claude}, codex {len(sessions) - claude})",
        f"messages: {len(messages)} ({repeats} repeats merged)",
        f"unreadable: {unreadable}",
        f"scan: {directory.name}",
        *(f"file: {file}" for file in files),
    ]


def _advance(key: str, since: datetime, until: datetime) -> str:
    """Record until as the end of the repository's last run unless that loses messages."""
    marks = read_marks(MARKS)
    current = _parse_time(marks[key]) if key in marks else None
    if current and until <= current:
        return f"mark: kept {_iso(current)} (a later run is already recorded)"
    if current and since > current:
        return f"mark: kept {_iso(current)} (messages before {_iso(since)} were not read)"
    temporary = MARKS.with_name(f"{MARKS.name}.tmp")
    temporary.write_text(json.dumps({**marks, key: _iso(until)}, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, MARKS)
    return f"mark: {_iso(until)}"


def done(scan_id: str) -> str:
    """Record the end of the scan, delete its files, and return the output line."""
    if not SCAN_ID.fullmatch(scan_id):
        raise RuminateError(f"not a scan ID: {scan_id}")
    directory = SCANS / scan_id
    try:
        record = json.loads((directory / SCAN_FILE).read_text(encoding="utf-8"))
        key, since, until = record["repository"], _parse_time(record["since"]), _parse_time(record["until"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RuminateError(f"no such scan: {scan_id} ({error})") from None
    if since is None or until is None:
        raise RuminateError(f"the record of the scan is broken: {directory / SCAN_FILE}")
    with _locked_marks():
        line = _advance(key, since, until)
    shutil.rmtree(directory)
    return line


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    scan_parser = sub.add_parser("scan", help="write the user's messages to files")
    scan_parser.add_argument("--since")
    done_parser = sub.add_parser("done", help="record the scan as read and delete its files")
    done_parser.add_argument("scan_id")
    opts = parser.parse_args()
    try:
        if opts.command == "scan":
            print("\n".join(scan(Path.cwd(), opts.since)))
        else:
            print(done(opts.scan_id))
    except (RuminateError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
