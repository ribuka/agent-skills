"""PreToolUse hook for shell commands: block bringing in pull requests from other people's repositories.

Anyone can open a pull request on a public repository from a fork. Once an agent
checks it out here, running its tests runs a stranger's code on this PC. This hook
allows a pull request only when its branch is in a repository owned by one of
`ALLOW_OWNER` in `config.conf`. It checks:

- `gh pr checkout` (`gh pr co`, `gh co`).
- `git fetch` and `git pull` of `pull/<number>/head` or `pull/<number>/merge`.

It asks GitHub (`gh pr view`, read-only) who owns that repository, and denies the
command when it cannot tell: no pull request is named, `refs/pull/*` is fetched
or configured as a whole, the query fails or takes too long, or the settings are
invalid. Commands that bring in no pull request never cause a query.

The purpose is to stop an agent's oversight, not a deliberate bypass: cloning a
fork's URL, commands inside script files, and the like are not checked.

Reads the hook input (JSON) from stdin and prints a deny decision, or nothing.
Input whose `tool_name` is present and is not `Bash` is not checked.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple, NoReturn

# resolve() follows the junction the hook is installed through.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "_shared"))

import shell_commands  # noqa: E402
from shell_commands import (  # noqa: E402
    Checks,
    DeniedError,
    deny,
    print_denial,
    resolve_dir,
    split_git,
    split_option,
    strip_prefix,
    to_native,
)

CONFIG = Path(__file__).resolve().parent / "config.conf"
LOCAL_CONFIG_NAME = "config.local.conf"
OWNER_KEY = "ALLOW_OWNER"
# All queries of one hook call together. Shorter than the timeout the hook is
# registered with, because a hook the agent times out does not block the command.
QUERY_SECONDS = 20
GITHUB_HOSTS = {"github.com", "www.github.com", "ssh.github.com"}
# Options of `gh pr checkout` that take a value.
GH_VALUE_OPTIONS = {"-R", "--repo", "-b", "--branch", "--worktree"}
# Options of `git fetch` and `git pull` that take a separate value.
FETCH_VALUE_OPTIONS = {
    "--depth",
    "--deepen",
    "--shallow-since",
    "--shallow-exclude",
    "--jobs",
    "--negotiation-tip",
    "--refmap",
    "--server-option",
    "--upload-pack",
    "--strategy",
    "--strategy-option",
    "-j",
    "-o",
    "-s",
    "-X",
}
# Options of xargs that take a separate value.
XARGS_VALUE_OPTIONS = {
    "-a",
    "-d",
    "-E",
    "-I",
    "-L",
    "-n",
    "-P",
    "-s",
    "--arg-file",
    "--delimiter",
    "--max-args",
    "--max-chars",
    "--max-procs",
    "--process-slot-var",
}
# Stands for the text xargs puts in place of its replacement string.
XARGS_INPUT = "$XARGS_INPUT"
# Changes to the environment that make git or gh read another repository than the
# hook's query does: a variable set or unset, or an emptied environment.
ENVIRONMENT_CHANGE = re.compile(
    r"(?<![\w${])(?:GH_REPO|GH_HOST|GIT_DIR|GIT_COMMON_DIR|GIT_CONFIG\w*)\b"
    r"|(?<![\w${])(?:HOME|XDG_CONFIG_HOME)="
    r"|\benv\s[^\n;|&]*?(?<=\s)(?:-(?=\s)|-[a-zA-Z]*i|--i[a-z-]*)"
    r"|\benv\s[^\n;|&]*?(?:-[a-zA-Z]*u|--u[a-z]*)[\s=]*(?:HOME|XDG_CONFIG_HOME)\b"
)
# Settings that decide which repository git and gh read from.
REPOSITORY_SETTINGS = ("url.", "remote.", "include")
PULL_REF = re.compile(r"(?:refs/)?pull/(\d+)/(?:head|merge)")
# Refs that tell whether a wildcard also matches pull requests.
SAMPLE_REFS = ("refs/pull/1/head", "refs/pull/1/merge")
ADVICE = (
    " To read a pull request, use `gh pr diff <number>`, and do not apply the diff"
    " locally. Leave running its code to GitHub CI."
    " Do not bring it in another way. If it must run on this PC, ask the user to"
    " check it out in their own terminal."
)


class ConfigError(Exception):
    """config.conf or config.local.conf is missing or invalid."""


class QueryError(Exception):
    """A command that asks git or GitHub gave no usable answer."""


class GhCheckout(NamedTuple):
    """Arguments of a `gh pr checkout` command."""

    selectors: list[str]
    repo: str | None
    asks_help: bool


def stop(reason: str) -> NoReturn:
    """Deny the command, telling how to read the pull request instead.

    Parameters
    ----------
    reason : str
        Why the command is denied.
    """
    deny(reason + ADVICE)


def read_config_file(path: Path) -> list[str]:
    """Read the owners one settings file allows.

    Parameters
    ----------
    path : Path
        Settings file.

    Returns
    -------
    list[str]
        Values of `ALLOW_OWNER`, in lower case.

    Raises
    ------
    ConfigError
        If the file cannot be read or has an invalid line.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path}: cannot read: {error}") from None
    owners = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = (part.strip() for part in line.partition("="))
        where = f"{path}: line {number}"
        if not separator:
            raise ConfigError(f"{where}: expected KEY=VALUE")
        if key != OWNER_KEY:
            raise ConfigError(f"{where}: unknown key: {key}")
        if not value:
            raise ConfigError(f"{where}: empty value for {key}")
        owners.append(value.lower())
    return owners


def load_owners(path: Path) -> list[str]:
    """Read the allowed owners; the local file replaces the shared list.

    Parameters
    ----------
    path : Path
        The shared `config.conf`.

    Returns
    -------
    list[str]
        Allowed owners, in lower case.

    Raises
    ------
    ConfigError
        If a file is invalid or no owner is set.
    """
    owners = read_config_file(path)
    local = path.with_name(LOCAL_CONFIG_NAME)
    if local.exists() or local.is_symlink():
        owners = read_config_file(local) or owners
    if not owners:
        raise ConfigError(f"{path}: missing key: {OWNER_KEY}")
    return owners


def parse_gh_checkout(args: list[str]) -> GhCheckout | None:
    """Read the arguments of `gh` when they check out a pull request.

    Parameters
    ----------
    args : list[str]
        Arguments after `gh`.

    Returns
    -------
    GhCheckout or None
        None when the command is not `gh pr checkout`, `gh pr co` or `gh co`.
    """
    words: list[str] = []
    repo, asks_help = None, False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg == "--":
            words.extend(args[i:])
            break
        if arg.startswith("--"):
            option, has_value, value = arg.partition("=")
        elif arg.startswith("-") and len(arg) > 1:
            # A cluster such as -fR owner/repo: flags, then one option with a value.
            letters = arg[1:]
            flags = re.match(r"[^Rb]*", letters).group()
            asks_help |= "h" in flags
            option = "-" + letters[len(flags) : len(flags) + 1]
            value = letters[len(flags) + 1 :].removeprefix("=")
            has_value = value
        else:
            words.append(arg)
            continue
        asks_help |= option == "--help"
        if option in GH_VALUE_OPTIONS and not has_value:
            value = args[i] if i < len(args) else ""
            i += 1
        if option in ("-R", "--repo"):
            repo = value
    if words[:1] == ["co"]:
        return GhCheckout(words[1:], repo, asks_help)
    if words[:1] == ["pr"] and words[1:2] in (["checkout"], ["co"]):
        return GhCheckout(words[2:], repo, asks_help)
    return None


def parse_fetch(args: list[str]) -> list[str]:
    """Drop the options of `git fetch` or `git pull`.

    Parameters
    ----------
    args : list[str]
        Arguments after the subcommand.

    Returns
    -------
    list[str]
        The repository (when given), then the refspecs.
    """
    words = []
    i = 0
    while i < len(args):
        if args[i] == "--":
            return words + args[i + 1 :]
        if args[i].startswith("-"):
            i += 2 if split_option(args[i], FETCH_VALUE_OPTIONS)[2] else 1
            continue
        words.append(args[i])
        i += 1
    return words


def pull_request_of(refspec: str) -> str | None:
    """Find the pull request a refspec brings in.

    Parameters
    ----------
    refspec : str
        Refspec such as ``+refs/pull/12/head:pr-12``.

    Returns
    -------
    str or None
        The number, an empty string when it is a pull request that cannot be
        told, or None when no pull request is brought in.
    """
    source = refspec.removeprefix("+").split(":", 1)[0]
    match = PULL_REF.fullmatch(source)
    if match:
        return match.group(1)
    if source.startswith(("pull/", "refs/pull/")):
        return ""
    if "*" in source:
        head, tail = source.split("*", 1)
        if any(ref.startswith(head) and ref.endswith(tail) for ref in SAMPLE_REFS):
            return ""
    return None


def github_repo(url: str) -> str | None:
    """Read the repository from a github.com URL.

    Parameters
    ----------
    url : str
        URL of a git remote (https, ssh, or ``git@github.com:owner/repo``).

    Returns
    -------
    str or None
        ``github.com/owner/repo``, or None for anything else.
    """
    match = re.fullmatch(
        r"(?:(?:https?|ssh|git)://(?:[^@/]+@)?([^/:@]+)(?::\d+)?/|(?:[^@/:]+@)?([^/:@]+):/?)"
        r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?",
        url,
        re.ASCII,
    )
    if not match or (match[1] or match[2]).lower() not in GITHUB_HOSTS:
        return None
    return f"github.com/{match[3]}/{match[4]}"


class PullRequestChecks(Checks):
    """Deny commands that bring in a pull request from a repository not allowed.

    Parameters
    ----------
    text : str
        The whole command text.
    """

    exact = True

    def __init__(self, text: str) -> None:
        self.text = text
        self.deadline = time.monotonic() + QUERY_SECONDS
        self.owners: list[str] | None = None
        self.checked: set[tuple[str, str | None, str | None]] = set()
        # An earlier command on this line changes what a query would answer.
        self.settings_change = False

    def command(
        self, name: str, args: list[str], cwd: str | None, wrapped: bool
    ) -> None:
        """Check one simple command."""
        if name == "gh":
            self.check_gh(args, cwd)
        elif name == "git":
            self.check_git(args, cwd)
        elif name == "xargs":
            self.check_xargs(args, cwd)
        elif name in ("pushd", "popd"):
            # The parser follows only cd.
            self.settings_change = True

    def unparsed(self, text: str) -> None:
        """Check a command line that could not be split into words."""
        if may_bring_in(text):
            stop(
                "Stopped because the command could not be parsed and it may bring"
                " in a pull request. Split the command and run it again."
            )

    def check_xargs(self, args: list[str], cwd: str | None) -> None:
        """Check the program `xargs` runs.

        Parameters
        ----------
        args : list[str]
            Arguments after `xargs`.
        cwd : str or None
            Working directory, or None when it is unknown.
        """
        i, replaced = 0, ""
        while i < len(args) and args[i].startswith("-"):
            word = args[i]
            i += 1
            if word == "--":
                break
            option, value, takes_next = split_option(word, XARGS_VALUE_OPTIONS)
            if takes_next:
                value = args[i] if i < len(args) else ""
                i += 1
            if option == "-I":
                replaced = value or ""
            elif option.startswith("--rep"):
                replaced = word.partition("=")[2] or "{}"
            elif re.match(r"-[a-zA-Z0]*i", option):
                replaced = option.split("i", 1)[1] or "{}"
        words = args[i:]
        if replaced:
            # What xargs puts there is unknown, like a variable's value.
            words = [word.replace(replaced, XARGS_INPUT) for word in words]
        command, _, chdir = strip_prefix(words, self.exact)
        if chdir is not None:
            cwd = resolve_dir(chdir, cwd)
        if not command:
            return
        name = os.path.basename(command[0]).lower().removesuffix(".exe")
        if name == "gh":
            checkout = parse_gh_checkout(command[1:])
            if checkout and not checkout.asks_help:
                stop(
                    "xargs hides which pull request gh checks out,"
                    " so it is not allowed."
                )
        elif name in shell_commands.SHELLS:
            for option, script in zip(command[1:], command[2:]):
                if option == "-c":
                    shell_commands.check_shell(script, cwd, [], self)
        else:
            self.command(name, command[1:], cwd, False)

    def check_gh(self, args: list[str], cwd: str | None) -> None:
        """Check a `gh` command.

        Parameters
        ----------
        args : list[str]
            Arguments after `gh`.
        cwd : str or None
            Working directory, or None when it is unknown.
        """
        if args[:2] == ["repo", "set-default"]:
            self.settings_change = True
        checkout = parse_gh_checkout(args)
        if checkout is None or checkout.asks_help:
            return
        if not checkout.selectors:
            stop(
                "gh pr checkout without a pull request cannot be checked,"
                " so it is not allowed. Pass the pull request number."
            )
        self.require_same_environment()
        for selector in checkout.selectors:
            self.check_pull_request(selector, checkout.repo, cwd)

    def check_git(self, args: list[str], cwd: str | None) -> None:
        """Check a `git` command.

        Parameters
        ----------
        args : list[str]
            Arguments after `git`.
        cwd : str or None
            Working directory, or None when it is unknown.
        """
        subcommand, rest = split_git(args)
        options = args[: len(args) - len(rest) - 1] if subcommand else args
        if any("refs/pull/" in option for option in options):
            stop("git -c with refs/pull/ brings in every pull request.")
        if subcommand == "config" and any("refs/pull/" in arg for arg in rest):
            words = [arg for arg in rest if not arg.startswith("-")]
            reads = words[:1] in (["get"], ["unset"], ["list"]) or any(
                arg.startswith(("--get", "--unset", "--list")) or arg == "-l"
                for arg in rest
            )
            if not reads:
                stop(
                    "Setting refs/pull/ in the git config makes a later git fetch"
                    " bring in every pull request."
                )
        if subcommand in ("config", "remote") and changes_repository(subcommand, rest):
            self.settings_change = True
        if subcommand not in ("fetch", "pull"):
            return
        words = parse_fetch(rest)
        for refspec in words:
            number = pull_request_of(refspec)
            if number is None:
                continue
            if not number:
                stop(
                    f"Cannot tell which pull requests this brings in ({refspec})."
                    " Write one pull request number literally."
                )
            self.require_same_environment()
            repo = self.remote_repo(words[0], options, cwd)
            self.check_pull_request(number, repo, None)

    def remote_repo(self, remote: str, options: list[str], cwd: str | None) -> str:
        """Find the GitHub repository `git fetch` reads from.

        Parameters
        ----------
        remote : str
            Remote name or URL given to `git fetch`.
        options : list[str]
            Options between `git` and the subcommand.
        cwd : str or None
            Working directory, or None when it is unknown.

        Returns
        -------
        str
            ``github.com/owner/repo``.
        """
        # The options that decide the URL, passed on so that git resolves the same one.
        same = []
        i = 0
        while i < len(options):
            option, has_value, value = options[i].partition("=")
            i += 1
            if option in shell_commands.GIT_VALUE_OPTIONS and not has_value:
                value = options[i] if i < len(options) else ""
                i += 1
            if option == "-C":
                cwd = resolve_dir(value, cwd)
            elif option == "--git-dir":
                same += ["--git-dir", to_native(value)]
            elif option == "-c":
                same += ["-c", value]
            elif option == "--config-env":
                stop("git --config-env hides the settings. Remove it.")
        for word in (remote, *same):
            if "$" in word or "`" in word:
                stop(f"Cannot check the remote ({word}). Write it literally.")
        # Even a URL needs the directory: its git config may rewrite the URL.
        if cwd is None:
            stop(
                "The working directory is unknown, so the repository of the"
                " pull request cannot be checked. Run cd alone first."
            )
        self.require_settled()
        try:
            url = self.query(
                ["git", *same, "ls-remote", "--get-url", "--", remote], cwd
            ).strip()
        except QueryError as error:
            stop(f"Cannot find the URL of the remote {remote} ({error}).")
        repo = github_repo(url)
        if repo is None:
            stop(f"The remote {remote} is not a repository on github.com.")
        return repo

    def require_same_environment(self) -> None:
        """Deny when the command changes variables that choose the repository."""
        change = ENVIRONMENT_CHANGE.search(self.text)
        if change:
            stop(
                f"This command changes the environment ({change.group()}), which can"
                " change the repository the pull request is read from. Remove the"
                " change, and pass -R OWNER/REPO to gh if needed."
            )

    def require_settled(self) -> None:
        """Deny when an earlier command on this line changes the repository settings."""
        if self.settings_change:
            stop(
                "An earlier command here changes which repository is read, so the"
                " pull request cannot be checked yet. Run that command alone first."
            )

    def check_pull_request(
        self, selector: str, repo: str | None, cwd: str | None
    ) -> None:
        """Deny unless the pull request's branch is in an allowed owner's repository.

        Parameters
        ----------
        selector : str
            Number, URL, or branch of the pull request.
        repo : str or None
            Repository given with `-R`, or None for the one in `cwd`.
        cwd : str or None
            Working directory, or None when it is unknown.
        """
        for word in (selector, repo or ""):
            if "$" in word or "`" in word:
                stop(f"Cannot check the pull request ({word}). Write it literally.")
            # gh may be a .cmd shim, where characters such as & run a command.
            if word and not re.fullmatch(r"[\w./:#@+][\w./:#@+-]*", word, re.ASCII):
                stop(f"Cannot check the pull request ({word}): unexpected characters.")
        if repo or re.match(r"https?://", selector):
            cwd = None
        elif cwd is None:
            stop(
                "The working directory is unknown, so the pull request cannot be"
                " checked. Pass -R OWNER/REPO."
            )
        else:
            self.require_settled()
        target = (selector, repo, cwd)
        if target in self.checked:
            return
        label = f"{selector} of {repo}" if repo else selector
        if self.owners is None:
            try:
                self.owners = load_owners(CONFIG)
            except ConfigError as error:
                stop(
                    "The settings of block-fork-pr-checkout are invalid, so no pull"
                    f" request can be allowed ({error}). Report it to the user."
                )
        command = ["gh", "pr", "view", selector, "--json", "headRepositoryOwner"]
        if repo:
            command += ["-R", repo]
        try:
            output = self.query(command, cwd)
            owner = (json.loads(output)["headRepositoryOwner"] or {}).get("login")
        except QueryError as error:
            stop(
                f"Cannot confirm on GitHub whose repository the pull request {label}"
                f" comes from ({error}). If it is in another repository, pass"
                " -R OWNER/REPO."
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            stop(f"GitHub gave an unreadable answer about the pull request {label}.")
        if not owner:
            stop(
                f"The repository the pull request {label} comes from no longer exists,"
                " so its owner is unknown."
            )
        if owner.lower() not in self.owners:
            stop(
                f"The pull request {label} comes from a repository of {owner}, not of"
                f" {' or '.join(self.owners)}, so its code must not be brought to"
                " this PC."
            )
        self.checked.add(target)

    def query(self, command: list[str], cwd: str | None) -> str:
        """Run a read-only command within the time left for this hook call.

        Parameters
        ----------
        command : list[str]
            Program name and arguments.
        cwd : str or None
            Working directory, or None for the current one.

        Returns
        -------
        str
            Standard output.

        Raises
        ------
        QueryError
            If the program is missing, fails, or takes too long.
        """
        name = command[0]
        program = shutil.which(name)
        if not program:
            raise QueryError(f"{name} not found")
        # cmd.exe, which runs a shim, would interpret characters such as & and %.
        if program.lower().endswith((".cmd", ".bat")):
            for word in command[1:]:
                if re.search(r"[^\w./\\:#@+=, ~-]", word):
                    raise QueryError(f"cannot pass this safely to {program}: {word}")
        # Files, not pipes: after a timeout, a child the shim started may keep a pipe
        # open, and reading it would wait past the deadline.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                process = subprocess.Popen(
                    [program, *command[1:]],
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                )
            except OSError as error:
                raise QueryError(f"{name} did not start: {error}") from None
            try:
                code = process.wait(max(self.deadline - time.monotonic(), 0))
            except subprocess.TimeoutExpired:
                process.kill()
                raise QueryError(
                    f"{name} did not answer within {QUERY_SECONDS} seconds"
                ) from None
            out.seek(0)
            err.seek(0)
            if code != 0:
                message = " ".join(err.read().decode("utf-8", "replace").split())
                raise QueryError(f"{name} failed: {message[:300] or f'exit {code}'}")
            return out.read().decode("utf-8", "replace")


def changes_repository(subcommand: str, args: list[str]) -> bool:
    """Tell whether `git config` or `git remote` changes which repository is read.

    Parameters
    ----------
    subcommand : str
        ``"config"`` or ``"remote"``.
    args : list[str]
        Arguments after the subcommand.

    Returns
    -------
    bool
        True for a change of a remote or of a setting that affects its URL.
    """
    words = [arg for arg in args if not arg.startswith("-")]
    if subcommand == "remote":
        return words[:1] in (["add"], ["set-url"], ["rename"], ["remove"], ["rm"])
    reads = words[:1] in (["get"], ["list"]) or any(
        arg.startswith(("--get", "--list")) or arg == "-l" for arg in args
    )
    return not reads and any(
        word.lower().startswith(REPOSITORY_SETTINGS) for word in words
    )


def may_bring_in(text: str) -> bool:
    """Tell whether text that was not parsed may bring in a pull request.

    Parameters
    ----------
    text : str
        Command text.

    Returns
    -------
    bool
        True when it names a checkout by `gh`, or `git` together with ``pull/``.
    """
    text = text.replace("\\\n", " ")
    return bool(
        re.search(r"\bgh\b[^\n;|&]*\b(checkout|co)\b", text, re.IGNORECASE)
        or (re.search(r"\bgit\b", text, re.IGNORECASE) and "pull/" in text)
    )


def check_shell(text: str, cwd: str | None) -> None:
    """Check a whole shell command line.

    Parameters
    ----------
    text : str
        Command text as given to the Bash tool.
    cwd : str or None
        Working directory, or None when it is unknown.
    """
    shell_commands.check_shell(text, cwd, [], PullRequestChecks(text))


def main() -> None:
    """Read the hook input from stdin and print a deny decision when needed."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Other tools (Codex's apply_patch) may carry text in tool_input.command too.
    if "tool_name" in data and data["tool_name"] != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        check_shell(command, data.get("cwd") or None)
    except DeniedError as e:
        print_denial(str(e))
    except Exception as e:  # noqa: BLE001 - fail closed only for commands that may bring in a pull request
        if may_bring_in(command):
            print_denial(
                f"Stopped because the hook failed ({type(e).__name__}: {e})."
                " Split the command and run it again. If it is still blocked, report"
                " it as a bug in block-fork-pr-checkout." + ADVICE
            )


if __name__ == "__main__":
    main()
