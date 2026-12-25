#!/usr/bin/env python3
"""Start one Orca worker and judge the result from the detailed receipt.

Runs `<orca> orchestration worker-start <args> --json --full` once and
classifies the receipt by its `state` / `stage` / `turnStart` fields, never by
worker-start's exit code (with --full it exits 1 for anything but ready):

  ready       state "ready" with a dispatch ID and `launch.effective`.
  unobserved  state "outcome_unknown" whose turn start was not yet observed:
              the task was typed in; record the dispatch and end the turn.
  failed      state "failed" or any other "outcome_unknown": do not rerun.
  invalid     no JSON, an error envelope, or a field the decision needs is
              missing or malformed: treat it as a failed start; do not rerun.
              For an error envelope, its `error.code` / `error.message` and
              each of `error.data.nextSteps` are printed as `error:` /
              `next:` lines.

A ready start whose `launch.effective` model or effort differs from the
requested `--model` / `--effort` is reported as `launch-mismatch`.

Output: `start: <class>` followed by the fields the Coordinator records
(`dispatch`, `worktree`, `task`, `run`, `effective`, `failed-stage`, `error`,
`next`, `next-command`), and, for failed, invalid, and mismatch only, a last
line `guide: <path>`: the absolute path (with `/`) of the reference to follow
before doing anything else about the start. `worktree` is the `id` of the
receipt's first `effects` entry of kind `worktree` (`<repoId>::<absolute path>`,
for `--worktree id:<id>`), printed in every class whose receipt has one.
Exit status: 0 ready, 1 failed, 2 invalid, 3 unobserved, 4 ready with a
launch mismatch.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from orca_command import run_stdout

TIMEOUT_SECONDS = 900
EXIT = {"ready": 0, "failed": 1, "invalid": 2, "unobserved": 3, "mismatch": 4}
OWN_FLAGS = ("--json", "--full")
GUIDE = Path(__file__).resolve().parent.parent / "references" / "start-failures.md"
GUIDED = ("failed", "invalid", "mismatch")
NO_RECEIPT = "error: worker-start returned no detailed receipt"


def option(args: list[str], name: str) -> str | None:
    """Return the value of `name` in a worker-start argument list."""
    for i, arg in enumerate(args):
        if arg == name and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return None


def error_lines(envelope: object) -> list[str]:
    """Return the `error:` and `next:` lines for an Orca error envelope."""
    error = envelope.get("error") if isinstance(envelope, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if not isinstance(code, str) or not code:
        return [NO_RECEIPT]
    message = error.get("message")
    lines = [f"error: {code}: {message}" if isinstance(message, str) and message
             and message != code else f"error: {code}"]
    data = error.get("data")
    steps = data.get("nextSteps") if isinstance(data, dict) else None
    if isinstance(steps, list):
        lines.extend(f"next: {step}" for step in steps if isinstance(step, str) and step)
    return lines


def worktree_id(result: dict) -> str | None:
    """Return the id of the receipt's first worktree effect, if any."""
    effects = result.get("effects")
    for effect in effects if isinstance(effects, list) else []:
        if (isinstance(effect, dict) and effect.get("kind") == "worktree"
                and isinstance(effect.get("id"), str) and effect["id"]):
            return effect["id"]
    return None


def classify(out: str, requested: dict[str, str | None]) -> tuple[str, list[str]]:
    """Return (class, output lines) for a worker-start --json --full receipt."""
    try:
        envelope = json.loads(out)
    except ValueError:
        return "invalid", [NO_RECEIPT]
    if not isinstance(envelope, dict) or "result" not in envelope:
        return "invalid", error_lines(envelope)
    result = envelope["result"]
    if not isinstance(result, dict):
        return "invalid", ["error: worker-start receipt has no result object"]
    state, dispatch = result.get("state"), result.get("dispatchId")
    if not isinstance(state, str) or not isinstance(dispatch, str) or not dispatch:
        return "invalid", ["error: receipt is missing state or dispatchId"]
    lines = [f"dispatch: {dispatch}"]
    worktree = worktree_id(result)
    if worktree:
        lines.append(f"worktree: {worktree}")
    for key, label in (("taskId", "task"), ("runId", "run")):
        if isinstance(result.get(key), str):
            lines.append(f"{label}: {result[key]}")
    if state == "ready":
        effective = (result.get("launch") or {}).get("effective") if isinstance(
            result.get("launch"), dict) else None
        if not isinstance(effective, dict):
            return "invalid", [*lines, "error: ready receipt is missing launch.effective"]
        lines.append("effective: " + " ".join(
            f"{key}={effective.get(key)}" for key in ("agent", "model", "effort")))
        mismatched = [key for key, value in requested.items()
                      if value is not None and effective.get(key) != value]
        if mismatched:
            return "mismatch", [*lines, f"launch-mismatch: {','.join(mismatched)}"]
        return "ready", lines
    if state == "outcome_unknown" and (result.get("turnStart") == "unobserved"
                                       or result.get("stage") == "turn_start_unobserved"):
        return "unobserved", lines
    if state not in ("failed", "outcome_unknown"):
        return "invalid", [*lines, f"error: unknown state {state!r}"]
    lines.append(f"state: {state}")
    lines.append(f"failed-stage: {result.get('failedStage') or 'unknown'}")
    if result.get("lastError"):
        lines.append(f"error: {result['lastError']}")
    for key in ("recovery", "next"):
        if isinstance(result.get(key), str) and result[key]:
            lines.append(f"next: {result[key]}")
    for command in result.get("nextCommands") or []:
        lines.append(f"next-command: {command}")
    return "failed", lines


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--orca", required=True, help="absolute Orca executable path")
    parser.add_argument("args", nargs=argparse.REMAINDER,
                        help="worker-start arguments after `--`")
    opts = parser.parse_args(argv)
    args = opts.args[1:] if opts.args[:1] == ["--"] else opts.args
    if not args or any(arg in OWN_FLAGS for arg in args):
        parser.error("pass worker-start arguments after `--`, without --json or --full")
    requested = {"agent": option(args, "--agent"), "model": option(args, "--model"),
                 "effort": option(args, "--effort")}
    _, out = run_stdout([opts.orca, "orchestration", "worker-start", *args, "--json", "--full"],
                        TIMEOUT_SECONDS)
    kind, lines = classify(out, requested)
    print(f"start: {kind}")
    for line in lines:
        print(line)
    if kind in GUIDED:
        print(f"guide: {GUIDE.as_posix()}")
    return EXIT[kind]


if __name__ == "__main__":
    sys.exit(main())
