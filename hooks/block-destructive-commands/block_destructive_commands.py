"""PreToolUse hook for shell commands: block commands that destroy work another task may need.

Agents have deleted other tasks' files with `rm -rf tmp`. This hook denies:

- `rm -r` (and `-rf`, `-R`, `--recursive`) whose target is a non-empty directory,
  or whose target cannot be checked (command substitution, unset variable).
- `Remove-Item -Recurse` of PowerShell and its aliases (`ri`, `rd`, `rmdir`, `del`,
  `erase`), also in a script block, by the same criteria. A target given by a
  variable, an expression, or a pipe cannot be checked.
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

Deleting a non-empty directory is allowed only for a folder below `tmp/` of a
linked git worktree that git ignores, when the folder and everything in it were
created after the session started (see `SessionFolders`). For PowerShell, the folder
must also contain no links: whether their targets survive is not verified. When any
of this cannot be determined, the command is denied. Limits of this exception:

- It knows only that a folder was created after the session started, not that this
  session created it. Files of another session running in the same worktree, or
  files another task created before an old session was resumed, can be deleted too.
- It does not protect the only copy of a credential that was created in `tmp/`
  during the session, or moved there from another drive.

Reads the hook input (JSON) from stdin and prints a deny decision, or nothing.
Input whose `tool_name` is present and is neither `Bash` nor `PowerShell` is not
checked.

Codex runs PowerShell but calls the tool `Bash`, so the command of a `Bash` tool is
read twice: by the rules of Bash, and as PowerShell (see `read_powershell`). It is
denied when either reading is. The syntax of PowerShell is not parsed completely:
module-qualified names, aliases made by the user, `Invoke-Expression`, and calls of
.NET such as `[System.IO.Directory]::Delete()` are not recognized.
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
    SUBST_MARKER,
    Checks,
    DeniedError,
    deny,
    mark_substitutions,
    parenthesis_end,
    print_denial,
    resolve_dir,
    split_commands,
    split_git,
    split_heredocs,
    strip_prefix,
    to_native,
    tokenize,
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

REMOVE_ITEM = {"remove-item", "ri", "rd", "rmdir", "del", "erase"}
MOVES = {"cd", "set-location", "sl", "chdir", "push-location"}
# Commands whose arguments are read, so an expression among them must stay in place.
READS_ARGUMENTS = re.compile(
    rf"(?:^|\s)(?:{'|'.join(sorted(REMOVE_ITEM | MOVES | {'rm'}))})\s", re.IGNORECASE
)
RECURSIVE_REMOVE_ITEM = re.compile(
    rf"(?<![\w-])(?:{'|'.join(sorted(REMOVE_ITEM))})\b[^\n;|&]*"
    r"\s-r(?:e(?:c(?:u(?:r(?:se?)?)?)?)?)?\b",
    re.IGNORECASE,
)
# Names of commands that only PowerShell has, such as `Out-Null`.
CMDLET = re.compile(
    r"(?:add|clear|compare|compress|convert|convertfrom|convertto|copy|expand|export"
    r"|foreach|format|get|import|invoke|join|measure|move|new|out|pop|push|read|remove"
    r"|rename|resolve|select|set|sort|split|start|stop|tee|test|unblock|update|wait"
    r"|where|write)-[a-z]+|gci|sl|chdir"
)
FILE_SYSTEM = re.compile(
    r"^(?:Microsoft\.PowerShell\.Core[\\/])?FileSystem::", re.IGNORECASE
)
# Another provider (`Registry::x`) or a named drive (`Temp:/x`), not a drive letter.
OTHER_PROVIDER = re.compile(r"::|^\w{2,}:")
LINE_CONTINUATION = re.compile(r"`\r?\n")
HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n(.*?)\r?\n\1@", re.DOTALL)
BLOCK_COMMENT = re.compile(r"<#.*?#>", re.DOTALL)
ASSIGNMENT = re.compile(r"\s*(\[[\w.\[\]]+\]\s*)?\$[\w:.]+\s*\+?\s*")
# Braces that are part of a word: `${x}`, `stash@{1}`, `{a,b}` of Bash, `{}` of find.
WORD_BRACES = re.compile(r"[$@]\{[^{}\n]*\}|\{[^{}\s;|&]*,[^{}\s;|&]*\}|\{\}")
# Stands for a comma between array elements in the text that `read_powershell` returns.
COMMA = "\0"

# Parameters of Remove-Item and Set-Location with a value. An abbreviation that fits
# several means the first one, so Path and LiteralPath come first.
VALUE_PARAMETERS = [
    "path",
    "literalpath",
    "pspath",
    "lp",
    "filter",
    "include",
    "exclude",
    "stream",
    "stackname",
    "credential",
    "erroraction",
    "ea",
    "errorvariable",
    "ev",
    "warningaction",
    "wa",
    "warningvariable",
    "wv",
    "informationaction",
    "infa",
    "informationvariable",
    "iv",
    "progressaction",
    "proga",
    "outvariable",
    "ov",
    "outbuffer",
    "ob",
    "pipelinevariable",
    "pv",
]
PATH_PARAMETERS = {"path", "literalpath", "pspath", "lp"}
SWITCHES = ["recurse", "force", "passthru", "confirm", "cf", "whatif", "wi"]
SWITCHES += ["verbose", "vb", "debug", "db", "usetransaction"]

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
    """Tell which non-empty folders may be deleted.

    Parameters
    ----------
    transcript_path : object
        `transcript_path` of the hook input, or None when it is absent.
    """

    def __init__(self, transcript_path: object = None) -> None:
        self.transcript_path = transcript_path
        self.deadline: float | None = None
        self.allowed: set[tuple[str, bool]] = set()

    def allows(self, path: str, links: bool) -> bool:
        """Tell whether a folder meets every condition of the exception.

        Parameters
        ----------
        path : str
            Absolute path of a non-empty folder.
        links : bool
            False when the folder must contain no links, because the command may
            not keep what they point to (PowerShell).

        Returns
        -------
        bool
            False also when a condition cannot be determined.
        """
        if (path, links) in self.allowed:
            return True  # The same target in the other reading of the command.
        if self.deadline is None:
            self.deadline = time.monotonic() + EXCEPTION_TIMEOUT
        try:
            allowed = self._check(path, links)
            self._remaining()
            if allowed:
                self.allowed.add((path, links))
            return allowed
        except Exception:  # noqa: BLE001 - whatever cannot be determined stays denied
            return False

    def _check(self, path: str, links: bool) -> bool:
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


def read_powershell(text: str, backslash_escapes: bool) -> str:
    """Rewrite a PowerShell command line so that the rules of Bash read it alike.

    - `\\` outside quotes separates folders, and a backquote escapes.
    - The commands in a script block become commands of their own.
    - `(...)` and `@(...)` among the arguments of a command that deletes or moves
      become `$(...)`, which stays one word whose value is unknown.
    - Array elements (`a, b`) become one word, joined by `COMMA`.

    Parameters
    ----------
    text : str
        Command text without heredoc bodies.
    backslash_escapes : bool
        True when the text may be for Bash, where `\\"` inside double quotes does
        not close them.

    Returns
    -------
    str
        Text for Bash. The text inside `$(...)` is left as it is.
    """
    out: list[str] = []
    command = 0  # Where the current command starts in out.
    reader = -1  # The command that is known to be one of READS_ARGUMENTS.
    blocks: list[bool] = []  # For each open script block, whether it may not run.
    quote = ""
    i = 0
    while i < len(text):
        c, following = text[i], text[i + 1 : i + 2]
        continued = LINE_CONTINUATION.match(text, i)
        if quote == "'":
            if c == "'" and following == "'":
                out.append("'\"'\"'")
                i += 2
                continue
            if c == "'":
                quote = ""
            out.append(c)
            i += 1
        elif text.startswith("$(", i):
            end, _ = parenthesis_end(text, i + 1)
            out.append(text[i:end])
            i = end
        elif continued:
            out.append(" ")
            i = continued.end()
        elif quote:
            if c == "`":
                out.append("\"'\"'\"" if following == '"' else following)
                i += 2
            elif c == "\\":
                out.append(c + following if backslash_escapes else "/")
                i += 2 if backslash_escapes else 1
            else:
                if c == '"':
                    quote = ""
                out.append(c)
                i += 1
        elif c == "`":
            out.append("'\"'" if following == '"' else f'"{following}"')
            i += 2
        elif here_string := HERE_STRING.match(text, i):
            kind, body = here_string.groups()
            other = '"' if kind == "'" else "'"
            body = body.replace(kind, other)
            if kind == '"':
                body = body.replace("`", "").replace("\\", "/")
            out.append(kind + body + kind)
            i = here_string.end()
        elif comment := BLOCK_COMMENT.match(text, i):
            out.append(" ")
            i = comment.end()
        elif c in "'\"":
            quote = c
            out.append(c)
            i += 1
        elif c == "\\":
            newline = re.match(r"\r?\n", text[i + 1 : i + 3])
            if backslash_escapes and newline and (not i or text[i - 1].isspace()):
                # A line continuation of Bash, not a folder's trailing separator.
                out.append(" ")
                i += 1 + newline.end()
            else:
                out.append("/")
                i += 1
        elif c == "#":
            if i == 0 or text[i - 1] in " \t\r\n;&|(){}":
                end = text.find("\n", i)
                i = len(text) if end < 0 else end
            else:
                out.append('"#"')
                i += 1
        elif braces := WORD_BRACES.match(text, i):
            out.append(braces[0].replace("\\", "/"))
            i = braces.end()
        elif c == "{":
            # Bash's `{ ...; }` always runs. A script block follows `try`, `)`, or `%`.
            before = next((o for o in reversed(out) if o.strip(" \t")), ";")[-1]
            if before == "\n":
                before = next((o for o in reversed(out) if o.strip()), ";")[-1]
                before = before if before == ")" else ";"
            maybe = before not in ";&|("
            blocks.append(maybe)
            out.append("\nif\n" if maybe else "\n")
            command = len(out)
            i += 1
        elif c == "}":
            out.append("\nfi\n" if blocks and blocks.pop() else "\n")
            command = len(out)
            i += 1
        elif c == ",":
            while out and out[-1].isspace():
                out.pop()
            out.append(COMMA)
            i += 1
            while i < len(text) and text[i].isspace():
                i += 1
        elif c in "(@" and (c == "(" or following == "("):
            start = i + (c == "@")
            if reader != command and READS_ARGUMENTS.search("".join(out[command:])):
                reader = command
            if reader == command:
                end, _ = parenthesis_end(text, start)
                out.append("$" + text[start:end])
                i = end
            else:
                out.append("(")
                command = len(out)
                i = start + 1
        elif c == "=" and ASSIGNMENT.fullmatch("".join(out[command : command + 200])):
            out.append(";")
            command = len(out)
            i += 1
        elif c == "*" and following == ">" and out and out[-1].isspace():
            i += 1  # `*>` redirects every stream.
        else:
            out.append(c)
            i += 1
            if c in ";&|)\n":
                command = len(out)
    return "".join(out)


def scan_raw(text: str, remove_item: bool = True) -> None:
    """Deny code that deletes a directory tree with a library call.

    Parameters
    ----------
    text : str
        Code passed to an interpreter (an argument or a heredoc body).
    remove_item : bool
        False to leave `Remove-Item -Recurse` to `PowerShellChecks`.
    """
    # Text inside string literals is data (e.g. a script that edits code calling rmtree), not a call.
    code = STRING_LITERAL.sub('""', text)
    for pattern, label in RAW_PATTERNS:
        if label.startswith("Remove-Item") and not remove_item:
            continue
        if re.search(pattern, code, re.IGNORECASE):
            how_to = POWERSHELL_HOW_TO if label.startswith("Remove-Item") else HOW_TO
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


def check_target(
    target: str,
    cwd: str | None,
    folders: SessionFolders,
    powershell: bool = False,
    wildcards: bool = True,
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
    powershell : bool
        True when PowerShell deletes the target.
    wildcards : bool
        False when the command does not expand wildcards in the target.
    """
    how_to = POWERSHELL_HOW_TO if powershell else HOW_TO
    advice = f" {how_to}" if powershell else ""
    if "$(" not in target and not powershell:
        target = os.path.expandvars(target)
    if "$" in target or "`" in target:
        deny(
            f"Cannot check the delete target ({target}). Write the target literally."
            + advice
        )
    for word in [target] if powershell else expand_braces(target):
        path = to_native(word)
        if not os.path.isabs(path):
            if cwd is None:
                deny(
                    f"The working directory is unknown ({target}). Use an absolute path."
                    + advice
                )
            path = os.path.join(cwd, path)
        # Quotes are already removed, so also check the literal path (`rm -rf 'a[1]'`).
        # A wildcard of PowerShell also matches names that start with a dot.
        matches = (
            glob.glob(path, include_hidden=powershell)
            if wildcards and glob.has_magic(path)
            else []
        )
        for match in [path, *matches]:
            if os.path.islink(match) or not os.path.isdir(match):
                continue
            with os.scandir(match) as entries:
                if next(entries, None) is None:
                    continue
            if not folders.allows(match, links=not powershell):
                deny(
                    f"Cannot delete a non-empty directory ({word})."
                    " rm -r is allowed only for a folder below tmp/ of a linked git"
                    " worktree that git ignores, when the folder and everything in it"
                    " were created after this session started (outside Claude Code,"
                    f" also only when it contains no links). Otherwise: {how_to}"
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


def file_system_path(path: str) -> str:
    """Turn a path of PowerShell into one that the other functions resolve.

    Parameters
    ----------
    path : str
        Path as written in the command, with quotes removed.

    Returns
    -------
    str
        The path separated by `/`, without the name of the file system provider.
    """
    return FILE_SYSTEM.sub("", path).replace("\\", "/")


def parse_cmdlet(args: list[str]) -> tuple[bool, list[tuple[str, bool]]]:
    """Read the arguments of Remove-Item or Set-Location.

    Parameters
    ----------
    args : list[str]
        Arguments after the command, from text that `read_powershell` returned.

    Returns
    -------
    tuple[bool, list[tuple[str, bool]]]
        Whether `-Recurse` is among them, and the paths: positional arguments and
        the values of `-Path` and `-LiteralPath`, one for each array element, with
        whether wildcards in it are expanded (not for `-LiteralPath`). `\\` is
        replaced with `/`, and the name of the file system provider is removed.
    """
    recursive = False
    paths = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        # PowerShell also accepts the dashes that a word processor writes.
        option = re.fullmatch(r"[-\u2013-\u2015]([a-zA-Z]+)(:?)(.*)", arg, re.DOTALL)
        if option is None:
            if arg != "--":
                paths.append((arg, True))
            continue
        name, colon, value = option[1].lower(), option[2], option[3]
        names = SWITCHES + VALUE_PARAMETERS
        if name not in names:
            # `-f` fits both a switch and a value; the next word is then a target.
            name = next((n for n in names if n.startswith(name)), "")
        recursive |= name == "recurse"
        if (name in VALUE_PARAMETERS or colon) and not value and i < len(args):
            value = args[i]
            i += 1
        if name in PATH_PARAMETERS:
            paths.append((value, name == "path"))
    return recursive, [
        (file_system_path(p), wildcards)
        for path, wildcards in paths
        for p in path.split(COMMA)
        if p
    ]


def is_powershell(text: str) -> bool:
    """Tell whether a command line surely is for PowerShell.

    Parameters
    ----------
    text : str
        Command text as given to the tool.

    Returns
    -------
    bool
        True when it runs a command that only PowerShell has. Text inside quotes
        and the commands of a nested shell do not count.
    """
    text = split_heredocs(text, [])
    # When `\\"` ends a path ("tmp\\"), the quotes are closed only without escapes.
    for backslash_escapes in (True, False):
        marked, _ = mark_substitutions(read_powershell(text, backslash_escapes))
        try:
            items = split_commands(tokenize(marked))
        except ValueError:
            continue
        for item in items:
            command = strip_prefix(item)[0] if isinstance(item, list) else []
            name = command[0].lower() if command else ""
            if CMDLET.fullmatch(name) or (
                name in REMOVE_ITEM and parse_cmdlet(command[1:])[0]
            ):
                return True
        return False
    return False


def check_remove_item(
    args: list[str], cwd: str | None, folders: SessionFolders
) -> None:
    """Check every target of Remove-Item with `-Recurse`.

    Parameters
    ----------
    args : list[str]
        Arguments after the command, from text that `read_powershell` returned.
    cwd : str or None
        Working directory, or None when it is unknown.
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    """
    recursive, targets = parse_cmdlet(args)
    if not recursive:
        return
    # `@name` passes the elements of a variable.
    if not targets or any(
        re.search(SUBST_MARKER, t)
        or re.fullmatch(r"@\w+", t)
        or ("$" not in t and OTHER_PROVIDER.search(t))
        for t, _ in targets
    ):
        deny(
            f"Cannot check the targets of Remove-Item -Recurse. {POWERSHELL_HOW_TO}"
        )
    for target, wildcards in targets:
        check_target(target, cwd, folders, True, wildcards)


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

    def move(
        self, name: str, args: list[str], cwd: str | None
    ) -> tuple[bool, str | None]:
        """Follow the commands of PowerShell that change the directory, too."""
        if name == "pop-location":
            return True, None
        if name == "cd" or name not in MOVES:
            return super().move(name, args, cwd)
        # Bash's rules drop `\` from the path, so it may name another directory;
        # `PowerShellChecks` decides then.
        _, paths = parse_cmdlet(args)
        return True, resolve_dir(paths[0][0], cwd) or cwd if paths else cwd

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
        scan_raw(text, remove_item=False)


class PowerShellChecks(DestructiveChecks):
    """Deny the same commands, and `Remove-Item -Recurse`, read as PowerShell.

    Parameters
    ----------
    folders : SessionFolders
        Tells which non-empty directories may be deleted.
    certain : bool
        False when the command may be for Bash, so that `DestructiveChecks` reads it
        as well.
    bash_rules : bool
        True to keep Bash's rules where the shells contradict each other: escapes
        inside double quotes, and `cd` in a pipeline or `(...)`.
    """

    def __init__(
        self, folders: SessionFolders, certain: bool, bash_rules: bool
    ) -> None:
        super().__init__(folders)
        self.certain = certain
        self.subshells = bash_rules

    def rewrite(self, text: str) -> str:
        """Turn PowerShell's syntax into that of Bash."""
        return read_powershell(text, backslash_escapes=self.subshells)

    def move(
        self, name: str, args: list[str], cwd: str | None
    ) -> tuple[bool, str | None]:
        """Follow `cd`, `Set-Location`, `Push-Location`, and the like."""
        if name not in MOVES:
            return super().move(name, args, cwd)
        _, paths = parse_cmdlet(args)
        if paths:
            return True, resolve_dir(paths[0][0], cwd)
        if name == "cd":
            return super().move(name, [], cwd)
        return True, cwd if name == "push-location" else None

    def command(
        self, name: str, args: list[str], cwd: str | None, wrapped: bool
    ) -> None:
        """Check one simple command."""
        if name in REMOVE_ITEM or (
            name == "rm" and self.certain and parse_cmdlet(args)[0]
        ):
            check_remove_item(args, cwd, self.folders)
            return
        words = [arg.replace(COMMA, ",") for arg in args]
        if name == "rm":
            # Whether `a, b` is an array depends on the shell, so check both readings.
            words += [e for a in args if COMMA in a for e in a.split(COMMA) if e]
            words = [file_system_path(w) for w in words]
        super().command(name, words, cwd, wrapped)

    def unparsed(self, text: str) -> None:
        """Check a command line that could not be split into words."""
        if RECURSIVE_REMOVE_ITEM.search(LINE_CONTINUATION.sub(" ", text)):
            deny(
                "Stopped because the command could not be parsed"
                f" and it contains a recursive Remove-Item. {POWERSHELL_HOW_TO}"
            )
        if self.certain:
            super().unparsed(text)


def check_shell(
    text: str, cwd: str, transcript_path: object = None, powershell: bool = False
) -> None:
    """Check a whole shell command line.

    Parameters
    ----------
    text : str
        Command text as given to the tool.
    cwd : str
        Working directory.
    transcript_path : object
        `transcript_path` of the hook input, or None when it is absent.
    powershell : bool
        True when PowerShell surely runs the command. Otherwise it is read both as
        Bash and as PowerShell, because Codex also calls its PowerShell `Bash`.
    """
    folders = SessionFolders(transcript_path)
    if not powershell:
        shell_commands.check_shell(text, cwd, [], DestructiveChecks(folders))
    bash_rules = not powershell and not is_powershell(text)
    checks = PowerShellChecks(folders, powershell, bash_rules)
    shell_commands.check_shell(text, cwd, [], checks)


def main() -> None:
    """Read the hook input from stdin and print a deny decision when needed."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Other tools (Codex's apply_patch) may carry text in tool_input.command too.
    tool = data.get("tool_name", "Bash")
    if tool not in ("Bash", "PowerShell"):
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        check_shell(
            command,
            data.get("cwd") or os.getcwd(),
            data.get("transcript_path"),
            tool == "PowerShell",
        )
    except DeniedError as e:
        reason = str(e)
        if tool == "PowerShell":
            reason = reason.replace(HOW_TO, POWERSHELL_HOW_TO)
    except Exception as e:  # noqa: BLE001 - fail closed only for commands that look like deletes
        if not re.search(
            r"\b(rm|find|xargs|git|rmtree|remove-item|ri|rd|rmdir|del|erase|rimraf)\b",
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
