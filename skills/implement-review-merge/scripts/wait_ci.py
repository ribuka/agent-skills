"""Wait for CI on the expected head of a pull request, or judge it once.

Reads GitHub only through the REST API (`gh api`): the head of the pull request,
then the check runs and the commit statuses of that commit, together "checks".
CI passed only when the head is the expected one, it has at least one check, and
every check succeeded.

Without --once, it checks every POLL_INTERVAL_SECONDS. The head and its first
check have CI_REGISTRATION_TIMEOUT_SECONDS to appear, and the whole run ends
after CI_TIMEOUT_SECONDS. With --once, it checks one time and never waits.

Output (stdout) and exit codes:
  0  ci: passed <sha> (<n> checks)
  1  error: <reason>            invalid arguments or settings, or gh failed
  2  ci: timeout after <s>s: no checks registered on <sha>
     ci: timeout after <s>s: <k> of <n> checks not finished on <sha>
  3  ci: failed <sha> (<k> of <n> checks), then for each failed check
     failed: <name> (<conclusion or state>) <url>
  4  ci: head changed: expected <sha>, now <sha>
  8  ci: pending <sha> (<k> of <n> checks not finished)     only with --once
     ci: pending <sha> (no checks registered)               only with --once
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple, NoReturn

from config import read_config

SKILL_DIR = Path(__file__).resolve().parents[1]
POLL_INTERVAL_SECONDS = 10
GH_TIMEOUT_SECONDS = 60
MAX_FAILED_POLLS = 3
PASSED_CONCLUSIONS = {"success", "neutral", "skipped"}

EXIT_PASSED = 0
EXIT_ERROR = 1
EXIT_TIMEOUT = 2
EXIT_FAILED = 3
EXIT_HEAD_CHANGED = 4
EXIT_PENDING = 8


class PollError(Exception):
    """One look at GitHub failed, or its response had an unexpected shape."""


class Checks(NamedTuple):
    """The head of the pull request and, when it is the expected one, its checks."""

    head: str
    total: int = 0
    pending: int = 0
    failed: tuple[str, ...] = ()


def gh_get(gh: str, endpoint: str, deadline: float, *, pages: bool = False) -> object:
    """Read a REST endpoint of the current repository; with pages, a list of all its pages.

    No `--jq`: `gh` may be a `.cmd` shim, and cmd.exe breaks arguments with `|` or `&`.
    """
    options = ["--paginate", "--slurp", "-f", "per_page=100"] if pages else []
    command = [gh, "api", "--method", "GET", *options, f"repos/{{owner}}/{{repo}}/{endpoint}"]
    timeout = min(GH_TIMEOUT_SECONDS, deadline - time.monotonic())
    if timeout <= 0:
        raise PollError(f"gh api {endpoint}: no time left")
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PollError(f"gh api {endpoint}: no response after {timeout:.0f}s") from None
    except OSError as error:
        raise PollError(f"gh api {endpoint}: {error}") from None
    if result.returncode:
        detail = " ".join((result.stderr.strip() or result.stdout.strip()).split())
        raise PollError(f"gh api {endpoint} failed (exit {result.returncode}): {detail}")
    try:
        return json.loads(result.stdout)
    except ValueError as error:
        raise PollError(f"gh api {endpoint}: invalid JSON: {error}") from None


def list_items(pages: object, key: str) -> list[dict]:
    """Join the lists under key of every page. Anything but lists is an error, never "no checks"."""
    if not isinstance(pages, list) or not pages:
        raise TypeError("no pages")
    items: list[dict] = []
    for page in pages:
        if not isinstance(page[key], list):
            raise TypeError(f"{key} is not a list")
        items += page[key]
    return items


def read_checks(gh: str, pr: int, head: str, deadline: float) -> Checks:
    """Look at GitHub once. The checks are read only when the head is the expected one."""
    try:
        current = gh_get(gh, f"pulls/{pr}", deadline)["head"]["sha"]
        if not isinstance(current, str):
            raise TypeError("head.sha is not a string")
        if current != head:
            return Checks(current)
        states: list[str] = []
        failed: list[str] = []
        runs = gh_get(gh, f"commits/{head}/check-runs", deadline, pages=True)
        for run in list_items(runs, "check_runs"):
            if run["status"] != "completed":
                states.append("pending")
            elif run["conclusion"] in PASSED_CONCLUSIONS:
                states.append("passed")
            else:
                states.append("failed")
                failed.append(f"{run['name']} ({run['conclusion']}) {run['details_url'] or 'no URL'}")
        # The combined `state` is no use: it is `pending` when there is no status at all.
        statuses = gh_get(gh, f"commits/{head}/status", deadline, pages=True)
        for status in list_items(statuses, "statuses"):
            if status["state"] == "pending":
                states.append("pending")
            elif status["state"] == "success":
                states.append("passed")
            else:
                states.append("failed")
                failed.append(f"{status['context']} ({status['state']}) "
                              f"{status['target_url'] or 'no URL'}")
    except (KeyError, TypeError) as error:
        raise PollError(f"unexpected gh response: {type(error).__name__}: {error}") from None
    return Checks(current, len(states), states.count("pending"), tuple(failed))


def report_failed(checks: Checks) -> int:
    """Print the failed checks and return the exit code."""
    print(f"ci: failed {checks.head} ({len(checks.failed)} of {checks.total} checks)")
    for line in checks.failed:
        print(f"failed: {line}")
    return EXIT_FAILED


def report_passed(checks: Checks) -> int:
    """Print that every check passed and return the exit code."""
    print(f"ci: passed {checks.head} ({checks.total} checks)")
    return EXIT_PASSED


def report_head_changed(head: str, current: str) -> int:
    """Print the unexpected head and return the exit code."""
    print(f"ci: head changed: expected {head}, now {current}")
    return EXIT_HEAD_CHANGED


def judge_once(gh: str, pr: int, head: str) -> int:
    """Judge the checks as they are now, without waiting or trying again."""
    # One GH_TIMEOUT_SECONDS for each of the three calls.
    checks = read_checks(gh, pr, head, time.monotonic() + 3 * GH_TIMEOUT_SECONDS)
    if checks.head != head:
        return report_head_changed(head, checks.head)
    if checks.failed:
        return report_failed(checks)
    if not checks.total:
        print(f"ci: pending {head} (no checks registered)")
        return EXIT_PENDING
    if checks.pending:
        print(f"ci: pending {head} ({checks.pending} of {checks.total} checks not finished)")
        return EXIT_PENDING
    return report_passed(checks)


def wait(gh: str, pr: int, head: str, registration_timeout: int, timeout: int) -> int:
    """Check every POLL_INTERVAL_SECONDS until CI finished or a deadline passed.

    The registration deadline applies until a check is seen, and the overall one
    after that. Nothing that arrives at or after the deadline that applied when
    the look started is used.
    """
    start = time.monotonic()
    deadline = start + timeout
    registration_deadline = min(start + registration_timeout, deadline)
    limit = registration_deadline
    head_seen = False
    failed_polls = 0
    checks: Checks | None = None
    while time.monotonic() < limit:
        try:
            look = read_checks(gh, pr, head, limit)
        except PollError:
            failed_polls += 1
            if failed_polls == MAX_FAILED_POLLS and time.monotonic() < limit:
                raise
        else:
            if time.monotonic() >= limit:
                break
            checks = look
            failed_polls = 0
            if checks.head == head:
                head_seen = True
                if checks.total and not checks.pending:
                    return report_failed(checks) if checks.failed else report_passed(checks)
            elif head_seen:
                return report_head_changed(head, checks.head)
            limit = deadline if checks.total else registration_deadline
        time.sleep(max(0, min(POLL_INTERVAL_SECONDS, limit - time.monotonic())))

    if checks is not None and checks.head != head:
        return report_head_changed(head, checks.head)
    elapsed = f"ci: timeout after {limit - start:.0f}s: "
    if checks is not None and checks.total:
        print(f"{elapsed}{checks.pending} of {checks.total} checks not finished on {head}")
    else:
        print(f"{elapsed}no checks registered on {head}")
    return EXIT_TIMEOUT


class ArgumentError(Exception):
    """An invalid command line, reported as `error: <reason>` with exit 1."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ArgumentError(message)


def parse_args(argv: list[str] | None) -> tuple[int, str, bool]:
    """Return the validated PR number, the head SHA in lowercase, and whether to check once."""
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pr", required=True, type=int, help="pull request number")
    parser.add_argument("--head", required=True, help="full SHA the pull request must be at")
    parser.add_argument("--once", action="store_true", help="judge the checks as they are now")
    args = parser.parse_args(argv)
    if args.pr < 1:
        raise ArgumentError("--pr must be a positive integer")
    if len(args.head) != 40 or any(c not in "0123456789abcdefABCDEF" for c in args.head):
        raise ArgumentError("--head must be a full 40-character hex SHA")
    return args.pr, args.head.lower(), args.once


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        pr, head, once = parse_args(argv)
        config = read_config(SKILL_DIR)
        gh = shutil.which("gh")
        if gh is None:
            raise PollError("gh: command not found")
        if once:
            return judge_once(gh, pr, head)
        return wait(gh, pr, head, config["CI_REGISTRATION_TIMEOUT_SECONDS"],
                    config["CI_TIMEOUT_SECONDS"])
    except (ArgumentError, PollError, OSError, ValueError) as error:
        print(f"error: {error}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
