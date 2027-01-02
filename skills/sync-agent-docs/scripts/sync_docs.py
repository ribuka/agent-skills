"""Compare and update the copies of agent-docs/ that other repositories hold.

Commands:
  check                       list which repositories hold outdated copies; change no file
  sync --repo <path> [--overwrite <file>]... [--add <file>]...
                              update the copies in one working tree

The latest originals are agent-docs/*.md on origin/main of agent-skills, fetched
first. SKILL.md documents the states, the output, and the exit codes.

Run with: uv run --no-project <skill-dir>/scripts/sync_docs.py <command>
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SOURCE_REPO = SKILL_DIR.parents[1]
SOURCE_NAME = "ribuka/agent-skills"
ORIGINALS = "agent-docs"
COPIES = ".agents/docs/common"
CONFIG_FILES = ("config.conf", "config.local.conf")
CONFIG_KEYS = ("REPOS_DIR",)
GIT_TIMEOUT_SECONDS = 60
CHECK_WORKERS = 8

SOURCE_PREFIX = b"<!-- source:"
SOURCE_LINE = re.compile(rb"<!-- source: \S.*/agent-docs/([^/]+) @ ([0-9a-fA-F]{7,40}) -->")
# Nothing that an operating system could read as more than a file name (`C:x.md`, `a\x.md`).
ORIGINAL_NAME = re.compile(r"[A-Za-z0-9._-]+\.md")
# An ssh option that allows questions, as in `-o BatchMode=no` or `-o "BatchMode no"`.
SSH_ASKS = re.compile(r"""(-o\s*["']?batchmode\s*=?\s*["']?)(?:no|false)\b""", re.I)
BLOCKED = ("no-source", "unknown", "modified")
OUTDATED = ("behind", "source-outdated")


class SyncError(Exception):
    """The command cannot go on; the message is the reason to report."""


@dataclass
class Copy:
    """A copy split into its source line and the body that is compared."""

    body: bytes
    has_source: bool
    commit: str | None  # None when the source line does not have the expected form
    blank: bool
    crlf: bool


@dataclass
class Originals:
    """The latest originals, and how to read an older one."""

    commit: str
    bodies: dict[str, bytes]
    recorded: Callable[[str, str], bytes | None]


@dataclass
class Status:
    state: str
    copy: Copy | None = None
    recorded: bytes | None = None


def run_git(repo: Path, *args: str, variables: dict[str, str] | None = None) -> tuple[int, bytes, str]:
    """Run git in the repository and return its exit code, stdout, and stderr."""
    git = shutil.which("git")
    if git is None:
        raise SyncError("git not found")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", **(variables or {})}
    # Files instead of pipes: after a timeout, a child of git that is still
    # running would keep a pipe open and block the read.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run([git, "-C", str(repo), *args], stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=err, env=env, timeout=GIT_TIMEOUT_SECONDS, check=False).returncode
        except subprocess.TimeoutExpired:
            raise SyncError(f"git {args[0]} timed out after {GIT_TIMEOUT_SECONDS}s in {repo}") from None
        out.seek(0)
        err.seek(0)
        return code, out.read(), " ".join(err.read().decode("utf-8", "replace").split())


def git(repo: Path, *args: str, variables: dict[str, str] | None = None) -> bytes:
    """Run git and return its stdout; raise SyncError when it fails."""
    code, out, err = run_git(repo, *args, variables=variables)
    if code != 0:
        raise SyncError(f"git {args[0]} failed in {repo} (exit {code}): {err}")
    return out


def git_line(repo: Path, *args: str) -> str:
    """Run git and return its stdout as one line of text."""
    return git(repo, *args).decode("utf-8", "surrogateescape").rstrip("\r\n")


def fetch(repo: Path, refspec: str) -> None:
    """Fetch from origin; ssh fails instead of asking for a passphrase or a host key."""
    command = os.environ.get("GIT_SSH_COMMAND")
    if not command:
        command = run_git(repo, "config", "--get", "core.sshCommand")[1].decode("utf-8", "surrogateescape").strip()
    if not command:
        command = shlex.quote(os.environ.get("GIT_SSH") or "ssh")
    command = SSH_ASKS.sub(r"\1yes", command)  # ssh uses the first value, so appending is not enough.
    command += " -batch" if "plink" in command.lower() else " -o BatchMode=yes"
    git(repo, "fetch", "--quiet", "--no-tags", "origin", refspec, variables={"GIT_SSH_COMMAND": command})


def read_folder(repo: Path, commit: str, folder: str) -> dict[str, bytes]:
    """Return the .md files directly in a folder of a commit, by name."""
    files: dict[str, bytes] = {}
    for entry in git(repo, "ls-tree", "-z", commit, f"{folder}/").split(b"\0"):
        if not entry:
            continue
        meta, _, path = entry.partition(b"\t")
        mode, kind, blob = meta.decode().split()
        name = path.decode("utf-8", "surrogateescape").rpartition("/")[2]
        if kind == "blob" and mode != "120000" and name.endswith(".md"):
            files[name] = git(repo, "cat-file", "blob", blob)
    return files


def to_lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def parse_copy(name: str, raw: bytes) -> Copy:
    """Split a copy into its source line, the blank line after it, and the body."""
    crlf = b"\r\n" in raw
    body = to_lf(raw)
    if not body.startswith(SOURCE_PREFIX):
        return Copy(body, False, None, False, crlf)
    line, _, body = body.partition(b"\n")
    blank = body.startswith(b"\n")
    match = SOURCE_LINE.fullmatch(line)
    named = match is not None and match[1].decode("utf-8", "surrogateescape") == name
    return Copy(body[1:] if blank else body, True, match[2].decode() if named else None, blank, crlf)


def check_original_names(names: list[str]) -> None:
    """Raise SyncError when two names could lead to one file, or one leads out of its folder."""
    for name in names:
        if not ORIGINAL_NAME.fullmatch(name):
            raise SyncError(f"{ORIGINALS}/{name}: the name may only have A-Z, a-z, 0-9, '.', '_', and '-'")
    if len({name.lower() for name in names}) < len(names):
        raise SyncError(f"{ORIGINALS}/: two names differ only in case: {', '.join(names)}")


def load_originals() -> Originals:
    """Fetch agent-skills and return the originals on origin/main."""
    fetch(SOURCE_REPO, "+refs/heads/main:refs/remotes/origin/main")
    commit = git_line(SOURCE_REPO, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    bodies = {name: to_lf(raw) for name, raw in read_folder(SOURCE_REPO, commit, ORIGINALS).items()}
    if not bodies:
        raise SyncError(f"no {ORIGINALS}/*.md on origin/main of {SOURCE_REPO}")
    check_original_names(list(bodies))

    def recorded(old: str, name: str) -> bytes | None:
        """Return the original at a recorded commit, or None when it cannot be read."""
        code, out, _ = run_git(SOURCE_REPO, "cat-file", "blob", f"{old}:{ORIGINALS}/{name}")
        return to_lf(out) if code == 0 else None

    return Originals(commit, bodies, recorded)


def judge(name: str, raw: bytes | None, originals: Originals) -> Status:
    """Return the state of one file; raw is None when there is no copy."""
    if raw is None:
        return Status("not-copied")
    copy = parse_copy(name, raw)
    latest = originals.bodies.get(name)
    if latest is None:
        return Status("not-in-original", copy)
    if not copy.has_source:
        return Status("no-source", copy)
    recorded = originals.recorded(copy.commit, name) if copy.commit else None
    if copy.body == latest:
        state = "up-to-date" if recorded == latest else "source-outdated"
    elif recorded is None:
        state = "unknown"
    else:
        state = "behind" if copy.body == recorded else "modified"
    return Status(state, copy, recorded)


def judge_all(copies: dict[str, bytes], originals: Originals) -> dict[str, Status]:
    """Return the state of every original and every copy, ordered by file name."""
    return {name: judge(name, copies.get(name), originals) for name in sorted({*originals.bodies, *copies})}


# check


def load_config() -> dict[str, str]:
    """Return the settings from config.conf, then config.local.conf."""
    settings: dict[str, str] = {}
    for file_name in CONFIG_FILES:
        path = SKILL_DIR / file_name
        if file_name != CONFIG_FILES[0] and not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise SyncError(f"{path}: cannot read: {error}") from None
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = (part.strip() for part in line.partition("="))
            if not sep or key not in CONFIG_KEYS:
                raise SyncError(f"{path}: line {number}: expected KEY=value with a known key: {line}")
            settings[key] = value
    missing = [key for key in CONFIG_KEYS if key not in settings]
    if missing:
        raise SyncError(f"{SKILL_DIR / CONFIG_FILES[0]}: missing keys: {', '.join(missing)}")
    return settings


def repos_dir() -> Path:
    """Return the folder whose direct subfolders `check` looks at."""
    value = load_config()["REPOS_DIR"]
    if not value:
        common = git_line(SOURCE_REPO, "rev-parse", "--path-format=absolute", "--git-common-dir")
        return Path(common).parent.parent
    try:
        path = Path(value).expanduser()
    except RuntimeError as error:
        raise SyncError(f"REPOS_DIR={value}: {error}") from None
    if not path.is_absolute():
        raise SyncError(f"REPOS_DIR={value} is not an absolute path")
    if not path.is_dir():
        raise SyncError(f"REPOS_DIR={value} is not an existing folder")
    return path


def published_copies(repo: Path) -> dict[str, bytes]:
    """Return the copies on origin's default branch, or at HEAD without an origin."""
    code, _, err = run_git(repo, "config", "--get", "remote.origin.url")
    if code == 0:
        # HEAD on the remote is its default branch; refs/remotes/origin/HEAD may be missing.
        fetch(repo, "HEAD")
        commit = git_line(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    elif code == 1:
        code, out, err = run_git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        if code == 1:  # no commit yet
            return {}
        if code != 0:
            raise SyncError(f"git rev-parse failed in {repo} (exit {code}): {err}")
        commit = out.decode().strip()
    else:
        raise SyncError(f"git config failed in {repo} (exit {code}): {err}")
    return read_folder(repo, commit, COPIES)


def check_repo(repo: Path, originals: Originals) -> tuple[list[str], bool]:
    """Return the output lines of one repository and whether it could be read."""
    try:
        copies = published_copies(repo)
        if not any(raw.startswith(SOURCE_PREFIX) for raw in copies.values()):
            return [], True
        statuses = judge_all(copies, originals)
    except (SyncError, OSError) as error:
        return [f"error: {repo.name}: {error}"], False
    states = {status.state for status in statuses.values()}
    if states.intersection(BLOCKED):
        summary = "blocked"
    else:
        summary = "behind" if states.intersection(OUTDATED) else "up-to-date"
    files = [f"  {name}: {status.state}" for name, status in statuses.items() if status.state != "up-to-date"]
    return [f"repo: {repo.name}: {summary}", *files], True


def check() -> int:
    """List the repositories that hold copies, with the state of each."""
    root = repos_dir()
    repos = sorted((path for path in root.iterdir() if (path / ".git").is_dir()), key=lambda path: path.name)
    originals = load_originals()
    print(f"latest: {originals.commit}")
    print(f"scanned: {len(repos)} repositories in {root}")
    succeeded = True
    with ThreadPoolExecutor(CHECK_WORKERS) as pool:
        for lines, read in pool.map(lambda repo: check_repo(repo, originals), repos):
            succeeded = succeeded and read
            for line in lines:
                print(line)
    return 0 if succeeded else 1


# sync


def copies_folder(top: Path, originals: Originals) -> Path:
    """Return the real folder of the copies; raise SyncError when a copy leads elsewhere.

    Checked before any copy is read: a link could show a file from outside the
    repository, or have one copy's update replace another file.
    """
    folder = (top / COPIES).resolve()
    if not folder.is_relative_to(top):
        raise SyncError(f"{COPIES}: {folder} is outside {top}")
    for name in originals.bodies:
        target = (folder / name).resolve()
        if target != folder / name:
            place = "another file" if target.is_relative_to(top) else f"outside {top}"
            raise SyncError(f"{name}: is a link to {target}, {place}")
    return folder


def working_copies(folder: Path, originals: Originals) -> dict[str, bytes]:
    """Return the copies in the working tree, by name; files without an original are not read."""
    if not folder.exists():
        return {}
    return {path.name: path.read_bytes() if path.name in originals.bodies else b"" for path in folder.iterdir()
            if path.name.endswith(".md") and path.is_file()}


def check_names(overwrite: list[str], add: list[str], folder: Path, copies: dict[str, bytes],
                originals: Originals) -> None:
    """Raise SyncError when an option names a file it cannot apply to."""
    if not copies and not add:
        raise SyncError(f"no copies in {COPIES}/; name the files to copy with --add")
    for option, names in (("--overwrite", overwrite), ("--add", add)):
        for name in names:
            if name not in originals.bodies:
                raise SyncError(f"{option} {name}: not in the latest originals")
            if option == "--overwrite" and name not in copies:
                raise SyncError(f"{option} {name}: there is no copy; use --add")
            # The path, not only the name: on Windows, `Docs.md` is also there when `docs.md` is.
            if option == "--add" and os.path.lexists(folder / name):
                raise SyncError(f"{option} {name}: there is already something at {folder / name}")


def render(name: str, copy: Copy | None, originals: Originals) -> bytes:
    """Return the new content of a copy, keeping the old one's blank line and newlines."""
    source = f"<!-- source: {SOURCE_NAME}/{ORIGINALS}/{name} @ {originals.commit} -->\n".encode()
    blank = b"\n" if copy and copy.blank else b""
    content = source + blank + originals.bodies[name]
    return content.replace(b"\n", b"\r\n") if copy and copy.crlf else content


def write(path: Path, content: bytes) -> None:
    """Replace the file in one step, so that it is never left half-written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    file = temporary.open("xb")  # Outside the try: a file that was already there is not ours to delete.
    try:
        with file:
            file.write(content)
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def diff_lines(body: bytes) -> list[str]:
    """Split a body into the lines of a diff, marking a missing newline at the end."""
    *lines, last = body.decode("utf-8", "backslashreplace").split("\n")
    return [f"{line}\n" for line in lines] + ([f"{last}\n\\ No newline at end of file\n"] if last else [])


def show_diff(name: str, status: Status, originals: Originals) -> None:
    """Print the repository's own change, or what overwriting would change."""
    copy = (status.copy.body, f"{name} (copy)")
    if status.state == "modified":
        old, new = (status.recorded, f"{name} (recorded original)"), copy
    else:
        old, new = copy, (originals.bodies[name], f"{name} (latest original)")
    print(f"diff: {name}")
    print("".join(difflib.unified_diff(diff_lines(old[0]), diff_lines(new[0]), old[1], new[1])), end="")


def sync(repo: Path, overwrite: list[str], add: list[str]) -> int:
    """Update the copies in one working tree, or write nothing when one must be kept."""
    start = repo.parent if repo.is_file() else repo
    top = Path(git_line(start, "rev-parse", "--show-toplevel")).resolve()
    originals = load_originals()
    folder = copies_folder(top, originals)
    copies = working_copies(folder, originals)
    check_names(overwrite, add, folder, copies, originals)
    statuses = judge_all(copies, originals)

    results: dict[str, str] = {}
    for name, status in statuses.items():
        if status.state in OUTDATED:
            results[name] = "updated"
        elif status.state in BLOCKED and name in overwrite:
            results[name] = "overwritten"
        elif name in add:
            results[name] = "added"

    print(f"latest: {originals.commit}")
    stopped = [name for name, status in statuses.items() if status.state in BLOCKED and name not in overwrite]
    if stopped:
        for name, status in statuses.items():
            print(f"{name}: {status.state}")
        for name in stopped:
            show_diff(name, statuses[name], originals)
        print("stopped: nothing was written")
        return 3
    for name, status in statuses.items():
        if name in results:
            write(folder / name, render(name, status.copy, originals))
        print(f"{name}: {results.get(name, status.state)}")
    return 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare and update the copies of agent-docs/.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="list which repositories hold outdated copies")
    sync_parser = commands.add_parser("sync", help="update the copies in one repository")
    sync_parser.add_argument("--repo", type=Path, required=True, help="a path in the repository to update")
    sync_parser.add_argument("--overwrite", action="append", default=[], metavar="FILE",
                             help="replace this copy although its own changes get lost")
    sync_parser.add_argument("--add", action="append", default=[], metavar="FILE",
                             help="copy this file, which the repository does not hold yet")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parse_args(argv)
    try:
        return check() if args.command == "check" else sync(args.repo, args.overwrite, args.add)
    except (SyncError, OSError) as error:
        print(f"error: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
