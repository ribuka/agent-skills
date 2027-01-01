"""PreToolUse hook for shell commands: block commands that destroy work another task may need.

Agents have deleted other tasks' files with `rm -rf tmp`. This hook denies:

- `rm -r` (and `-rf`, `-R`, `--recursive`) whose target is a non-empty directory,
  or whose target cannot be checked (command substitution, unset variable).
- `Remove-Item -Recurse` and its aliases (`ri`, `rd`, `rmdir`, `del`, `erase`, `rm`)
  written directly in PowerShell, by the same standard for the target. A target given
  as a variable, an expression, or through a pipe is denied.
- Deletes whose targets cannot be checked at all: `find -delete` (unless `-empty`),
  `find -exec rm -r`, `xargs rm -r`, `git clean`, `shutil.rmtree`,
  `Remove-Item -Recurse`, `rd /s`, `rimraf`, `fs.rm(..., {recursive: true})`.
- `bash -c` that runs the output of a command substitution as a command, such as
  `bash -c "$(cat x.sh)"`, when the whole command line also contains a word such as
  `rm` or `git`. What it runs cannot be checked.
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

With `tool_name` `Bash` the shell is unknown, because Codex also runs PowerShell under
that name. The user decided not to guess it: the command is read by the rules of both
Bash and PowerShell, and denied if either reading deletes a non-empty directory. They
accepted that this denies some Bash commands that are harmless in Bash, such as
`(cd a && ls); rm -r b` when `a/b` is not empty. The PowerShell reading of a `Bash`
command checks only deletes. When one shell cannot split the command into words, it
would run none of it, so only the other reading decides.

With `tool_name` `PowerShell` (Claude Code's PowerShell tool) only the PowerShell
reading is used, and it checks everything above.

Reads the hook input (JSON) from stdin and prints a deny decision, or nothing.
Input whose `tool_name` is present and is neither of the two is not checked.
"""

import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import NamedTuple, NoReturn

# resolve() follows the junction the hook is installed through.
sys.path[:0] = [
    str(Path(__file__).resolve().parent),
    str(Path(__file__).resolve().parents[1] / "_shared"),
]

import powershell_commands  # noqa: E402
import shell_commands  # noqa: E402
from powershell_commands import (  # noqa: E402
    DASHES,
    REMOVE_ITEM,
    SET_LOCATION,
    Command,
    SplitError,
    Word,
    bind,
)
from shell_commands import (  # noqa: E402
    SHELLS,
    SUBST_MARKER,
    Checks,
    DeniedError,
    Found,
    deny,
    print_denial,
    shell_script,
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
POWERSHELL_HOW_TO = (
    "List its contents with"
    " `(Get-ChildItem -LiteralPath <directory> -Recurse -Force).FullName`,"
    " pass the listed file paths literally to `Remove-Item -LiteralPath` without"
    " -Recurse, then remove the emptied directories deepest first the same way."
    " Do not use variables, wildcards, expressions, or pipes for the targets,"
    " and do not change the directory in the same command."
)
DELETE_NAMES = ("remove-item", "ri", "rd", "rmdir", "del", "erase", "rm")
MOVE_NAMES = ("set-location", "sl", "cd", "chdir", "push-location", "pushd")
POP_NAMES = ("pop-location", "popd")
# A delete with a parameter that starts with `-r`, in text that could not be parsed.
RECURSIVE_DELETE = re.compile(
    rf"(?<![\w-])({'|'.join(DELETE_NAMES)})(?![\w-])"
    rf"[^;|&\n]*?(?<![{DASHES}\w])[{DASHES}]r",
    re.IGNORECASE,
)
# Wildcards that are known to match the same names in PowerShell and in Python.
SIMPLE_PATTERN = re.compile(r"(?:[^\[\]?`]|\[\w+\])*")
# Text for which the hook fails closed.
RISKY_WORD = re.compile(
    r"\b(rm|find|xargs|git|rmtree|remove-item|rd|rimraf)\b", re.IGNORECASE
)

# Seconds to decide on the exception in one hook run; the registered hook times out at 10.
EXCEPTION_TIMEOUT = 5
TRANSCRIPT_LINES = 100


class Rules(NamedTuple):
    """What differs between a delete by Bash's `rm` and one by PowerShell.

    Attributes
    ----------
    how_to : str
        How to delete a directory instead, shown with the reason.
    links : bool
        True when the exception may allow a folder that contains links.
    """

    how_to: str
    links: bool

    def deny_target(self, reason: str) -> NoReturn:
        """Deny a target that cannot be checked."""
        deny(f"{reason} {self.how_to}" if self is POWERSHELL_RULES else reason)


BASH_RULES = Rules(HOW_TO, links=True)
# Not every version of PowerShell is known to keep what a link points to.
POWERSHELL_RULES = Rules(POWERSHELL_HOW_TO, links=False)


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
        # Both readings of a command may ask about the same folder.
        self.decided: dict[tuple[str, bool], bool] = {}

    def allows(self, path: str, links: bool = True) -> bool:
        """Tell whether a folder meets every condition of the exception.

        Parameters
        ----------
        path : str
            Absolute path of a non-empty folder.
        links : bool
            False to refuse a folder that contains a link, also in Claude Code.

        Returns
        -------
        bool
            False also when a condition cannot be determined.
        """
        if self.deadline is None:
            self.deadline = time.monotonic() + EXCEPTION_TIMEOUT
        try:
            # Resolve links only once, so that the decision is kept for the folder it
            # was made for, whatever happens to a link meanwhile.
            folder = os.path.realpath(path, strict=True)
        except OSError:
            return False
        key = (folder, links)
        if key in self.decided:
            return self.decided[key]
        try:
            allowed = self._check(Path(folder), links)
            self._remaining()
        except Exception:  # noqa: BLE001 - whatever cannot be determined stays denied
            allowed = False
        self.decided[key] = allowed
        return allowed

    def _check(self, folder: Path, links: bool) -> bool:
        if not isinstance(self.transcript_path, str):
            return False
        start = session_start(self.transcript_path)
        if start is None:
            return False
        root = self._linked_worktree(folder)
        return (
            root is not None
            and self._is_untracked(root, folder)
            and self._is_created_since(start, folder, links)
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

    def _is_created_since(self, start: float, folder: Path, links: bool) -> bool:
        """Tell whether the folder and everything in it were created since a time."""
        projects = os.path.realpath(os.path.expanduser("~/.claude/projects"))
        log = Path(os.path.realpath(self.transcript_path, strict=True))
        # Git Bash's rm, which Claude Code uses, deletes a link and keeps its target.
        links_allowed = links and log.is_relative_to(projects)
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


def scan_raw(text: str, how_to: str) -> None:
    """Deny code that deletes a directory tree with a library call.

    Parameters
    ----------
    text : str
        Code passed to an interpreter (an argument or a heredoc body).
    how_to : str
        How to delete a directory instead.
    """
    # Text inside string literals is data (e.g. a script that edits code calling rmtree), not a call.
    code = STRING_LITERAL.sub('""', text)
    for pattern, label in RAW_PATTERNS:
        if re.search(pattern, code, re.IGNORECASE):
            deny(f"Deleting a directory tree ({label}) is not allowed. {how_to}")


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


def check_paths(
    paths: list[str], word: str, folders: SessionFolders, rules: Rules
) -> None:
    """Deny when one of the paths is a non-empty directory that must be kept.

    Parameters
    ----------
    paths : list[str]
        Paths that a target stands for.
    word : str
        The target as written in the command.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    rules : Rules
        Rules for the command that deletes.
    """
    for path in paths:
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        with os.scandir(path) as entries:
            if next(entries, None) is None:
                continue
        if not folders.allows(path, rules.links):
            deny(
                f"Cannot delete a non-empty directory ({word})."
                " rm -r is allowed only for a folder below tmp/ of a linked git"
                " worktree that git ignores, when the folder and everything in it"
                " were created after this session started (outside Claude Code,"
                f" also only when it contains no links). Otherwise: {rules.how_to}"
            )


def check_target(
    target: str, cwd: str | None, folders: SessionFolders, rules: Rules
) -> None:
    """Deny when a recursive delete target is, or may be, a non-empty directory.

    Parameters
    ----------
    target : str
        Operand of `rm -r`, with quotes removed.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    rules : Rules
        Rules for the command that deletes.
    """
    if "$(" not in target:
        target = os.path.expandvars(target)
    if "$" in target or "`" in target:
        rules.deny_target(
            f"Cannot check the delete target ({target}). Write the target literally."
        )
    for word in expand_braces(target):
        path = to_native(word)
        if not os.path.isabs(path):
            if cwd is None:
                rules.deny_target(
                    f"The working directory is unknown ({target}). Use an absolute path."
                )
            path = os.path.join(cwd, path)
        # Quotes are already removed, so also check the literal path (`rm -rf 'a[1]'`).
        matches = glob.glob(path) if glob.has_magic(path) else []
        check_paths([path, *matches], word, folders, rules)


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


def check_rm(
    args: list[str], cwd: str | None, folders: SessionFolders, rules: Rules
) -> None:
    """Check every operand of a recursive `rm`.

    Parameters
    ----------
    args : list[str]
        Arguments after `rm`.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    rules : Rules
        Rules for the command that deletes.
    """
    if not is_recursive_rm(args):
        return
    options_done = False
    for arg in args:
        if not options_done and arg == "--":
            options_done = True
        elif options_done or not arg.startswith("-") or arg == "-":
            check_target(arg, cwd, folders, rules)


def check_find(args: list[str], how_to: str) -> None:
    """Deny `find` that deletes non-empty entries.

    Parameters
    ----------
    args : list[str]
        Arguments after `find`.
    how_to : str
        How to delete a directory instead.
    """
    # find evaluates left to right, so -delete is safe only after -empty has
    # matched, with no negation or alternative that could skip -empty.
    if "-delete" in args and (
        "-empty" not in args
        or args.index("-empty") > args.index("-delete")
        or any(a in ("!", "-not", "-o", "-or", ",") for a in args)
    ):
        deny(
            f"find -delete can delete a directory tree, so it is not allowed. {how_to}"
        )
    for i, arg in enumerate(args[:-1]):
        if (
            arg in ("-exec", "-execdir", "-ok", "-okdir")
            and os.path.basename(args[i + 1]) == "rm"
            and is_recursive_rm(args[i + 2 :])
        ):
            deny(
                "find -exec rm -r can delete a directory tree, so it is not allowed. "
                + how_to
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


def runs_substitution(script: str) -> bool:
    """Tell whether a shell runs the output of a command substitution as a command.

    Parameters
    ----------
    script : str
        Argument of `bash -c`, where markers stand for the substitutions that the
        calling shell expands.

    Returns
    -------
    bool
        False when the output is only passed to a command as an argument.
    """
    output = "$__HOOK_OUTPUT__"
    text = re.sub(SUBST_MARKER, lambda m: output, script)
    if output not in text:
        return False
    marked, _ = shell_commands.mark_substitutions(
        shell_commands.split_heredocs(text, [])
    )
    try:
        tokens = shell_commands.tokenize(marked)
    except ValueError:
        return True
    for item in shell_commands.split_commands(tokens):
        if isinstance(item, list):
            command, _, _ = shell_commands.strip_prefix(item)
            code = command if command[:1] == ["eval"] else command[:1]
            if any(output in word for word in code):
                return True
    return False


class DestructiveChecks(Checks):
    """Deny commands that destroy work another task may need.

    Parameters
    ----------
    text : str
        Whole command string as given to the tool.
    folders : SessionFolders
        Tells which non-empty directories `rm -r` may delete.
    rules : Rules
        Rules for the shell that runs the command.
    """

    def __init__(self, text: str, folders: SessionFolders, rules: Rules) -> None:
        self.risky = RISKY_WORD.search(text) is not None
        self.folders = folders
        self.rules = rules

    def command(
        self, name: str, args: list[str], cwd: str | None, wrapped: bool
    ) -> None:
        """Check one simple command."""
        if wrapped and name != "rm":
            # The wrapper's arguments were not understood; check any rm it may run.
            for i, arg in enumerate(args):
                if os.path.basename(arg) == "rm":
                    check_rm(args[i + 1 :], cwd, self.folders, self.rules)
        if name == "rm":
            check_rm(args, cwd, self.folders, self.rules)
        elif name == "find":
            check_find(args, self.rules.how_to)
        elif name == "xargs":
            for i, arg in enumerate(args):
                if os.path.basename(arg) == "rm" and is_recursive_rm(args[i + 1 :]):
                    deny(
                        "xargs rm -r deletes targets that cannot be checked,"
                        f" so it is not allowed. {self.rules.how_to}"
                    )
        elif name == "git":
            check_git(args)
        elif name in SHELLS and self.risky:
            # The output may be a script that an earlier command on this line wrote.
            if any(runs_substitution(script) for script in shell_script(args)):
                deny(
                    f"Cannot check what {name} -c runs, because it runs the output of"
                    " a command substitution. Write the commands literally."
                )

    def code(self, text: str) -> None:
        """Check code passed to an interpreter."""
        scan_raw(text, self.rules.how_to)

    def unparsed(self, text: str) -> None:
        """Check a command line that could not be split into words."""
        if re.search(r"\brm\s[^\n;|&]*(-[a-zA-Z]*[rR]|--recursive)", text):
            deny(
                "Stopped because the command could not be parsed"
                f" and it contains a recursive rm. {self.rules.how_to}"
            )
        scan_raw(text, self.rules.how_to)


def powershell_path(text: str) -> str | None:
    """Convert a path as PowerShell reads it to a path Python can open.

    Parameters
    ----------
    text : str
        Path without quotes.

    Returns
    -------
    str or None
        Path with `/` as the separator, or None when it is not in the file system or
        on a named drive, such as `Temp:`.
    """
    path = re.sub(
        r"^(Microsoft\.PowerShell\.Core[\\/])?FileSystem::", "", text, flags=re.I
    ).replace("\\", "/")
    if "::" in path or re.match(r"[^/:]{2,}:", path):
        return None
    return os.path.expanduser(path) if re.match(r"~(/|$)", path) else path


def is_full_path(path: str) -> bool:
    """Tell whether a path does not depend on the working directory or its drive."""
    return os.path.isabs(path) and (
        os.name != "nt" or bool(os.path.splitdrive(path)[0])
    )


def matching_paths(path: str, literal: bool, cwd: str | None) -> list[str]:
    """Return the paths that a path stands for: itself, and what its wildcards match.

    Parameters
    ----------
    path : str
        Path from `powershell_path`.
    literal : bool
        True for `-LiteralPath`, where wildcards are ordinary characters.
    cwd : str or None
        Working directory, or None when the path does not depend on it.

    Returns
    -------
    list[str]
        Paths, which may not exist.
    """
    paths = [os.path.join(cwd or "", path)]
    if not literal and glob.has_magic(path):
        # A backquote makes the next character literal, and so do two of them.
        pattern = re.sub(r"`+(.)", lambda m: glob.escape(m[1]), path, flags=re.DOTALL)
        # `[!]` is `!` in PowerShell. Python would look for a later `]`.
        pattern = re.sub(
            r"\[[^\]]+\]", lambda m: "!" if m[0] == "[!]" else m[0], pattern
        )
        # `[!a]` is `!` or `a` in PowerShell, not "other than `a`". Repeating the last
        # character in front keeps a range such as `[!-z]`.
        pattern = re.sub(r"\[(![^\]]*([^\]]))\]", r"[\2\1]", pattern)
        pattern = os.path.join(glob.escape(cwd or ""), pattern)
        paths += glob.glob(pattern, include_hidden=True)
    return paths


def attributes(path: str) -> int:
    """Return the Windows attributes of a file, folder, or link itself."""
    try:
        return getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return 0


def matching_folders(path: str, cwd: str | None) -> list[str]:
    """Return the folders that `Set-Location` finds for a path with wildcards.

    Parameters
    ----------
    path : str
        Path from `powershell_path`.
    cwd : str or None
        Working directory, or None when the path does not depend on it.

    Returns
    -------
    list[str]
        Folders without duplicates. A hidden folder counts only where the path names
        it without wildcards, and a link to a missing folder counts too.
    """
    names = [name for name in path.split("/") if name]
    found = []
    # The first path is the one as written, which a wildcard does not mean.
    for match in matching_paths(path, False, cwd)[1:]:
        folder = match.rstrip("/" + os.sep)
        if not os.path.isdir(folder) and not (
            attributes(folder) & stat.FILE_ATTRIBUTE_DIRECTORY
        ):
            continue
        for name in reversed(names):
            if glob.has_magic(name) and (
                attributes(folder) & stat.FILE_ATTRIBUTE_HIDDEN
            ):
                break
            folder = os.path.dirname(folder)
        else:
            found.append(os.path.normpath(match))
    return list(dict.fromkeys(found))


def resolve_location(word: Word, literal: bool, cwd: str | None) -> list[str | None]:
    """Resolve the directory that `Set-Location` and the like move to.

    Parameters
    ----------
    word : Word
        Where to move.
    literal : bool
        True for a value of `-LiteralPath`.
    cwd : str or None
        Working directory before the move, or None when it is unknown.

    Returns
    -------
    list[str or None]
        Every directory it may be in afterwards. None is an unknown one, also when
        the directory does not exist.
    """
    path = powershell_path(word.text)
    if word.variable or word.expression or word.block or path in (None, "-", "+"):
        return [None]
    if cwd is None and not is_full_path(path):
        return [None]
    if literal or not glob.has_magic(path):
        path = os.path.join(cwd or "", path)
        return [os.path.normpath(path) if os.path.isdir(path) else None]
    found = matching_folders(path, cwd)
    if not SIMPLE_PATTERN.fullmatch(path):
        # PowerShell may find other folders than Python for `?`, a backquote, or
        # another `[ ]`, so nothing is ruled out.
        return [None, cwd, *found]
    if len(found) > 1:
        return [cwd]  # PowerShell moves only when a single folder matches.
    return found or [None]


def move(command: Command, cwds: list[str | None]) -> list[str | None]:
    """Return every directory PowerShell may be in after a move.

    Parameters
    ----------
    command : Command
        `Set-Location`, `Pop-Location`, or an alias of them.
    cwds : list[str or None]
        Directories it may be in before; None is an unknown one.

    Returns
    -------
    list[str or None]
        Directories without duplicates.
    """
    targets = bind(command, SET_LOCATION).targets
    if command.name in POP_NAMES or len(targets) > 1 or (command.piped and not targets):
        moved = [None]
    elif targets:
        moved = [to for cwd in cwds for to in resolve_location(*targets[0], cwd)]
    else:
        moved = [*cwds, os.path.expanduser("~")]
    return list(dict.fromkeys(moved if command.alone else cwds + moved))


def check_remove_item(
    command: Command,
    cwd: str | None,
    folders: SessionFolders,
    rules: Rules,
    bash_decides: bool,
) -> None:
    """Check the targets of `Remove-Item -Recurse` or an alias of it.

    Parameters
    ----------
    command : Command
        The command.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    rules : Rules
        `BASH_RULES` only for `rm` whose shell is unknown.
    bash_decides : bool
        True for such an `rm` when the Bash reading has also checked it. What
        PowerShell rejects or cannot tell is then left to that reading.
    """
    bound = bind(command, REMOVE_ITEM)
    recursive = "recurse" in bound.switches
    if command.name == "rm" and bound.unknown:
        if bash_decides:
            return
        recursive = recursive or is_recursive_rm(bound.unknown)
    if not recursive:
        return
    unchecked = f"Cannot check the targets of Remove-Item -Recurse. {rules.how_to}"
    if command.piped and not bound.targets:
        deny(unchecked)
    for word, literal in bound.targets:
        if word.expression:
            deny(unchecked)
        if word.block:
            if bash_decides:
                continue  # `{a,b}` of Bash.
            deny(unchecked)
        text = word.text
        if word.variable:
            if rules is BASH_RULES:
                text = os.path.expandvars(text)
            if rules is not BASH_RULES or "$" in text:
                rules.deny_target(
                    f"Cannot check the delete target ({text})."
                    " Write the target literally."
                )
        path = powershell_path(text)
        if path is None:
            deny(unchecked)
        if cwd is None and not is_full_path(path):
            # Bash reads `\` and `FileSystem::` differently, so it has not checked a
            # path that contains them.
            if bash_decides and path == text:
                continue
            rules.deny_target(
                f"The working directory is unknown ({text}). Use an absolute path."
            )
        check_paths(matching_paths(path, literal, cwd), text, folders, rules)


def check_powershell(
    text: str, cwd: str, folders: SessionFolders, is_bash: bool, bash_decided: bool
) -> None:
    """Check a whole command string by the rules of PowerShell.

    Parameters
    ----------
    text : str
        Command string.
    cwd : str
        Working directory.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    is_bash : bool
        True when the tool is `Bash`, so the shell is unknown and only deletes are
        checked.
    bash_decided : bool
        True when the Bash reading has checked the same text.

    Raises
    ------
    SplitError
        If the text cannot be split into words. Nothing has been checked then.
    """
    cwds: list[str | None] = [cwd]
    checks = DestructiveChecks(text, folders, POWERSHELL_RULES)
    for command in powershell_commands.split_commands(text):
        name = command.name
        if name in MOVE_NAMES or name in POP_NAMES:
            cwds = move(command, cwds)
        elif name in DELETE_NAMES:
            is_rm = is_bash and name == "rm"
            rules = BASH_RULES if is_rm else POWERSHELL_RULES
            for directory in cwds:
                check_remove_item(
                    command, directory, folders, rules, is_rm and bash_decided
                )
        elif not is_bash:
            for directory in cwds:
                shell_commands.check_command(
                    command.words, directory, Found([], []), checks
                )


def splits_in_bash(text: str) -> bool:
    """Tell whether Bash can split a command string into words.

    Parameters
    ----------
    text : str
        Command string.

    Returns
    -------
    bool
        False when a quote is not closed, so Bash runs none of it.
    """
    marked, _ = shell_commands.mark_substitutions(
        shell_commands.split_heredocs(text, [])
    )
    try:
        shell_commands.tokenize(marked)
    except ValueError:
        return False
    return True


def check_shell(text: str, cwd: str, folders: SessionFolders) -> None:
    """Check a whole command string by the rules of Bash.

    Parameters
    ----------
    text : str
        Command string.
    cwd : str
        Working directory.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    """
    checks = DestructiveChecks(text, folders, BASH_RULES)
    shell_commands.check_shell(text, cwd, [], checks)


def find_recursive_delete(text: str) -> str | None:
    """Find a recursive delete in text that could not be parsed.

    Parameters
    ----------
    text : str
        Command string.

    Returns
    -------
    str or None
        Name of the command in lower case, or None when there is none.
    """
    text = shell_commands.split_heredocs(text.replace("\r\n", "\n"), [])
    match = RECURSIVE_DELETE.search(text.replace("`\n", " "))
    return match[1].lower() if match else None


def deny_crash(error: Exception) -> NoReturn:
    """Deny a command because the hook failed while checking it.

    Parameters
    ----------
    error : Exception
        What was raised.
    """
    deny(
        "Stopped because the hook could not parse the command"
        f" ({type(error).__name__}: {error})."
        " Split the command and run it again."
        " If it is still blocked, report it as a bug in block-destructive-commands."
    )


def check_tool(tool: str, text: str, cwd: str, transcript_path: object) -> None:
    """Check a command string by the rules of every shell that may run it.

    Parameters
    ----------
    tool : str
        `Bash` or `PowerShell`.
    text : str
        Command string as given to the tool.
    cwd : str
        Working directory.
    transcript_path : object
        `transcript_path` of the hook input, or None when it is absent.
    """
    folders = SessionFolders(transcript_path)
    is_bash = tool == "Bash"
    bash_decided = bash_crashed = False
    if is_bash:
        try:
            bash_decided = splits_in_bash(text)
            if bash_decided:
                check_shell(text, cwd, folders)
        except DeniedError:
            raise
        except Exception as e:  # noqa: BLE001 - fail closed only for risky text
            if RISKY_WORD.search(text):
                deny_crash(e)
            bash_decided, bash_crashed = False, True
    try:
        check_powershell(text, cwd, folders, is_bash, bash_decided)
        return
    except DeniedError:
        raise
    except SplitError:
        if bash_decided:
            return
    except Exception as e:  # noqa: BLE001 - fail closed only for risky text
        if find_recursive_delete(text) or (not is_bash and RISKY_WORD.search(text)):
            deny_crash(e)
        if bash_decided:
            return
    # Neither reading could split the text.
    name = find_recursive_delete(text)
    is_bash_rm = is_bash and name == "rm"
    rules = BASH_RULES if is_bash_rm else POWERSHELL_RULES
    unparsed = (
        "Stopped because the command could not be parsed"
        f" and it contains a recursive Remove-Item. {rules.how_to}"
    )
    # Before the checks for Bash, whose reason would explain `find` and `rm`.
    if name is not None and not is_bash_rm:
        deny(unparsed)
    if not is_bash:
        stripped = shell_commands.split_heredocs(text, [])
        DestructiveChecks(text, folders, POWERSHELL_RULES).unparsed(stripped)
    elif not bash_crashed:
        check_shell(text, cwd, folders)
    if name is not None:
        deny(unparsed)


def main() -> None:
    """Read the hook input from stdin and print a deny decision when needed."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Other tools (Codex's apply_patch) may carry text in tool_input.command too.
    tool = data.get("tool_name", "Bash")
    if tool not in ("Bash", "PowerShell"):
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    cwd = data.get("cwd") or os.getcwd()
    try:
        try:
            check_tool(tool, command, cwd, data.get("transcript_path"))
        except DeniedError:
            raise
        except Exception as e:  # noqa: BLE001 - fail closed only for risky text
            if RECURSIVE_DELETE.search(command) or RISKY_WORD.search(command):
                deny_crash(e)
    except DeniedError as e:
        print_denial(str(e))


if __name__ == "__main__":
    main()
