"""PreToolUse hook for shell commands: block commands that destroy work another task may need.

Agents have deleted other tasks' files with `rm -rf tmp`. This hook denies:

- `rm -r` (and `-rf`, `-R`, `--recursive`) whose target is a non-empty directory,
  or whose target cannot be checked (command substitution, unset variable).
- Deletes whose targets cannot be checked at all: `find -delete` (unless `-empty`),
  `find -exec rm -r`, `xargs rm -r`, `git clean`, `shutil.rmtree`,
  `Remove-Item -Recurse`, `rd /s`, `rimraf`, `fs.rm(..., {recursive: true})`.
- git commands that discard uncommitted changes: `git reset --hard`,
  `git checkout` with paths (`-- <path>`, `.`) or `-f`, `git switch
  --discard-changes`/`-f`, and `git restore` unless it only unstages
  (`--staged` without `--worktree`).
- git commands that hit stash entries other worktrees share: `git stash clear`,
  and `git stash drop`/`pop` without `stash@{n}`.

Files and empty directories can still be deleted with `rm` and `rmdir`.

`rm -r` of a non-empty directory is allowed only for a folder below `tmp/` of a
linked git worktree that git ignores, when the folder and everything in it were
created after the session started (see `SessionFolders`). When any of this cannot
be determined, the command is denied. Limits of this exception:

- It knows only that a folder was created after the session started, not that this
  session created it. Files of another session running in the same worktree, or
  files another task created before an old session was resumed, can be deleted too.
- It does not protect the only copy of a credential that was created in `tmp/`
  during the session, or moved there from another drive.

Reads the hook input (JSON) from stdin and prints a deny decision, or nothing.
Input whose `tool_name` is present and is not `Bash` is not checked.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from itertools import islice
from pathlib import Path

# resolve() follows the junction the hook is installed through.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "_shared"))

import shell_commands  # noqa: E402
from shell_commands import (  # noqa: E402
    Checks,
    DeniedError,
    deny,
    print_denial,
    split_git,
    to_native,
)

ASK_USER = " If it is really needed, ask the user to run it."
RAW_PATTERNS = [
    (r"\brmtree\b", "shutil.rmtree"),
    (r"\bremove-item\b[^\n;|]*\s-r(ecurse)?\b", "Remove-Item -Recurse"),
    (r"\b(rd|rmdir)\s+(/{1,2}q\s+)?/{1,2}s\b", "rd /s"),
    (r"\brimraf\b", "rimraf"),
    (r"\bdeltree\b", "deltree"),
    (
        r"\b(rm|rmSync|rmdir|rmdirSync)\s*\([^)]*recursive\s*:\s*true",
        "fs.rm(recursive)",
    ),
]
STRING_LITERAL = re.compile(
    r'""".*?"""' r"|'''.*?'''" r'|"(\\.|[^"\\\n])*"' r"|'(\\.|[^'\\\n])*'", re.DOTALL
)
# Claude Code asks a person before an rm whose target is a glob after cd, a variable,
# or the working directory, so the rewrite the agent is told to make must avoid them.
DELETE_RULES = (
    "Do not use wildcards such as `*` or variables in rm and rmdir targets,"
    " and do not cd in the same command."
    " If the shell's current directory is inside the directory to delete,"
    " first run cd alone to move out of it."
)
HOW_TO = (
    "List its contents with `find <directory>`,"
    " pass the listed file paths to rm exactly as shown,"
    " then remove the emptied directories deepest first with rmdir. " + DELETE_RULES
)

# Seconds to decide on the exception in one hook run; the registered hook times out at 10.
EXCEPTION_TIMEOUT = 5
TRANSCRIPT_LINES = 100


def session_start(transcript_path: str) -> float | None:
    """Read when the session started from its conversation log.

    Parameters
    ----------
    transcript_path : str
        Conversation log (JSONL) of Claude Code or Codex.

    Returns
    -------
    float or None
        POSIX time of the first line with a top-level `timestamp` string, or
        None when there is none or it has no time zone.
    """
    with open(transcript_path, "rb") as lines:
        for line in islice(lines, TRANSCRIPT_LINES):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            timestamp = entry.get("timestamp") if isinstance(entry, dict) else None
            if isinstance(timestamp, str):
                start = datetime.fromisoformat(timestamp)
                return None if start.tzinfo is None else start.timestamp()
    return None


def created_at(path: str) -> float:
    """Return when a file, folder, or link itself was created.

    Parameters
    ----------
    path : str
        Path, whose last link is not followed.

    Returns
    -------
    float
        POSIX time. Raises AttributeError where the platform does not report it.
    """
    return os.lstat(path).st_birthtime


def find_git() -> str | None:
    """Find git on `PATH`, leaving out the current directory.

    `shutil.which("git")` looks in the current directory first on Windows, so it
    could run an executable that a repository carries.

    Returns
    -------
    str or None
        Absolute path of git, or None when it is not found.
    """
    for directory in os.get_exec_path():
        # Before Python 3.13, isabs accepts `\bin`, which depends on the current drive.
        if not os.path.isabs(directory) or (
            os.name == "nt" and not os.path.splitdrive(directory)[0]
        ):
            continue
        try:
            if os.path.samefile(directory, os.getcwd()):
                continue
        except OSError:
            continue
        git = shutil.which(os.path.join(directory, "git"))
        if git is not None:
            return git
    return None


class SessionFolders:
    """Tell which non-empty folders `rm -r` may delete.

    Parameters
    ----------
    transcript_path : object
        `transcript_path` of the hook input, or None when it is absent.
    """

    def __init__(self, transcript_path: object = None) -> None:
        self.transcript_path = transcript_path
        self.deadline: float | None = None

    def allows(self, path: str) -> bool:
        """Tell whether a folder meets every condition of the exception.

        Parameters
        ----------
        path : str
            Absolute path of a non-empty folder.

        Returns
        -------
        bool
            False also when a condition cannot be determined.
        """
        if self.deadline is None:
            self.deadline = time.monotonic() + EXCEPTION_TIMEOUT
        try:
            allowed = self._check(path)
            self._remaining()
            return allowed
        except Exception:  # noqa: BLE001 - whatever cannot be determined stays denied
            return False

    def _check(self, path: str) -> bool:
        if not isinstance(self.transcript_path, str):
            return False
        start = session_start(self.transcript_path)
        if start is None:
            return False
        folder = Path(os.path.realpath(path, strict=True))
        root = self._linked_worktree(folder)
        return (
            root is not None
            and self._is_untracked(root, folder)
            and self._is_created_since(start, folder)
        )

    def _remaining(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("checking the folder took too long")
        return remaining

    def _git(self, root: Path, *args: str) -> tuple[int, str]:
        """Run git in a folder and return its exit code and output."""
        git = find_git()
        if git is None:
            raise FileNotFoundError("git not found")
        # GIT_DIR and the like would make git answer for another repository.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        process = subprocess.Popen(
            [git, "-C", str(root), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        try:
            output, _ = process.communicate(timeout=self._remaining())
        except BaseException:
            # Unlike subprocess.run, do not wait for the output again: a child
            # of git that survives the kill could hold it open past the deadline.
            process.kill()
            raise
        return process.returncode, os.fsdecode(output)

    def _linked_worktree(self, folder: Path) -> Path | None:
        """Return the linked worktree whose `tmp/` contains the folder, if any."""
        for tmp in reversed(folder.parents):
            if tmp.name != "tmp":
                continue
            root = tmp.parent
            # Run in the root: below tmp/, git would answer for a clone there.
            code, output = self._git(
                root, "rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir"
            )
            if code == 128:
                # Not a working tree, such as `/` for `/tmp`. With a .git here, git
                # failed for another reason, such as the owner of the repository.
                try:
                    os.lstat(root / ".git")
                except FileNotFoundError:
                    continue
            if code != 0:
                return None
            toplevel, git_dir, common_dir = output.splitlines()
            if not os.path.samefile(toplevel, root):
                continue
            # They are the same folder in the main checkout.
            if os.path.samefile(root / git_dir, root / common_dir):
                return None
            return root
        return None

    def _is_untracked(self, root: Path, folder: Path) -> bool:
        """Tell whether git ignores the folder and tracks nothing in it."""
        name = folder.relative_to(root).as_posix()
        # Without --no-index, check-ignore matches `*` in the name against tracked
        # files.
        code, _ = self._git(root, "check-ignore", "-q", "--no-index", "--", name)
        if code != 0:
            return False
        # The index may spell a name in another case than a case-insensitive disk.
        code, output = self._git(root, "ls-files", "-z", "--", ":(icase)tmp")
        if code != 0:
            return False
        name = name.casefold() + "/"
        tracked = [f"{t.casefold()}/" for t in output.split("\0") if t]
        # A tracked path above the folder is a submodule that contains it.
        return not any(t.startswith(name) or name.startswith(t) for t in tracked)

    def _is_created_since(self, start: float, folder: Path) -> bool:
        """Tell whether the folder and everything in it were created since a time."""
        projects = os.path.realpath(os.path.expanduser("~/.claude/projects"))
        log = Path(os.path.realpath(self.transcript_path, strict=True))
        # Git Bash's rm, which Claude Code uses, deletes a link and keeps its target.
        links_allowed = log.is_relative_to(projects)
        if created_at(str(folder)) < start:
            return False
        pending = [str(folder)]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    self._remaining()
                    if created_at(entry.path) < start:
                        return False
                    if entry.is_symlink() or entry.is_junction():
                        if not links_allowed:
                            return False
                    elif entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
        return True


def scan_raw(text: str) -> None:
    """Deny code that deletes a directory tree with a library call.

    Parameters
    ----------
    text : str
        Code passed to an interpreter (an argument or a heredoc body).
    """
    # Text inside string literals is data (e.g. a script that edits code calling rmtree), not a call.
    code = STRING_LITERAL.sub('""', text)
    for pattern, label in RAW_PATTERNS:
        if re.search(pattern, code, re.IGNORECASE):
            deny(f"Deleting a directory tree ({label}) is not allowed. {HOW_TO}")


def expand_braces(word: str) -> list[str]:
    """Expand `{a,b}` like the shell does.

    Parameters
    ----------
    word : str
        Word that may contain brace lists.

    Returns
    -------
    list[str]
        Expanded words.
    """
    match = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not match:
        return [word]
    head, tail = word[: match.start()], word[match.end() :]
    return [
        w
        for part in match.group(1).split(",")
        for w in expand_braces(head + part + tail)
    ]


def check_target(target: str, cwd: str | None, folders: SessionFolders) -> None:
    """Deny when a recursive delete target is, or may be, a non-empty directory.

    Parameters
    ----------
    target : str
        Operand of `rm -r`, with quotes removed.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    """
    if "$(" not in target:
        target = os.path.expandvars(target)
    if "$" in target or "`" in target:
        deny(
            f"Cannot check the delete target ({target}). Write the target literally."
        )
    for word in expand_braces(target):
        path = to_native(word)
        if not os.path.isabs(path):
            if cwd is None:
                deny(
                    f"The working directory is unknown ({target}). Use an absolute path."
                )
            path = os.path.join(cwd, path)
        # Quotes are already removed, so also check the literal path (`rm -rf 'a[1]'`).
        for match in [path, *(glob.glob(path) if glob.has_magic(path) else [])]:
            if os.path.islink(match) or not os.path.isdir(match):
                continue
            with os.scandir(match) as entries:
                if next(entries, None) is None:
                    continue
            if not folders.allows(match):
                deny(
                    f"Cannot delete a non-empty directory ({word})."
                    " rm -r is allowed only for a folder below tmp/ of a linked git"
                    " worktree that git ignores, when the folder and everything in it"
                    " were created after this session started (outside Claude Code,"
                    f" also only when it contains no links). Otherwise: {HOW_TO}"
                )


def is_recursive_rm(args: list[str]) -> bool:
    """Tell whether `rm` arguments include a recursive option.

    Parameters
    ----------
    args : list[str]
        Arguments after `rm`.

    Returns
    -------
    bool
        True for `-r`, `-R`, `-rf`, `--recursive` and the like.
    """
    for arg in args:
        if arg == "--":
            break
        if arg == "--recursive" or (
            arg.startswith("-") and not arg.startswith("--") and "r" in arg[1:].lower()
        ):
            return True
    return False


def check_rm(args: list[str], cwd: str | None, folders: SessionFolders) -> None:
    """Check every operand of a recursive `rm`.

    Parameters
    ----------
    args : list[str]
        Arguments after `rm`.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    """
    if not is_recursive_rm(args):
        return
    options_done = False
    for arg in args:
        if not options_done and arg == "--":
            options_done = True
        elif options_done or not arg.startswith("-") or arg == "-":
            check_target(arg, cwd, folders)


def check_find(args: list[str]) -> None:
    """Deny `find` that deletes non-empty entries.

    Parameters
    ----------
    args : list[str]
        Arguments after `find`.
    """
    # find evaluates left to right, so -delete is safe only after -empty has
    # matched, with no negation or alternative that could skip -empty.
    if "-delete" in args and (
        "-empty" not in args
        or args.index("-empty") > args.index("-delete")
        or any(a in ("!", "-not", "-o", "-or", ",") for a in args)
    ):
        deny(
            f"find -delete can delete a directory tree, so it is not allowed. {HOW_TO}"
        )
    for i, arg in enumerate(args[:-1]):
        if (
            arg in ("-exec", "-execdir", "-ok", "-okdir")
            and os.path.basename(args[i + 1]) == "rm"
            and is_recursive_rm(args[i + 2 :])
        ):
            deny(
                "find -exec rm -r can delete a directory tree, so it is not allowed. "
                + HOW_TO
            )


def has_option(
    args: list[str], longs: set[str], shorts: str = "", value_shorts: str = ""
) -> bool:
    """Tell whether arguments include one of the given options.

    Parameters
    ----------
    args : list[str]
        Arguments after the subcommand.
    longs : set[str]
        Long options, such as ``"--force"``. git also accepts a prefix of a
        long option (``--worktre``), so any prefix counts.
    shorts : str
        Short option letters, also found in a cluster such as ``-qf``.
    value_shorts : str
        Short option letters that take a value; the rest of their cluster is
        that value (``-bfix``).

    Returns
    -------
    bool
        True when one of the options appears before ``--``.
    """
    for arg in args:
        if arg == "--":
            break
        name = arg.split("=", 1)[0]
        if name.startswith("--") and any(o.startswith(name) for o in longs):
            return True
        if arg.startswith("-") and not arg.startswith("--"):
            for letter in arg[1:]:
                if letter in shorts:
                    return True
                if letter in value_shorts:
                    break
    return False


def check_git(args: list[str]) -> None:
    """Deny git commands that delete work.

    Parameters
    ----------
    args : list[str]
        Arguments after `git`.
    """
    subcommand, args = split_git(args)
    if subcommand == "reset" and has_option(args, {"--hard"}):
        deny(
            "git reset --hard discards uncommitted changes, so it is not allowed."
            + ASK_USER
        )
    if subcommand == "checkout" and (
        ("--" in args and args.index("--") < len(args) - 1)
        or "." in args
        or has_option(args, {"--force"}, "f", "bB")
    ):
        deny(
            "git checkout with paths or --force discards uncommitted changes,"
            " so it is not allowed." + ASK_USER
        )
    if subcommand == "switch" and has_option(
        args, {"--discard-changes", "--force"}, "f", "cC"
    ):
        deny(
            "git switch --discard-changes discards uncommitted changes,"
            " so it is not allowed." + ASK_USER
        )
    if subcommand == "restore" and not (
        has_option(args, {"--staged"}, "S", "s")
        and not has_option(args, {"--worktree"}, "W", "s")
    ):
        deny(
            "git restore discards uncommitted changes in the working tree,"
            " so it is not allowed. git restore --staged alone is allowed." + ASK_USER
        )
    if subcommand == "stash" and (
        args[:1] == ["clear"]
        or (
            args[:1] in (["drop"], ["pop"])
            and not any(re.fullmatch(r"stash@\{\d+\}", a) for a in args)
        )
    ):
        deny(
            "git stash clear and git stash drop/pop without stash@{n}"
            " affect entries that other worktrees share, so they are not allowed."
            " Find your entry by its message and pass its stash@{n}." + ASK_USER
        )
    if subcommand == "clean" and not any(
        a == "--dry-run" or re.match(r"^-[a-z]*n", a) for a in args
    ):
        deny(
            "git clean deletes untracked files in bulk, so it is not allowed."
            " List the targets with `git clean -n`"
            f" and pass the listed file paths to rm exactly as shown. {DELETE_RULES}"
        )


class DestructiveChecks(Checks):
    """Deny commands that destroy work another task may need.

    Parameters
    ----------
    folders : SessionFolders
        Tells which non-empty directories `rm -r` may delete.
    """

    def __init__(self, folders: SessionFolders) -> None:
        self.folders = folders

    def command(
        self, name: str, args: list[str], cwd: str | None, wrapped: bool
    ) -> None:
        """Check one simple command."""
        if wrapped and name != "rm":
            # The wrapper's arguments were not understood; check any rm it may run.
            for i, arg in enumerate(args):
                if os.path.basename(arg) == "rm":
                    check_rm(args[i + 1 :], cwd, self.folders)
        if name == "rm":
            check_rm(args, cwd, self.folders)
        elif name == "find":
            check_find(args)
        elif name == "xargs":
            for i, arg in enumerate(args):
                if os.path.basename(arg) == "rm" and is_recursive_rm(args[i + 1 :]):
                    deny(
                        "xargs rm -r deletes targets that cannot be checked,"
                        f" so it is not allowed. {HOW_TO}"
                    )
        elif name == "git":
            check_git(args)

    def code(self, text: str) -> None:
        """Check code passed to an interpreter."""
        scan_raw(text)

    def unparsed(self, text: str) -> None:
        """Check a command line that could not be split into words."""
        if re.search(r"\brm\s[^\n;|&]*(-[a-zA-Z]*[rR]|--recursive)", text):
            deny(
                "Stopped because the command could not be parsed"
                f" and it contains a recursive rm. {HOW_TO}"
            )
        scan_raw(text)


def check_shell(text: str, cwd: str, transcript_path: object = None) -> None:
    """Check a whole shell command line.

    Parameters
    ----------
    text : str
        Command text as given to the Bash tool.
    cwd : str
        Working directory.
    transcript_path : object
        `transcript_path` of the hook input, or None when it is absent.
    """
    folders = SessionFolders(transcript_path)
    shell_commands.check_shell(text, cwd, [], DestructiveChecks(folders))


def main() -> None:
    """Read the hook input from stdin and print a deny decision when needed."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Other tools (Codex's apply_patch) may carry text in tool_input.command too.
    if "tool_name" in data and data["tool_name"] != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        check_shell(
            command, data.get("cwd") or os.getcwd(), data.get("transcript_path")
        )
    except DeniedError as e:
        reason = str(e)
    except Exception as e:  # noqa: BLE001 - fail closed only for commands that look like deletes
        if not re.search(
            r"\b(rm|find|xargs|git|rmtree|remove-item|rd|rimraf)\b",
            command,
            re.IGNORECASE,
        ):
            return
        reason = (
            "Stopped because the hook could not parse the command"
            f" ({type(e).__name__}: {e})."
            " Split the command and run it again."
            " If it is still blocked, report it as a bug in block-destructive-commands."
        )
    else:
        return
    print_denial(reason)


if __name__ == "__main__":
    main()
