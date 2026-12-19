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

Reads the hook input (JSON) from stdin and prints a deny decision, or nothing.
Input whose `tool_name` is present and is not `Bash` is not checked.
"""

import glob
import json
import os
import re
import shlex
import sys
from typing import NamedTuple, NoReturn

PUNCTUATION = ";&|()<>\n"
PREFIXES = {
    "sudo",
    "command",
    "builtin",
    "env",
    "time",
    "nohup",
    "exec",
    "nice",
    "timeout",
}
# Options of a prefix that take a separate value, and positional arguments before the program.
PREFIX_OPTIONS = {
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "exec": {"-a"},
    "time": {"-f", "-o", "--format", "--output"},
}
PREFIX_POSITIONALS = {"timeout": 1}
CHDIR_OPTIONS = {"env": {"-C", "--chdir"}, "sudo": {"-D", "--chdir"}}
BLOCK_OPENERS = {"if", "while", "until", "for", "case", "select"}
BLOCK_CLOSERS = {"fi", "done", "esac"}
SUBST_MARKER = r"\$__HOOK_SUBST_(\d+)__"
# Prefix of a word that only carries substitutions from a redirection target.
REDIRECT = "\0redirect:"
KEYWORDS = {
    "if",
    "then",
    "else",
    "elif",
    "fi",
    "do",
    "done",
    "while",
    "until",
    "!",
    "{",
    "}",
}
OPERATORS = [
    "&&",
    "||",
    ";;",
    "|&",
    "<<",
    ">>",
    "<&",
    ">&",
    "&>",
    "<>",
    ";",
    "&",
    "|",
    "(",
    ")",
    "<",
    ">",
    "\n",
]
SUBSHELL_OPERATORS = {"|", "|&", "&"}
# git's global options that take a separate value (`git -C sub reset --hard`).
GIT_VALUE_OPTIONS = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
}
ASK_USER = " If it is really needed, ask the user to run it."
SHELLS = {"bash", "sh", "zsh", "dash"}
INTERPRETERS = {
    "python",
    "python3",
    "py",
    "uv",
    "uvx",
    "node",
    "deno",
    "bun",
    "npx",
    "perl",
    "ruby",
    "pwsh",
    "powershell",
    "cmd",
}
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


class DeniedError(Exception):
    """The command must not run. The message is the reason shown to the agent."""


class Found(NamedTuple):
    """Command substitutions and heredocs taken out of a command line."""

    substitutions: list[str]
    heredocs: list[tuple[str, str, bool]]


def deny(reason: str) -> NoReturn:
    """Stop checking and deny the command.

    Parameters
    ----------
    reason : str
        Reason shown to the agent.

    Raises
    ------
    DeniedError
        Always.
    """
    raise DeniedError(reason)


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


def split_heredocs(text: str, heredocs: list[tuple[str, str, bool]]) -> str:
    """Move heredoc bodies out of the command text, leaving a marker word.

    The marker ``$__HOOK_HEREDOC_<n>__`` is placed right after the heredoc
    operator, so the body is checked with the command that reads it.

    Parameters
    ----------
    text : str
        Shell command text.
    heredocs : list[tuple[str, str, bool]]
        Heredocs taken out so far in this hook call. Each heredoc found here
        is appended, and ``<n>`` is its index, so markers stay unique when
        nested text (such as a ``$(...)`` body) is split again. Each entry is
        the receiver (``"shell"``, ``"interpreter"`` or ``""``), the body,
        and whether the shell expands ``$(...)`` in it (the delimiter is not
        quoted).

    Returns
    -------
    str
        The text without heredoc bodies.
    """
    lines = text.split("\n")
    kept = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        words = {
            os.path.basename(w).lower().removesuffix(".exe")
            for w in re.findall(r"[\w./\\-]+", line)
        }
        receiver = (
            "shell" if words & SHELLS else "interpreter" if words & INTERPRETERS else ""
        )
        marked, end = [], 0
        for match in re.finditer(r"<<-?\s*(['\"]?)(\w+)\1", line):
            body = []
            while i < len(lines) and lines[i].strip() != match.group(2):
                body.append(lines[i])
                i += 1
            i += 1
            marked.append(line[end : match.end()])
            marked.append(f" $__HOOK_HEREDOC_{len(heredocs)}__")
            end = match.end()
            heredocs.append((receiver, "\n".join(body), not match.group(1)))
        kept.append("".join(marked) + line[end:])
    return "\n".join(kept)


def mark_substitutions(text: str, quotes: bool = True) -> tuple[str, list[str]]:
    """Replace each command substitution the shell runs with a marker word.

    ``$(...)`` and backquotes run unless they are inside single quotes or a
    comment. Each one becomes ``$__HOOK_SUBST_<n>__``, a variable that is never
    set, so a path built from it stays unknown.

    Parameters
    ----------
    text : str
        Shell command text.
    quotes : bool
        False for a heredoc body, where quotes are literal characters.

    Returns
    -------
    tuple[str, list[str]]
        The text with markers, and the commands inside each substitution.
    """
    out, found = [], []
    single = double = False
    i = 0
    while i < len(text):
        c = text[i]
        if single:
            single = c != "'"
            out.append(c)
            i += 1
        elif c == "\\":
            out.append(text[i : i + 2])
            i += 2
        elif quotes and c == "'" and not double:
            single = True
            out.append(c)
            i += 1
        elif quotes and c == '"':
            double = not double
            out.append(c)
            i += 1
        elif (
            quotes
            and c == "#"
            and not double
            and (i == 0 or text[i - 1] in " \t\n;&|()")
        ):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif text.startswith("$(", i) or c == "`":
            if c == "`":
                end = text.find("`", i + 1)
                end = len(text) if end < 0 else end
                found.append(text[i + 1 : end])
                i = end + 1
            else:
                depth, j = 1, i + 2
                while j < len(text) and depth:
                    depth += {"(": 1, ")": -1}.get(text[j], 0)
                    j += 1
                found.append(text[i + 2 : j - 1 if depth == 0 else j])
                i = j
            out.append(f"$__HOOK_SUBST_{len(found) - 1}__")
        else:
            out.append(c)
            i += 1
    return "".join(out), found


def split_operators(token: str) -> list[str]:
    """Split a run of punctuation characters into shell operators.

    Parameters
    ----------
    token : str
        Token made only of `PUNCTUATION` characters, such as ``");"``.

    Returns
    -------
    list[str]
        Operators such as ``")"`` and ``";"``.
    """
    operators = []
    while token:
        operator = next(o for o in OPERATORS if token.startswith(o))
        operators.append(operator)
        token = token[len(operator) :]
    return operators


def tokenize(text: str) -> list[str]:
    """Split shell text into words and operators (newline is an operator).

    Parameters
    ----------
    text : str
        Shell command text without heredoc bodies.

    Returns
    -------
    list[str]
        Tokens with quotes removed.

    Raises
    ------
    ValueError
        If a quote is not closed.
    """
    lexer = shlex.shlex(text, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    tokens = []
    for token in lexer:
        if token and all(c in PUNCTUATION for c in token):
            tokens.extend(split_operators(token))
        else:
            tokens.append(token)
    return tokens


def split_commands(tokens: list[str]) -> list[list[str] | str]:
    """Group tokens into simple commands and control operators, dropping redirections.

    Parameters
    ----------
    tokens : list[str]
        Tokens from `tokenize`.

    Returns
    -------
    list[list[str] | str]
        Simple commands (lists) and the operators between them (strings), in order.
    """
    items, current, skip = [], [], False
    for token in tokens:
        if skip:
            skip = False
            # A redirection target is not an argument, but its substitutions still run.
            current.extend(REDIRECT + m[0] for m in re.finditer(SUBST_MARKER, token))
            continue
        if token in OPERATORS:
            if "<" in token or ">" in token:
                if current and current[-1].isdigit():
                    current.pop()
                skip = True
                continue
            if current:
                items.append(current)
                current = []
            items.append(token)
            continue
        current.append(token)
    if current:
        items.append(current)
    return items


def to_native(path: str) -> str:
    """Convert a Git Bash path (`/c/...`, `~`) to a path Python can open.

    Parameters
    ----------
    path : str
        Path as written in the command.

    Returns
    -------
    str
        Native path.
    """
    match = re.match(r"^/([a-zA-Z])(/|$)(.*)", path)
    if match and os.name == "nt":
        return f"{match.group(1)}:/{match.group(3)}"
    return os.path.expanduser(path)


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


def check_target(target: str, cwd: str | None) -> None:
    """Deny when a recursive delete target is, or may be, a non-empty directory.

    Parameters
    ----------
    target : str
        Operand of `rm -r`, with quotes removed.
    cwd : str or None
        Working directory, or None when it is unknown.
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
                if next(entries, None) is not None:
                    deny(f"Cannot delete a non-empty directory ({word}). {HOW_TO}")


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


def check_rm(args: list[str], cwd: str | None) -> None:
    """Check every operand of a recursive `rm`.

    Parameters
    ----------
    args : list[str]
        Arguments after `rm`.
    cwd : str or None
        Working directory, or None when it is unknown.
    """
    if not is_recursive_rm(args):
        return
    options_done = False
    for arg in args:
        if not options_done and arg == "--":
            options_done = True
        elif options_done or not arg.startswith("-") or arg == "-":
            check_target(arg, cwd)


def resolve_dir(path: str, cwd: str | None) -> str | None:
    """Resolve the directory a `cd`-like change moves to.

    Parameters
    ----------
    path : str
        Directory as written in the command.
    cwd : str or None
        Working directory before the change, or None when it is unknown.

    Returns
    -------
    str or None
        The new working directory, or None when it is unknown or does not exist
        (a failed change leaves the directory as it was).
    """
    if path == "-" or "$" in path or "`" in path:
        return None
    target = to_native(path)
    if not os.path.isabs(target):
        if cwd is None:
            return None
        target = os.path.join(cwd, target)
    return os.path.normpath(target) if os.path.isdir(target) else None


def strip_prefix(command: list[str]) -> tuple[list[str], bool, str | None]:
    """Remove keywords, variable assignments and wrappers such as `sudo` and `timeout`.

    Parameters
    ----------
    command : list[str]
        Simple command.

    Returns
    -------
    tuple[list[str], bool, str or None]
        The command starting at the program that actually runs, whether a
        wrapper was removed, and the directory a wrapper runs it in
        (`env -C`, `sudo -D`), if any.
    """
    wrapped, chdir = False, None
    while command:
        name = os.path.basename(command[0]).lower()
        if command[0] in KEYWORDS or re.match(r"^\w+=", command[0]):
            command = command[1:]
            continue
        if name not in PREFIXES:
            break
        wrapped = True
        command = command[1:]
        takes_value = PREFIX_OPTIONS.get(name, set())
        while command and command[0].startswith("-") and command[0] != "-":
            option = command[0]
            command = command[1:]
            if option == "--":
                break
            value = None
            if option in takes_value:
                value, command = (command[0] if command else ""), command[1:]
            elif "=" in option:
                option, value = option.split("=", 1)
            if option in CHDIR_OPTIONS.get(name, set()):
                chdir = value or ""
        command = command[PREFIX_POSITIONALS.get(name, 0) :]
    return command, wrapped, chdir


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


def split_git(args: list[str]) -> tuple[str, list[str]]:
    """Skip git's global options and split off the subcommand.

    Parameters
    ----------
    args : list[str]
        Arguments after `git`.

    Returns
    -------
    tuple[str, list[str]]
        The subcommand (empty when there is none) and its arguments.
    """
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_VALUE_OPTIONS else 1
    if i >= len(args):
        return "", []
    return args[i], args[i + 1 :]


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


def check_command(command: list[str], cwd: str | None, found: Found) -> str | None:
    """Check one simple command.

    Parameters
    ----------
    command : list[str]
        Simple command.
    cwd : str or None
        Working directory before the command, or None when it is unknown.
    found : Found
        Command substitutions and heredocs replaced by markers in the text.

    Returns
    -------
    str or None
        Working directory after the command (changed by `cd`).
    """
    # The calling shell expands substitutions in this command's working directory.
    words, heredocs = [], []
    for word in command:
        heredoc = re.fullmatch(r"\$__HOOK_HEREDOC_(\d+)__", word)
        if heredoc:
            receiver, body, expands = found.heredocs[int(heredoc.group(1))]
            heredocs.append((receiver, body))
            if expands:
                for inner in mark_substitutions(body, quotes=False)[1]:
                    check_shell(inner, cwd, found.heredocs)
            continue
        for index in re.findall(SUBST_MARKER, word):
            check_shell(found.substitutions[int(index)], cwd, found.heredocs)
        if not word.startswith(REDIRECT):
            words.append(word)

    command, wrapped, chdir = strip_prefix(words)
    after = cwd
    if chdir is not None:
        cwd = resolve_dir(chdir, cwd)
    # The program reading a heredoc runs where a wrapper (`env -C`) moved it.
    for receiver, body in heredocs:
        if receiver == "shell":
            check_shell(body, cwd, found.heredocs)
        elif receiver == "interpreter":
            scan_raw(body)
    if not command:
        return after
    name = os.path.basename(command[0]).lower().removesuffix(".exe")
    args = command[1:]

    if name == "cd":
        return os.path.expanduser("~") if not args else resolve_dir(args[0], after)

    if wrapped and name != "rm":
        # The wrapper's arguments were not understood; check any rm it may run.
        for i, arg in enumerate(args):
            if os.path.basename(arg) == "rm":
                check_rm(args[i + 1 :], cwd)
    if name == "rm":
        check_rm(args, cwd)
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

    if name in SHELLS:
        for i, arg in enumerate(args[:-1]):
            if arg == "-c":
                check_shell(args[i + 1], cwd, found.heredocs)
    if name in INTERPRETERS:
        scan_raw(" ".join(args))
        if name in ("pwsh", "powershell"):
            for arg in args:
                if " " in arg:
                    check_shell(arg, cwd, found.heredocs)
    return after


def check_shell(
    text: str, cwd: str | None, heredocs: list[tuple[str, str, bool]]
) -> None:
    """Check a whole shell command line.

    Parameters
    ----------
    text : str
        Command text as given to the Bash tool.
    cwd : str or None
        Working directory, or None when it is unknown.
    heredocs : list[tuple[str, str, bool]]
        Heredocs taken out so far in this hook call (see `split_heredocs`),
        shared by every nested check so that heredoc markers stay valid.
    """
    stripped = split_heredocs(text, heredocs)
    marked, substitutions = mark_substitutions(stripped)
    found = Found(substitutions, heredocs)
    try:
        tokens = tokenize(marked)
    except ValueError:
        if re.search(r"\brm\s[^\n;|&]*(-[a-zA-Z]*[rR]|--recursive)", stripped):
            deny(
                "Stopped because the command could not be parsed"
                f" and it contains a recursive rm. {HOW_TO}"
            )
        scan_raw(stripped)
        check_command(re.findall(r"\$__HOOK_\w+", marked), cwd, found)
        return
    items = split_commands(tokens)
    # Every directory the shell may be in; a cd that may not run keeps the old ones.
    cwds: list[str | None] = [cwd]
    saved: list[list[str | None]] = []
    depth = 0
    for i, item in enumerate(items):
        if item == "(":
            saved.append(cwds)
        elif item == ")":
            if saved:
                cwds = saved.pop()
        elif isinstance(item, list):
            if item[0] in BLOCK_OPENERS:
                depth += 1
            elif item[0] in BLOCK_CLOSERS:
                depth = max(depth - 1, 0)
            after_cd = [check_command(item, c, found) for c in cwds]
            before = items[i - 1] if i else ""
            after = items[i + 1] if i + 1 < len(items) else ""
            if before in SUBSHELL_OPERATORS or after in SUBSHELL_OPERATORS:
                continue  # Pipelines and background jobs run in a subshell.
            if depth or before in ("&&", "||") or after == "||":
                after_cd = cwds + after_cd
            cwds = list(dict.fromkeys(after_cd))


def main() -> None:
    """Read the hook input from stdin and print a deny decision when needed."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Other tools (Codex's apply_patch) may carry text in tool_input.command too.
    if "tool_name" in data and data["tool_name"] != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        check_shell(command, data.get("cwd") or os.getcwd(), [])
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
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    json.dump({"hookSpecificOutput": decision}, sys.stdout, ensure_ascii=True)


if __name__ == "__main__":
    main()
