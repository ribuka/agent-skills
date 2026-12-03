#!/usr/bin/env python3
"""Check the preconditions for running orca-issue-coordinator.

Checks:
  1. This process runs inside an Orca terminal (ORCA_TERMINAL_HANDLE is set),
     so ORCA Orchestration can identify the Coordinator as the sender. Its value
     is printed as `coordinator-terminal:` on success.
  2. The Orca executable the Coordinator selected (`--orca`, a name or a path)
     resolves to an absolute path, its runtime is reachable
     (`<orca> status --json`), and it advertises
     `orchestration.worker-auto-release.v1`. Only that candidate is tried;
     a failure never falls back to another executable.
  3. GitHub CLI authentication works (`gh auth status`).
  4. The git checkout this skill is installed from (the symlink source) is on
     branch `main` and matches `origin/main`: it is neither behind it nor
     carrying commits that are not on it, and its skills have no uncommitted
     changes, so the Coordinator and its workers run the latest skills. A
     detached HEAD may be the pin of another Coordinator Run that is still
     running, or a pin an ended Run left behind; the failure shows when HEAD
     was detached (from the HEAD reflog, when available), says to wait for a
     running Run to finish, and gives the `local_main.py finish` command that
     restores it only for when the user confirms that no such Run is running.

When check 1 is the only failure and the caller is a local Orca chat
(`<orca> status --json` names its `caller.orcaSessionId`, and
`<orca> agent show <id> --json` reports exactly one local `chat` place of a
`claude` or `codex` agent with a worktree), the script asks for a handoff to an
Orca terminal instead of stopping and prints `preconditions: handoff`,
`orca-executable:`, `chat-session:`, `chat-agent:`, and `chat-worktree:`.

Exit status: 0 when every check passes, 2 with `preconditions: handoff` when
the Coordinator must hand off to an Orca terminal before creating a Run, 1 when
any check fails. On failure the Coordinator must stop and report to the user;
it must not work around it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TIMEOUT_SECONDS = 60
AUTO_RELEASE_CAPABILITY = "orchestration.worker-auto-release.v1"
CHAT_AGENTS = ("claude", "codex")
# Resolving follows the ~/.agents/skills symlink to the real checkout.
SKILL_DIR = Path(__file__).resolve().parents[1]
# An explicit refspec updates origin/main whatever remote.origin.fetch says.
MAIN_REFSPEC = "+refs/heads/main:refs/remotes/origin/main"
# `git reflog --format=%gd --date=iso` prints the selector as HEAD@{<time>}.
REFLOG_TIME = re.compile(r"HEAD@\{(.+)\}")


def run_split(cmd: list[str]) -> tuple[int, str, str]:
    """Run a command and return its exit code, stdout, and stderr (failure reasons in stderr)."""
    exe = shutil.which(cmd[0])
    if exe is None:
        return 127, "", f"{cmd[0]}: command not found"
    try:
        proc = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return 124, "", f"{' '.join(cmd)}: timed out after {TIMEOUT_SECONDS}s"
    return proc.returncode, proc.stdout, proc.stderr


def join_output(stdout: str, stderr: str) -> str:
    """Join the non-empty stripped stdout and stderr with a newline."""
    return "\n".join(part for part in (stdout.strip(), stderr.strip()) if part)


def run(cmd: list[str]) -> tuple[int, str]:
    """Run a command and return its exit code and combined output."""
    code, stdout, stderr = run_split(cmd)
    return code, join_output(stdout, stderr)


def check_orca_terminal() -> str | None:
    if os.environ.get("ORCA_TERMINAL_HANDLE", "").strip():
        return None
    return ("not running inside an Orca terminal (ORCA_TERMINAL_HANDLE is not set); "
            "start this skill from an Orca terminal")


def resolve_orca(selected: str) -> tuple[str | None, str | None]:
    """Return (absolute executable path, failure message) for the selected Orca CLI."""
    found = shutil.which(selected)
    if found is None:
        return None, (f"the selected Orca executable `{selected}` cannot be resolved; "
                      "do not fall back to another executable")
    return os.path.abspath(found), None


def check_orca_runtime(orca: str) -> tuple[str | None, str | None]:
    """Return (failure message, caller.orcaSessionId or None) from `<orca> status --json`."""
    # Parse stdout only: an Orca terminal may inherit a stale crashpad pipe, so stderr can
    # carry an Electron warning even when the command succeeds.
    code, stdout, stderr = run_split([orca, "status", "--json"])
    if code != 0:
        return f"`{orca} status --json` failed (exit {code}): {join_output(stdout, stderr)}", None
    try:
        result = json.loads(stdout)["result"]
        runtime = result["runtime"]
        reachable = bool(runtime["reachable"])
        capabilities = runtime.get("capabilities", [])
    except (ValueError, KeyError, TypeError, AttributeError):
        message = f"`{orca} status --json` returned unexpected output: {stdout.strip()[:200]}"
        if stderr.strip():
            message += f"; stderr: {stderr.strip()[:200]}"
        return message, None
    caller = result.get("caller")
    session = caller.get("orcaSessionId") if isinstance(caller, dict) else None
    session = session.strip() if isinstance(session, str) and session.strip() else None
    if not reachable:
        return f"the Orca runtime is not reachable (`{orca} status --json`)", session
    if not isinstance(capabilities, list) or AUTO_RELEASE_CAPABILITY not in capabilities:
        return (f"the Orca runtime does not advertise {AUTO_RELEASE_CAPABILITY}; "
                "ask the user to update Orca"), session
    return None, session


def check_chat_caller(orca: str, session: str | None) -> tuple[dict[str, str] | None, str]:
    """Return (handoff fields, "") for a local Orca chat caller, or (None, reason)."""
    if session is None:
        return None, f"`{orca} status --json` names no caller.orcaSessionId"
    code, stdout, stderr = run_split([orca, "agent", "show", session, "--json"])
    if code != 0:
        return None, (f"`{orca} agent show {session} --json` failed (exit {code}): "
                      f"{join_output(stdout, stderr)}")
    try:
        reply = json.loads(stdout)
        result = reply["result"]
        kind = result["kind"]
        places = result["places"]
    except (ValueError, KeyError, TypeError):
        return None, f"`{orca} agent show {session} --json` returned unexpected output"
    if reply.get("ok") is not True:
        return None, f"`{orca} agent show {session} --json` did not return ok"
    if kind != "chat":
        return None, f"the caller {session} is a `{kind}`, not a chat"
    if not isinstance(places, list) or len(places) != 1 or not isinstance(places[0], dict):
        count = len(places) if isinstance(places, list) else "no"
        return None, f"the chat {session} is open in {count} places, not exactly one"
    place = places[0]
    if place.get("hostId") != "local":
        return None, f"the chat {session} runs on host `{place.get('hostId')}`, not `local`"
    agent = place.get("agent")
    if agent not in CHAT_AGENTS:
        return None, f"the chat {session} runs agent `{agent}`, not claude or codex"
    worktree = place.get("worktreeId")
    if not isinstance(worktree, str) or not worktree.strip():
        return None, f"the chat {session} has no worktreeId"
    return {"chat-session": session, "chat-agent": agent,
            "chat-worktree": worktree.strip()}, ""


def check_gh_auth() -> str | None:
    code, out = run(["gh", "auth", "status"])
    if code != 0:
        return f"`gh auth status` failed (exit {code}): {out}"
    return None


def check_checkout_branch(checkout: str) -> str | None:
    """Return a failure message unless the skill checkout's HEAD is on branch main."""
    code, out = run(["git", "-C", checkout, "symbolic-ref", "-q", "--short", "HEAD"])
    if code == 0:
        branch = out.splitlines()[-1].strip() if out else ""
        if branch == "main":
            return None
        return (f"the skill checkout {checkout} is on branch `{branch}`, not `main`; "
                "ask the user to switch it to `main`")
    if code != 1:
        return (f"`git symbolic-ref HEAD` failed in the skill checkout {checkout} "
                f"(exit {code}): {out}")
    code, out = run(["git", "-C", checkout, "rev-parse", "HEAD"])
    if code != 0:
        return f"`git rev-parse HEAD` failed in the skill checkout {checkout} (exit {code}): {out}"
    sha = out.splitlines()[-1].strip()
    since = detached_since(checkout)
    since_text = f" (detached since {since})" if since else ""
    return (f"the skill checkout {checkout} is detached at {sha}{since_text}. Another "
            "Coordinator Run may have pinned it and still be running, or a Run that has ended "
            "may have left it pinned. If a Coordinator Run that uses this skill checkout is "
            "still running, wait for it to finish and run this skill again. Only after the user "
            "confirms that no such Run is running, ask the user to restore it with "
            "`uv run --no-project ~/.agents/skills/orca-issue-coordinator/scripts/local_main.py "
            f"finish --frozen {sha} --repo {checkout}`")


def detached_since(checkout: str) -> str | None:
    """Return the time of the latest HEAD reflog entry, or None when it cannot be read."""
    # %gd with --date=iso gives the reflog entry's time; %cd would be the commit's date.
    code, out = run(["git", "-C", checkout, "reflog", "-1", "--format=%gd", "--date=iso", "HEAD"])
    if code != 0:
        return None
    match = REFLOG_TIME.fullmatch(out.strip())
    return match.group(1) if match else None


def check_skill_checkout() -> tuple[str | None, str | None]:
    """Return (checkout path, failure message) for the skill's source checkout."""
    code, out = run(["git", "-C", str(SKILL_DIR), "rev-parse", "--show-toplevel"])
    if code != 0:
        return None, f"{SKILL_DIR} is not inside a git checkout (exit {code}): {out}"
    checkout = out.splitlines()[-1].strip()
    branch_failure = check_checkout_branch(checkout)
    if branch_failure:
        return checkout, branch_failure
    code, out = run(["git", "-C", checkout, "fetch", "--quiet", "origin", MAIN_REFSPEC])
    if code != 0:
        return checkout, (f"`git fetch origin main` failed in the skill checkout {checkout} "
                          f"(exit {code}): {out}")
    code, out = run(["git", "-C", checkout, "rev-list", "--left-right", "--count",
                     "HEAD...origin/main"])
    counts = out.split()
    if code != 0 or len(counts) != 2 or not all(n.isdigit() for n in counts):
        return checkout, (f"cannot compare the skill checkout {checkout} with origin/main "
                          f"(exit {code}): {out}")
    ahead, behind = (int(n) for n in counts)
    code, out = run(["git", "-C", checkout, "status", "--porcelain", "--",
                     str(SKILL_DIR.parent)])
    if code != 0:
        return checkout, (f"`git status` failed in the skill checkout {checkout} "
                          f"(exit {code}): {out}")
    problems = []
    if out:
        problems.append("has uncommitted changes under its skills")
    if behind:
        problems.append(f"is {behind} commit(s) behind origin/main")
    if ahead:
        problems.append(f"has {ahead} commit(s) not on origin/main")
    if problems:
        return checkout, (f"the skill checkout {checkout} {' and '.join(problems)}, so the run "
                          "would use stale skills; ask the user to sync it with origin/main")
    return checkout, None


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--orca", required=True,
                        help="the Orca executable selected for this session (name or path)")
    args = parser.parse_args(argv)
    checkout, checkout_failure = check_skill_checkout()
    orca, orca_failure = resolve_orca(args.orca)
    session = None
    if orca_failure is None:
        orca_failure, session = check_orca_runtime(orca)
    terminal_failure = check_orca_terminal()
    others = [msg for msg in (orca_failure, check_gh_auth(), checkout_failure) if msg]
    if terminal_failure and not others:
        handoff, reason = check_chat_caller(orca, session)
        if handoff is not None:
            print("preconditions: handoff")
            print(f"orca-executable: {orca}")
            for key, value in handoff.items():
                print(f"{key}: {value}")
            return 2
        terminal_failure += f" (not handed off to a terminal: {reason})"
    failures = [msg for msg in (terminal_failure, *others) if msg]
    if not failures:
        print("preconditions: ok")
        print(f"skill-checkout: {checkout}")
        print(f"orca-executable: {orca}")
        print(f"coordinator-terminal: {os.environ['ORCA_TERMINAL_HANDLE'].strip()}")
        return 0
    for msg in failures:
        print(f"STOP: {msg}")
    print("Stop and report this to the user. Do not work around it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
