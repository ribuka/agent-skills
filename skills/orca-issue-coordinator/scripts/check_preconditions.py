#!/usr/bin/env python3
"""Check the preconditions for running orca-issue-coordinator.

Checks:
  1. The Coordinator's surface, which ORCA Orchestration identifies it by:
     - `chat`: `<orca> status --json` names a `caller.orcaSessionId`, and
       `<orca> agent show <id> --json` reports a `chat` open in exactly one
       local place, running `claude` or `codex`, with a worktree. A chat worker
       (whose ORCA_TERMINAL_HANDLE is a `structworker_` handle) is a chat too.
       A chat also needs `<orca> agent send --help` to exit 0 with a Usage line
       naming `agent send <id> <text>`: timed wake-ups reach the chat with it.
     - `terminal`: not a chat, and ORCA_TERMINAL_HANDLE is set.
     Anything else fails, including an `agent show` that cannot be read or a
     `chat` that fails one of the conditions above. On success it prints
     `coordinator-surface: <chat|terminal>` and `coordinator-id: <id>`, where
     `<id>` is the `orca_session_id:` ID of the chat or the terminal handle.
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

With `--identity`, only check 1 runs (it still needs the Orca runtime to be
reachable) and only the `coordinator-surface:` and `coordinator-id:` lines are
printed: a resumed Coordinator compares them with its checkpoint.

Exit status: 0 when every check passes, 1 when any check fails. On failure the
Coordinator must stop and report to the user; it must not work around it.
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


def chat_failure(orca: str, session: str) -> tuple[bool, str | None]:
    """Return (is a chat, failure message) for the caller session from `agent show`."""
    code, stdout, stderr = run_split([orca, "agent", "show", session, "--json"])
    if code != 0:
        return False, (f"`{orca} agent show {session} --json` failed (exit {code}): "
                       f"{join_output(stdout, stderr)}")
    try:
        reply = json.loads(stdout)
        result = reply["result"]
        kind = result["kind"]
        places = result["places"]
    except (ValueError, KeyError, TypeError):
        return False, f"`{orca} agent show {session} --json` returned unexpected output"
    if reply.get("ok") is not True:
        return False, f"`{orca} agent show {session} --json` did not return ok"
    if kind != "chat":
        return False, None
    if not isinstance(places, list) or len(places) != 1 or not isinstance(places[0], dict):
        count = len(places) if isinstance(places, list) else "no"
        return True, f"the chat {session} is open in {count} places, not exactly one"
    place = places[0]
    if place.get("hostId") != "local":
        return True, f"the chat {session} runs on host `{place.get('hostId')}`, not `local`"
    agent = place.get("agent")
    if agent not in CHAT_AGENTS:
        return True, f"the chat {session} runs agent `{agent}`, not claude or codex"
    worktree = place.get("worktreeId")
    if not isinstance(worktree, str) or not worktree.strip():
        return True, f"the chat {session} has no worktreeId"
    code, stdout, stderr = run_split([orca, "agent", "send", "--help"])
    if code != 0 or not any(line.strip().startswith("Usage:") and "agent send <id> <text>" in line
                            for line in stdout.splitlines()):
        return True, (f"`{orca} agent send --help` (exit {code}) does not offer "
                      "`agent send <id> <text>`, which timed wake-ups of a chat Coordinator "
                      "need; ask the user to update Orca")
    return True, None


def check_surface(orca: str, session: str | None) -> tuple[tuple[str, str] | None, str | None]:
    """Return ((surface, coordinator ID), None) or (None, failure message)."""
    if session is not None:
        is_chat, failure = chat_failure(orca, session)
        if failure:
            return None, failure
        if is_chat:
            return ("chat", session), None
    handle = os.environ.get("ORCA_TERMINAL_HANDLE", "").strip()
    if handle:
        return ("terminal", handle), None
    caller = f"the caller {session} is not a chat" if session else (
        f"`{orca} status --json` names no caller.orcaSessionId")
    return None, (f"not running inside an Orca terminal (ORCA_TERMINAL_HANDLE is not set) or a "
                  f"local Orca chat ({caller}); start this skill from an Orca terminal or chat")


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
    parser.add_argument("--identity", action="store_true",
                        help="check and print only the Coordinator's surface and ID")
    args = parser.parse_args(argv)
    orca, orca_failure = resolve_orca(args.orca)
    session = None
    if orca_failure is None:
        orca_failure, session = check_orca_runtime(orca)
    surface, surface_failure = (None, None) if orca_failure else check_surface(orca, session)
    if args.identity:
        failures = [msg for msg in (orca_failure, surface_failure) if msg]
    else:
        checkout, checkout_failure = check_skill_checkout()
        failures = [msg for msg in (surface_failure, orca_failure, check_gh_auth(),
                                    checkout_failure) if msg]
    if not failures:
        if not args.identity:
            print("preconditions: ok")
            print(f"skill-checkout: {checkout}")
            print(f"orca-executable: {orca}")
        print(f"coordinator-surface: {surface[0]}")
        print(f"coordinator-id: {surface[1]}")
        return 0
    for msg in failures:
        print(f"STOP: {msg}")
    print("Stop and report this to the user. Do not work around it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
