#!/usr/bin/env python3
"""Hand an orca-issue-coordinator invocation off from an Orca chat to an Orca terminal.

Run only after `check_preconditions.py` exits 2 with `preconditions: handoff`,
before any Run exists. It starts the same agent as a terminal in the chat's
workspace with `<orca> agent launch --surface terminal --focus`, passing the
user's invocation as the prompt and the chat's model and effort:

  - `--model` / `--effort` when given (the agent's own model ID for Claude, or
    the values the user chose).
  - Claude without `--effort`: the `CLAUDE_EFFORT` environment variable, which
    Claude Code sets to the effort of the current turn; no effort when empty.
  - Codex without `--model`: `thread/read` of `CODEX_THREAD_ID` through the
    Codex app-server (`result.thread.model` / `reasoningEffort`).

Output and exit status:
  0  `handoff: launched`, `terminal:`, `model:`, `effort:`, `model-source:`,
     and `prompt: confirmed|unconfirmed` lines.
  1  `error: <reason>`; nothing was launched, or the launch failed.
  3  `need-model: <reason>`; the model is unknown and nothing was launched.
     Ask the user for the model and effort and rerun with `--model`,
     `--effort`, and `--model-source user`.

A lost launch reply is retried once with `--retry-launch <operationId>` when
the error names the operation; the prompt is never sent again.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

APP_SERVER_TIMEOUT_SECONDS = 60
LAUNCH_TIMEOUT_SECONDS = 180
UNCONFIRMED_PROMPT_OUTCOMES = ("unconfirmed", "failed", "skipped")


class NeedModel(Exception):
    """The model to launch with cannot be determined."""


def run_launch(cmd: list[str]) -> tuple[int, str, str]:
    """Run `orca agent launch` and return its exit code, stdout, and stderr."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=LAUNCH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {LAUNCH_TIMEOUT_SECONDS}s"
    return proc.returncode, proc.stdout, proc.stderr


def read_codex_thread(thread_id: str) -> dict[str, Any]:
    """Return the `thread` object of `thread/read` from a Codex app-server."""
    codex = shutil.which("codex")
    if codex is None:
        raise NeedModel("codex: command not found")
    try:
        proc = subprocess.Popen([codex, "app-server"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                encoding="utf-8", errors="replace")
    except OSError as exc:
        raise NeedModel(f"cannot start the Codex app-server: {exc}") from exc
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.monotonic() + APP_SERVER_TIMEOUT_SECONDS
    try:
        send(proc, {"id": 1, "method": "initialize",
                    "params": {"clientInfo": {"name": "orca-issue-coordinator",
                                              "version": "1"}}})
        reply(lines, 1, deadline)
        send(proc, {"method": "initialized"})
        send(proc, {"id": 2, "method": "thread/read", "params": {"threadId": thread_id}})
        result = reply(lines, 2, deadline)
    finally:
        stop(proc)
    thread = result.get("thread") if isinstance(result, dict) else None
    if not isinstance(thread, dict):
        raise NeedModel("thread/read returned no thread")
    return thread


def stop(proc: subprocess.Popen) -> None:
    """Close the app-server's input so it exits (and its children with it), then kill it."""
    try:
        proc.stdin.close()
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        proc.kill()


def send(proc: subprocess.Popen, message: dict[str, Any]) -> None:
    """Write one JSON-RPC message to the app-server."""
    try:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
    except OSError as exc:
        raise NeedModel(f"the Codex app-server closed its input: {exc}") from exc


def reply(lines: queue.Queue[str | None], request_id: int, deadline: float) -> Any:
    """Return the result of the JSON-RPC reply to `request_id`."""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NeedModel(f"the Codex app-server did not reply within "
                            f"{APP_SERVER_TIMEOUT_SECONDS}s")
        try:
            line = lines.get(timeout=remaining)
        except queue.Empty:
            continue
        if line is None:
            raise NeedModel("the Codex app-server exited before replying")
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or message.get("id") != request_id:
            continue
        if "error" in message:
            raise NeedModel(f"the Codex app-server returned an error: "
                            f"{json.dumps(message['error'])[:200]}")
        return message.get("result")


def resolve_model(args: argparse.Namespace) -> tuple[str, str | None]:
    """Return (model, effort or None) to launch with."""
    if args.model:
        effort = args.effort
        if effort is None and args.agent == "claude":
            effort = os.environ.get("CLAUDE_EFFORT", "").strip() or None
        return args.model, effort
    if args.agent == "claude":
        raise NeedModel("no --model was given for claude")
    thread_id = os.environ.get("CODEX_THREAD_ID", "").strip()
    if not thread_id:
        raise NeedModel("CODEX_THREAD_ID is not set")
    thread = read_codex_thread(thread_id)
    model = thread.get("model")
    if not isinstance(model, str) or not model.strip():
        raise NeedModel(f"thread/read returned no model for thread {thread_id}")
    effort = thread.get("reasoningEffort")
    return model.strip(), effort.strip() if isinstance(effort, str) and effort.strip() else None


def find_operation_id(value: Any) -> str | None:
    """Return the first non-empty `operationId` string inside `value`."""
    if isinstance(value, dict):
        found = value.get("operationId")
        if isinstance(found, str) and found.strip():
            return found.strip()
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = find_operation_id(item)
            if found:
                return found
    return None


def parse_reply(stdout: str) -> dict[str, Any] | None:
    """Return the JSON object on stdout, or None when stdout is not one."""
    try:
        parsed = json.loads(stdout)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def failure_reason(code: int, stdout: str, stderr: str, parsed: dict[str, Any] | None) -> str:
    """Describe a failed launch from Orca's error message or the raw output."""
    if parsed is not None:
        error = parsed.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
    output = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part)
    return f"`agent launch` failed (exit {code}): {output[:300]}"


def launch(cmd: list[str]) -> tuple[dict[str, Any] | None, str]:
    """Run the launch, retrying a lost reply once; return (result, failure reason)."""
    code, stdout, stderr = run_launch(cmd)
    parsed = parse_reply(stdout)
    if parsed is None or parsed.get("ok") is not True:
        operation = find_operation_id(parsed.get("error")) if parsed is not None else None
        if operation is None:
            return None, failure_reason(code, stdout, stderr, parsed)
        code, stdout, stderr = run_launch([*cmd, "--retry-launch", operation])
        parsed = parse_reply(stdout)
        if parsed is None or parsed.get("ok") is not True:
            return None, failure_reason(code, stdout, stderr, parsed)
    result = parsed.get("result")
    return (result, "") if isinstance(result, dict) else (None, "`agent launch` returned no result")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--orca", required=True, help="the absolute Orca executable path")
    parser.add_argument("--agent", required=True, choices=("claude", "codex"))
    parser.add_argument("--worktree", required=True, help="the chat-worktree value")
    parser.add_argument("--prompt", required=True, help="the user's invocation, verbatim")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--model-source", choices=("chat", "user"), default="chat")
    args = parser.parse_args(argv)
    if args.effort and not args.model:
        print("error: --effort requires --model")
        return 1
    orca = shutil.which(args.orca)
    if orca is None:
        print(f"error: the Orca executable `{args.orca}` cannot be resolved")
        return 1
    try:
        model, effort = resolve_model(args)
    except NeedModel as exc:
        print(f"need-model: {exc}")
        return 3
    cmd = [orca, "agent", "launch", "--agent", args.agent, "--worktree",
           f"id:{args.worktree}", "--surface", "terminal", "--focus", "--prompt", args.prompt,
           "--model", model]
    if effort:
        cmd += ["--effort", effort]
    result, reason = launch([*cmd, "--json"])
    if result is None:
        print(f"error: {reason}")
        return 1
    outcome = result.get("outcome")
    handle = outcome.get("handle") if isinstance(outcome, dict) else None
    if (not isinstance(outcome, dict) or outcome.get("kind") != "terminal"
            or not isinstance(handle, str) or not handle.strip()):
        print(f"error: `agent launch` did not start a terminal: {json.dumps(outcome)[:200]}")
        return 1
    prompt = result.get("prompt")
    delivery = prompt.get("outcome") if isinstance(prompt, dict) else None
    confirmed = isinstance(delivery, str) and delivery not in UNCONFIRMED_PROMPT_OUTCOMES
    print("handoff: launched")
    print(f"terminal: {handle.strip()}")
    print(f"model: {model}")
    print(f"effort: {effort or 'default'}")
    print(f"model-source: {args.model_source}")
    print(f"prompt: {'confirmed' if confirmed else 'unconfirmed'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
