"""Shell command parsing shared by the PreToolUse hooks in this repository.

A hook subclasses `Checks` and passes it to `check_shell`, which walks a command
line the way a shell would run it: separators, wrappers such as `env` and
`timeout`, `cd`, command substitutions, `bash -c`, and heredocs. The methods of
`Checks` raise `DeniedError` (through `deny`) to stop the command.

This is the only module the hooks share. A hook finds it from its own resolved
path, so it also works when the hook is started through a junction.
"""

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
# Long options of sudo that take a value, understood only with `Checks.exact`.
SUDO_LONG_OPTIONS = {
    "--user",
    "--group",
    "--close-from",
    "--chdir",
    "--host",
    "--prompt",
    "--role",
    "--type",
    "--command-timeout",
    "--other-user",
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


class DeniedError(Exception):
    """The command must not run. The message is the reason shown to the agent."""


class Found(NamedTuple):
    """Command substitutions and heredocs taken out of a command line."""

    substitutions: list[str]
    heredocs: list[tuple[str, str, bool]]


class Checks:
    """What a hook checks while `check_shell` walks a command line.

    Attributes
    ----------
    exact : bool
        True to read line continuations, `#` inside a word, `X+=value`, `bash -lc`,
        and the options of wrappers (clustered, abbreviated, sudo's long ones) as
        the programs do. False keeps the decisions that
        block-destructive-commands made before the parser was shared.
    subshells : bool
        True when a pipeline and `(...)` cannot change the directory of the
        commands after them, as in Bash. False in PowerShell.
    """

    exact = False
    subshells = True

    def rewrite(self, text: str) -> str:
        """Change a command line before it is read by the rules of Bash.

        Called once for each text, also a nested one such as the body of a
        ``$(...)``, which stays unchanged in the text around it.

        Parameters
        ----------
        text : str
            Command text without heredoc bodies.

        Returns
        -------
        str
            Text to read instead.
        """
        return text

    def move(
        self, name: str, args: list[str], cwd: str | None
    ) -> tuple[bool, str | None]:
        """Tell whether a command changes the working directory, and to where.

        Parameters
        ----------
        name : str
            Program name, as for `command`.
        args : list[str]
            Arguments after the program.
        cwd : str or None
            Working directory, or None when it is unknown.

        Returns
        -------
        tuple[bool, str or None]
            Whether it does, and the new working directory (None when unknown).
        """
        if name != "cd":
            return False, cwd
        return True, resolve_dir(args[0], cwd) if args else os.path.expanduser("~")

    def prefix(self, words: list[str]) -> None:
        """Check the words before a program, also when no program follows.

        Parameters
        ----------
        words : list[str]
            Keywords, variable assignments, and wrappers with their options.
        """

    def command(
        self, name: str, args: list[str], cwd: str | None, wrapped: bool
    ) -> None:
        """Check one simple command, except those that `move` handles.

        Parameters
        ----------
        name : str
            Program name in lower case, without directory and `.exe`.
        args : list[str]
            Arguments after the program.
        cwd : str or None
            Working directory, or None when it is unknown.
        wrapped : bool
            True when a wrapper such as `sudo` was removed. Its options may not
            have been understood, so the real program may be among `args`.
        """

    def code(self, text: str) -> None:
        """Check code passed to an interpreter.

        Parameters
        ----------
        text : str
            Code given as an argument or a heredoc body.
        """

    def unparsed(self, text: str) -> None:
        """Check a command line that could not be split into words.

        Parameters
        ----------
        text : str
            Command text without heredoc bodies.
        """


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


def print_denial(reason: str) -> None:
    """Print the hook's deny decision.

    Parameters
    ----------
    reason : str
        Reason shown to the agent.
    """
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    json.dump({"hookSpecificOutput": decision}, sys.stdout, ensure_ascii=True)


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


def parenthesis_end(text: str, start: int) -> tuple[int, bool]:
    """Find the end of a parenthesized part, counting parentheses only.

    Parameters
    ----------
    text : str
        Shell command text.
    start : int
        Index of the opening parenthesis.

    Returns
    -------
    tuple[int, bool]
        Index after the closing parenthesis, or the end of the text when it is
        not closed, and whether it is closed.
    """
    depth, i = 1, start + 1
    while i < len(text) and depth:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
    return i, depth == 0


def mark_substitutions(
    text: str, quotes: bool = True, exact: bool = False
) -> tuple[str, list[str]]:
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
    exact : bool
        See `Checks`.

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
            if not (exact and text.startswith("\\\n", i)):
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
            and (
                (not out or out[-1][-1] in " \t\n;&|()")
                if exact
                else (i == 0 or text[i - 1] in " \t\n;&|()")
            )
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
                end, closed = parenthesis_end(text, i + 1)
                found.append(text[i + 2 : end - 1 if closed else end])
                i = end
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


def tokenize(text: str, exact: bool = False) -> list[str]:
    """Split shell text into words and operators (newline is an operator).

    Parameters
    ----------
    text : str
        Shell command text without heredoc bodies.
    exact : bool
        See `Checks`.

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
    if exact:
        # Comments are already removed; any `#` left belongs to a word.
        lexer.commenters = ""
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


def split_option(
    option: str, takes_value: set[str], optional: str = ""
) -> tuple[str, str | None, bool]:
    """Read one option word the way getopt does.

    Parameters
    ----------
    option : str
        Word such as ``-rn``, ``-n1``, ``--max-args=1`` or ``--max-args``.
    takes_value : set[str]
        Options that take a value, such as ``-n`` and ``--max-args``.
    optional : str
        Letters of short options whose value is optional, and so always attached.

    Returns
    -------
    tuple[str, str or None, bool]
        The option (the one with a value in a cluster), the value attached to
        it, and whether the next word is its value.
    """
    if option.startswith("--"):
        name, has_value, value = option.partition("=")
        # A long option may be abbreviated.
        full = [o for o in takes_value if o.startswith(name)]
        name = name if name in takes_value or len(full) != 1 else full[0]
        return name, value if has_value else None, bool(full) and not has_value
    for i, letter in enumerate(option[1:], 2):
        if letter in optional:
            break
        if "-" + letter in takes_value:
            return "-" + letter, option[i:] or None, i == len(option)
    return option, None, False


def strip_prefix(
    command: list[str], exact: bool = False
) -> tuple[list[str], bool, str | None]:
    """Remove keywords, variable assignments and wrappers such as `sudo` and `timeout`.

    Parameters
    ----------
    command : list[str]
        Simple command.
    exact : bool
        See `Checks`.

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
        if command[0] in KEYWORDS or re.match(
            r"^\w+\+?=" if exact else r"^\w+=", command[0]
        ):
            command = command[1:]
            continue
        if name not in PREFIXES:
            break
        wrapped = True
        command = command[1:]
        takes_value = PREFIX_OPTIONS.get(name, set())
        if exact and name == "sudo":
            takes_value = takes_value | SUDO_LONG_OPTIONS
        # `env -` empties the environment, like `env -i`.
        while command and command[0].startswith("-") and (exact or command[0] != "-"):
            option = command[0]
            command = command[1:]
            if option == "--":
                break
            value = None
            if exact:
                option, value, takes_next = split_option(option, takes_value)
                if takes_next:
                    value, command = (command[0] if command else ""), command[1:]
            elif option in takes_value:
                value, command = (command[0] if command else ""), command[1:]
            elif "=" in option:
                option, value = option.split("=", 1)
            if option in CHDIR_OPTIONS.get(name, set()):
                chdir = value or ""
        command = command[PREFIX_POSITIONALS.get(name, 0) :]
    return command, wrapped, chdir


def shell_script(args: list[str]) -> list[str]:
    """Find the command string a shell runs.

    Parameters
    ----------
    args : list[str]
        Arguments after `bash`, `sh` and the like.

    Returns
    -------
    list[str]
        The string given with `-c` (also in a cluster such as ``-lc``), or an
        empty list. The words after it are only its positional parameters.
    """
    runs_string = False
    i = 0
    while i < len(args) and len(args[i]) > 1 and args[i][0] in "-+":
        option = args[i]
        i += 1
        if option == "--":
            break
        if option in ("--rcfile", "--init-file"):
            i += 1
        elif not option.startswith("--"):
            runs_string |= option[0] == "-" and "c" in option
            # Each -o or -O takes the name of a shell option.
            i += option.lower().count("o")
    return args[i : i + 1] if runs_string else []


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


def check_command(
    command: list[str], cwd: str | None, found: Found, checks: Checks
) -> str | None:
    """Check one simple command.

    Parameters
    ----------
    command : list[str]
        Simple command.
    cwd : str or None
        Working directory before the command, or None when it is unknown.
    found : Found
        Command substitutions and heredocs replaced by markers in the text.
    checks : Checks
        Checks of the calling hook.

    Returns
    -------
    str or None
        Working directory after the command (see `Checks.move`).
    """
    # The calling shell expands substitutions in this command's working directory.
    words, heredocs = [], []
    for word in command:
        heredoc = re.fullmatch(r"\$__HOOK_HEREDOC_(\d+)__", word)
        if heredoc:
            receiver, body, expands = found.heredocs[int(heredoc.group(1))]
            heredocs.append((receiver, body))
            if expands:
                for inner in mark_substitutions(body, False, checks.exact)[1]:
                    check_shell(inner, cwd, found.heredocs, checks)
            continue
        for index in re.findall(SUBST_MARKER, word):
            if checks.exact and int(index) >= len(found.substitutions):
                continue  # From the text around a `bash -c`, and checked with it.
            check_shell(
                found.substitutions[int(index)], cwd, found.heredocs, checks
            )
        if not word.startswith(REDIRECT):
            words.append(word)

    command, wrapped, chdir = strip_prefix(words, checks.exact)
    checks.prefix(words[: len(words) - len(command)])
    after = cwd
    if chdir is not None:
        cwd = resolve_dir(chdir, cwd)
    # The program reading a heredoc runs where a wrapper (`env -C`) moved it.
    for receiver, body in heredocs:
        if receiver == "shell":
            check_shell(body, cwd, found.heredocs, checks)
        elif receiver == "interpreter":
            checks.code(body)
    if not command:
        return after
    name = os.path.basename(command[0]).lower().removesuffix(".exe")
    args = command[1:]

    moves, directory = checks.move(name, args, after)
    if moves:
        return directory

    checks.command(name, args, cwd, wrapped)

    if name in SHELLS:
        if checks.exact:
            scripts = shell_script(args)
        else:
            scripts = [args[i + 1] for i, arg in enumerate(args[:-1]) if arg == "-c"]
        for script in scripts:
            check_shell(script, cwd, found.heredocs, checks)
    if name in INTERPRETERS:
        checks.code(" ".join(args))
        if name in ("pwsh", "powershell"):
            for arg in args:
                if " " in arg:
                    check_shell(arg, cwd, found.heredocs, checks)
    return after


def check_shell(
    text: str,
    cwd: str | None,
    heredocs: list[tuple[str, str, bool]],
    checks: Checks,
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
    checks : Checks
        Checks of the calling hook.
    """
    stripped = checks.rewrite(split_heredocs(text, heredocs))
    marked, substitutions = mark_substitutions(stripped, exact=checks.exact)
    found = Found(substitutions, heredocs)
    try:
        tokens = tokenize(marked, checks.exact)
    except ValueError:
        checks.unparsed(stripped)
        check_command(re.findall(r"\$__HOOK_\w+", marked), cwd, found, checks)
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
                inside, cwds = cwds, saved.pop()
                if not checks.subshells:
                    cwds = list(dict.fromkeys(cwds + inside))
        elif isinstance(item, list):
            if item[0] in BLOCK_OPENERS:
                depth += 1
            elif item[0] in BLOCK_CLOSERS:
                depth = max(depth - 1, 0)
            after_cd = [check_command(item, c, found, checks) for c in cwds]
            before = items[i - 1] if i else ""
            after = items[i + 1] if i + 1 < len(items) else ""
            piped = before in SUBSHELL_OPERATORS or after in SUBSHELL_OPERATORS
            if piped and checks.subshells:
                continue  # Pipelines and background jobs run in a subshell.
            if piped or depth or before in ("&&", "||") or after == "||":
                after_cd = cwds + after_cd
            cwds = list(dict.fromkeys(after_cd))
