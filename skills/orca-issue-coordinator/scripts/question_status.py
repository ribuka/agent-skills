#!/usr/bin/env python3
"""Show a question waiting for the user as a blocked agent in Orca.

Ending a turn marks the Coordinator done in Orca, the same as every other turn,
so a question alone is silent. This script opens a separate Orca terminal whose
program reports Orca's program status `blocked` (OSC 7501) with a message:
Orca lists that terminal as blocked on its desktop and mobile home screens
under the terminal's title, and pushes a needs-input notification. Nothing
waits on that terminal; the Coordinator keeps ending its turns as usual.

  start  Open the terminal in the current worktree. Prints
         `question-status: started <handle>`.
  stop   Close that terminal's tab. Prints `question-status: stopped <handle>`,
         or `question-status: gone <handle>` when Orca no longer knows the
         handle (e.g. the terminal was closed by hand or Orca restarted).
  hold   The program the terminal runs; not for direct use.

Exit status: 0 done, 1 the Orca command failed (`error: <reason>`),
2 invalid arguments.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

from orca_command import run_stdout

TIMEOUT_SECONDS = 60
OSC = "\x1b]7501;"
ST = "\x1b\\"
MAX_MESSAGE_BYTES = 2048
GONE_CODES = ("terminal_handle_stale", "terminal_not_found")


def clean_message(text: str) -> str:
    """Return text as one line without control characters, cut to Orca's limit."""
    line = " ".join("".join(" " if ord(ch) < 32 or 127 <= ord(ch) < 160 else ch
                            for ch in text).split())
    data = line.encode("utf-8")[:MAX_MESSAGE_BYTES]
    return data.decode("utf-8", errors="ignore")


def hold_command(message: str) -> str:
    """Return the shell command that runs `hold` for message in a new terminal."""
    encoded = base64.b64encode(message.encode("utf-8")).decode("ascii")
    script = Path(__file__).resolve().as_posix()
    return f'uv run --no-project "{script}" hold --message-b64 {encoded}'


def parse_envelope(out: str) -> dict | None:
    """Return the Orca CLI JSON envelope, or None when out is not one."""
    try:
        envelope = json.loads(out)
    except ValueError:
        return None
    return envelope if isinstance(envelope, dict) else None


def error_of(envelope: dict | None) -> tuple[str, str]:
    """Return (code, message) of a failed Orca CLI envelope."""
    if envelope is None:
        return "", "the Orca command returned no JSON"
    error = envelope.get("error")
    if not isinstance(error, dict):
        return "", "the Orca command failed without an error object"
    code = error.get("code") if isinstance(error.get("code"), str) else ""
    message = error.get("message") if isinstance(error.get("message"), str) else code
    return code, message or "unknown error"


def start(orca: str, title: str, message: str) -> int:
    """Open the blocked-status terminal and print its handle."""
    cmd = [orca, "terminal", "create", "--worktree", "current", "--title", title,
           "--command", hold_command(message), "--json"]
    _, out = run_stdout(cmd, TIMEOUT_SECONDS)
    envelope = parse_envelope(out)
    if envelope is None or envelope.get("ok") is not True:
        print(f"error: terminal create failed: {error_of(envelope)[1]}")
        return 1
    terminal = (envelope.get("result") or {}).get("terminal")
    handle = terminal.get("handle") if isinstance(terminal, dict) else None
    if not isinstance(handle, str) or not handle:
        print("error: terminal create returned no terminal handle")
        return 1
    print(f"question-status: started {handle}")
    return 0


def stop(orca: str, handle: str) -> int:
    """Close the blocked-status terminal's tab."""
    _, out = run_stdout([orca, "terminal", "close", "--terminal", handle, "--tab", "--json"],
                        TIMEOUT_SECONDS)
    envelope = parse_envelope(out)
    if envelope is not None and envelope.get("ok") is True:
        print(f"question-status: stopped {handle}")
        return 0
    code, message = error_of(envelope)
    if code in GONE_CODES:
        print(f"question-status: gone {handle}")
        return 0
    print(f"error: terminal close failed: {message}")
    return 1


def hold(message_b64: str) -> int:
    """Report blocked with the message, then wait until the terminal is closed."""
    message = base64.b64decode(message_b64, validate=True).decode("utf-8")
    sys.stdout.write(f"{OSC}state=blocked:msg={message_b64}{ST}")
    sys.stdout.write(f"Waiting for the user's answer: {message}\n"
                     "The Coordinator closes this terminal when the user answers.\n")
    sys.stdout.flush()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        sys.stdout.write(f"{OSC}state=clear{ST}")
        sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    start_parser = sub.add_parser("start", help="open the blocked-status terminal")
    start_parser.add_argument("--orca", required=True, help="absolute Orca executable path")
    start_parser.add_argument("--title", required=True,
                              help="terminal title, shown as the row's name in Orca")
    start_parser.add_argument("--message", required=True, help="one-line question summary")
    stop_parser = sub.add_parser("stop", help="close the blocked-status terminal")
    stop_parser.add_argument("--orca", required=True, help="absolute Orca executable path")
    stop_parser.add_argument("--terminal", required=True, help="handle printed by start")
    hold_parser = sub.add_parser("hold", help=argparse.SUPPRESS)
    hold_parser.add_argument("--message-b64", required=True)
    opts = parser.parse_args(argv)
    if opts.command == "start":
        title, message = clean_message(opts.title), clean_message(opts.message)
        if not title or not message:
            parser.error("--title and --message must not be blank")
        return start(opts.orca, title, message)
    if opts.command == "stop":
        return stop(opts.orca, opts.terminal)
    return hold(opts.message_b64)


if __name__ == "__main__":
    sys.exit(main())
