"""Gate work on Claude statusLine or live Codex quota; standard library only."""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from typing import TypeVar


T = TypeVar("T")
RESET_TOLERANCE = 120.0
# Wait before the single local re-check of an UNKNOWN result, so that an
# in-flight statusLine callback can finish writing its snapshot.
LOCAL_RETRY_SECONDS = 2
# On Windows, reading a snapshot while another process replaces it (or the
# reverse) fails with PermissionError for a moment; retry instead of dropping
# the snapshot or the update.
SHARING_RETRY_ATTEMPTS = 10
SHARING_RETRY_DELAY = 0.05
# A caller checkpoint is `<checkpoint_dir>/<operation-id>.md`.
OPERATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
# The single source of the pause threshold; `config.local.conf` beside it
# (git-ignored, optional) overrides it, and `--threshold` overrides both.
CONFIG_FILE = Path(__file__).resolve().parents[1] / "config.conf"
LOCAL_CONFIG_NAME = "config.local.conf"
CONFIG_KEYS = ("THRESHOLD", "UNKNOWN_RETRY_MINUTES")
# Orca's account-wide five-hour usage (`orca account list --json`) is recorded
# as one more snapshot; reuse it for this long before running Orca again.
ORCA_RECORD = "orca.json"
ORCA_LOCK = "orca.lock"
ORCA_REUSE_SECONDS = 30
ORCA_TIMEOUT_SECONDS = 10
# Orca refetches its usage about every five minutes (asking does not make it
# refetch), so an Orca record stays fresh this long; `--max-age` covers only
# statusLine records. Where no statusLine runs (an Orca chat), Orca is the only
# evidence, and a shorter limit would be UNKNOWN for part of every refetch cycle.
ORCA_MAX_AGE_SECONDS = 360
AGENT_SEND_TIMEOUT_SECONDS = 60


def valid_threshold(value: float) -> bool:
    return math.isfinite(value) and 0 < value <= 100


def read_config_file(path: Path) -> dict[str, tuple[str, int]]:
    """Validate the whole file; return {key: (value, line)}; raise ValueError."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"{path}: cannot read") from error
    values: dict[str, tuple[str, int]] = {}
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep:
            raise ValueError(f"{path}: line {number}: expected KEY=value")
        if key not in CONFIG_KEYS:
            raise ValueError(f"{path}: line {number}: unknown key: {key}")
        if key in values:
            raise ValueError(f"{path}: line {number}: duplicate key: {key}")
        if not value:
            raise ValueError(f"{path}: line {number}: empty value for {key}")
        values[key] = (value, number)
    return values


def load_config() -> tuple[float, int]:
    """Read (THRESHOLD, UNKNOWN_RETRY_MINUTES) from config.conf, then config.local.conf.

    Raise ValueError naming the file (and line) when either is missing or invalid.
    """
    values = {key: (value, CONFIG_FILE, line)
              for key, (value, line) in read_config_file(CONFIG_FILE).items()}
    local = CONFIG_FILE.with_name(LOCAL_CONFIG_NAME)
    if local.exists() or local.is_symlink():
        values.update({key: (value, local, line)
                       for key, (value, line) in read_config_file(local).items()})
    for key in CONFIG_KEYS:
        if key not in values:
            raise ValueError(f"{CONFIG_FILE}: missing key: {key}")
    value, path, line = values["THRESHOLD"]
    try:
        threshold = float(value)
    except ValueError:
        threshold = math.nan
    if not valid_threshold(threshold):
        raise ValueError(f"{path}: line {line}: THRESHOLD must be a number in (0,100]")
    value, path, line = values["UNKNOWN_RETRY_MINUTES"]
    if not re.fullmatch(r"[0-9]+", value) or int(value) < 1:
        raise ValueError(f"{path}: line {line}: UNKNOWN_RETRY_MINUTES must be a positive integer")
    return threshold, int(value)


def retry_sharing(operation: Callable[[], T]) -> T:
    """Run `operation`, retrying a transient Windows sharing PermissionError."""
    for attempt in range(SHARING_RETRY_ATTEMPTS):
        try:
            return operation()
        except PermissionError:
            if attempt == SHARING_RETRY_ATTEMPTS - 1:
                raise
            time.sleep(SHARING_RETRY_DELAY)


def read_json(path: Path):
    return json.loads(retry_sharing(lambda: path.read_text(encoding="utf-8-sig")))


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=".quota-", delete=False) as stream:
            name = stream.name
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        retry_sharing(lambda: os.replace(name, path))
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def valid_window(window):
    return (isinstance(window, dict) and number(window.get("used_percentage"))
            and 0 <= window["used_percentage"] <= 100
            and number(window.get("resets_at")) and window["resets_at"] > 0)


def record(root: Path, payload: dict, now: float):
    """Keep one atomic file per session to avoid inter-session lost updates."""
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("Missing session_id in statusLine input")
    key = hashlib.sha256(session.encode()).hexdigest()
    path = root / "sessions" / f"{key}.json"
    window = (payload.get("rate_limits") or {}).get("five_hour")
    if not valid_window(window):
        # Missing fields do not erase another session's valid telemetry.
        return
    try:
        old = read_json(path)
    except (OSError, ValueError):
        old = {}
    if not isinstance(old, dict):
        old = {}
    cost = payload.get("cost") or {}
    context = payload.get("context_window") or {}
    evidence = {"window": window, "prompt": payload.get("prompt_id"),
                "api_ms": cost.get("total_api_duration_ms"),
                "input": context.get("total_input_tokens"),
                "output": context.get("total_output_tokens"),
                "usage": context.get("current_usage")}
    fingerprint = hashlib.sha256(json.dumps(evidence, sort_keys=True,
                                           allow_nan=False).encode()).hexdigest()
    source_at = now if fingerprint != old.get("fingerprint") else old.get("source_at", now)
    reset = window["resets_at"]
    previous = old.get("window") or {}
    if valid_window(previous) and previous["resets_at"] > reset + RESET_TOLERANCE:
        return  # Do not regress to an older reset window.
    high = window["used_percentage"]
    if valid_window(previous) and abs(previous["resets_at"] - reset) <= RESET_TOLERANCE:
        high = max(high, previous["used_percentage"])
        reset = max(reset, previous["resets_at"])
    atomic_json(path, {"schema": 1, "observed_at": now, "source_at": source_at,
                       "fingerprint": fingerprint,
                       "window": {"used_percentage": high, "resets_at": reset}})


def wakeup(epoch: float):
    # Ceil to a full minute and avoid Claude's :00 / :30 early-fire jitter.
    epoch = math.ceil(epoch / 60) * 60
    local = datetime.fromtimestamp(epoch).astimezone()
    if local.minute in (0, 30):
        epoch += 60
        local = datetime.fromtimestamp(epoch).astimezone()
    return {"wake_at": epoch, "wake_local": local.isoformat(),
            "cron": f"{local.minute} {local.hour} {local.day} {local.month} *"}


def unknown_result(root: Path, now: float, reason: str, retry_minutes: int) -> dict:
    """Build the shared UNKNOWN response with its local retry and wake-up fields."""
    return {"state": "UNKNOWN", "reason": reason,
            "checkpoint_dir": str(root / "checkpoints"),
            "local_retry_seconds": LOCAL_RETRY_SECONDS, **wakeup(now + retry_minutes * 60)}


def orca_error_details(claude: dict) -> dict:
    """Return Orca's reason for not reading Claude usage, as `orca_error`.

    Only these three values are copied, and only when Orca gave them as
    strings, so that account details in Orca's output never reach the result.
    """
    metadata = claude.get("usageMetadata")
    values = {"status": claude.get("status"),
              "failure_kind": metadata.get("failureKind") if isinstance(metadata, dict) else None,
              "message": claude.get("error")}
    return {key: value for key, value in values.items() if isinstance(value, str)}


def parse_orca(stdout: str) -> tuple[str, object]:
    """Classify `orca account list --json` output.

    Return ("usage", (five-hour window, Orca's fetch time)), ("error", Orca's
    reason) when the output has the current shape but Orca reports that it
    could not read Claude usage, or ("invalid", None). `rateLimits` is not a
    documented part of Orca's output, so anything other than the exact current
    shape is invalid.
    """
    try:
        data = json.loads(stdout)
    except ValueError:
        return "invalid", None
    result = data.get("result") if isinstance(data, dict) and data.get("ok") is True else None
    limits = result.get("rateLimits") if isinstance(result, dict) else None
    claude = limits.get("claude") if isinstance(limits, dict) else None
    if not isinstance(claude, dict) or not isinstance(claude.get("status"), str):
        return "invalid", None
    if claude["status"] != "ok":
        return "error", orca_error_details(claude)
    session = claude.get("session")
    if not isinstance(session, dict) or session.get("windowMinutes") != 300:
        return "invalid", None
    reset, updated = session.get("resetsAt"), claude.get("updatedAt")
    window = {"used_percentage": session.get("usedPercent"),
              "resets_at": reset / 1000 if number(reset) else None}
    if not valid_window(window) or not number(updated) or updated <= 0:
        return "invalid", None
    return "usage", (window, updated / 1000)


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive inter-process lock on `path` (created if missing).

    On Windows the lock is retried for about 10 seconds and then raises OSError.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as stream:
        if sys.platform == "win32":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def read_orca_record(path: Path) -> dict:
    """Return the saved Orca record, or {} when it is missing or unreadable."""
    try:
        old = read_json(path)
    except (OSError, ValueError):
        return {}
    return old if isinstance(old, dict) else {}


def fetch_orca(root: Path, now: float) -> tuple[str, dict | None]:
    """Record Orca's account-wide five-hour usage as `sessions/orca.json`.

    Return how it went: fetched, reused (fetched under ORCA_REUSE_SECONDS ago),
    not_found, failed (could not run, timed out, or exited non-zero), error
    (Orca reported that it could not read Claude usage), or invalid; and, for
    error only, Orca's reason (see orca_error_details), otherwise None.
    """
    path = root / "sessions" / ORCA_RECORD
    observed = read_orca_record(path).get("observed_at")
    if number(observed) and 0 <= now - observed < ORCA_REUSE_SECONDS:
        return "reused", None
    orca = shutil.which("orca")
    if orca is None:
        return "not_found", None
    try:
        completed = subprocess.run(
            [orca, "account", "list", "--json"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=ORCA_TIMEOUT_SECONDS,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError):
        return "failed", None
    if completed.returncode != 0:
        return "failed", None
    kind, parsed = parse_orca(completed.stdout)
    if kind != "usage":
        return kind, parsed
    window, source_at = parsed
    try:
        # Other checks may have saved a newer or higher value while Orca ran:
        # re-read and merge under the lock so that no update is lost.
        with file_lock(root / ORCA_LOCK):
            old = read_orca_record(path)
            previous = old.get("window") or {}
            if valid_window(previous) and number(old.get("source_at")):
                if previous["resets_at"] > window["resets_at"] + RESET_TOLERANCE:
                    return "fetched", None  # Do not regress to an older reset window.
                if abs(previous["resets_at"] - window["resets_at"]) <= RESET_TOLERANCE:
                    window = {key: max(window[key], previous[key]) for key in window}
                    source_at = max(source_at, old["source_at"])
            atomic_json(path, {"schema": 1, "source": "orca", "observed_at": now,
                               "source_at": source_at, "window": window})
    except OSError:
        return "failed", None
    return "fetched", None


def check(root: Path, now: float, threshold: float, retry_minutes: int,
          max_age: float = 180.0, orca_ready: bool = True) -> dict:
    """Use fresh evidence for READY; latch high usage until its reset.

    With `orca_ready` False (Orca could not be read now), the saved Orca record
    still latches high usage but never makes the result READY.
    """
    records = []
    for path in (root / "sessions").glob("*.json"):
        try:
            data = read_json(path)
            window = data.get("window")
            if (data.get("schema") == 1 and valid_window(window)
                    and number(data.get("source_at"))
                    and data["source_at"] <= now + 5
                    and window["resets_at"] + RESET_TOLERANCE > now):
                records.append(data)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    # Never resurrect an older window when newer evidence becomes stale.
    reset = max((r["window"]["resets_at"] for r in records), default=None)
    records = [r for r in records
               if reset - r["window"]["resets_at"] <= RESET_TOLERANCE]
    fresh = [r for r in records
             if 0 <= now - r["source_at"] <= (ORCA_MAX_AGE_SECONDS if r.get("source") == "orca"
                                              else max_age)
             and r["window"]["resets_at"] > now
             and (orca_ready or r.get("source") != "orca")]
    high = [r for r in records if r["window"]["used_percentage"] >= threshold]
    if high:
        chosen = max(high, key=lambda r: r["window"]["used_percentage"])
        result = {"state": "PAUSED_QUOTA", "reason": "threshold_reached",
                  "checkpoint_dir": str(root / "checkpoints"), **chosen["window"]}
        result["resets_at"] = reset
        result.update(wakeup(reset + RESET_TOLERANCE))
    elif fresh:
        chosen = max(fresh, key=lambda r: r["window"]["used_percentage"])
        reason = ("recent_orca_evidence" if chosen.get("source") == "orca"
                  else "recent_local_evidence")
        result = {"state": "READY", "reason": reason,
                  "checkpoint_dir": str(root / "checkpoints"), **chosen["window"]}
    else:
        result = unknown_result(root, now, "missing_or_stale_telemetry", retry_minutes)
    result.update(threshold=threshold, upstream_freshness="not_guaranteed")
    return result


def read_codex_limits(timeout: float = 20.0) -> dict:
    """Read one live snapshot over app-server stdio, without starting a turn."""
    executable = shutil.which("codex")
    if not executable:
        raise FileNotFoundError("codex executable unavailable")
    windows = sys.platform == "win32"
    process = subprocess.Popen(
        [executable, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        start_new_session=not windows,
        creationflags=subprocess.CREATE_NO_WINDOW if windows else 0)
    lines: queue.Queue = queue.Queue()

    def receive() -> None:
        try:
            for line in process.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout

    def send(message: dict) -> None:
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()

    def response(request_id: int) -> dict:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Codex app-server timed out")
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError("Codex app-server timed out") from None
            if line is None:
                raise ValueError("Codex app-server closed before response")
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("Invalid Codex app-server message")
            if message.get("id") != request_id:
                continue  # Ignore notifications and unrelated responses.
            if "error" in message:
                raise ValueError("Codex app-server request failed")
            result = message.get("result")
            if not isinstance(result, dict):
                raise ValueError("Invalid Codex app-server result")
            return result

    try:
        send({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "quota_guard", "version": "1.0.0"}}})
        response(1)
        send({"method": "initialized", "params": {}})
        send({"id": 2, "method": "account/rateLimits/read"})
        return response(2)
    finally:
        # npm's Windows shim owns a child process; terminate that tree too.
        try:
            if not windows:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            elif process.poll() is None:
                taskkill = shutil.which("taskkill")
                if taskkill:
                    subprocess.run([taskkill, "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            reader.join(timeout=1)
            process.stdin.close()
            # A surviving descendant may still own the pipe. Never wait on the
            # reader's buffered-stream lock after the bounded join.
            if not reader.is_alive():
                process.stdout.close()


def config_unknown(root: Path, reason: str, provider: str) -> dict:
    """UNKNOWN for an unusable config file: no wake-up, a person must fix the file."""
    result = {"state": "UNKNOWN", "reason": reason,
              "checkpoint_dir": str(root / "checkpoints"),
              "local_retry_seconds": LOCAL_RETRY_SECONDS}
    if provider == "codex":
        result["provider"] = "codex"
    return result


def check_codex(root: Path, now: float, threshold: float, retry_minutes: int) -> dict:
    """Fail closed on unavailable limits; also block exhausted weekly usage."""
    try:
        snapshot = read_codex_limits()["rateLimits"]
        if not isinstance(snapshot, dict) or snapshot.get("limitId") != "codex":
            raise ValueError("Missing Codex quota bucket")
        windows = []
        for name in ("primary", "secondary"):
            raw = snapshot.get(name)
            if raw is None and name == "secondary":
                continue
            if not isinstance(raw, dict):
                raise ValueError("Missing quota window")
            window = {"used_percentage": raw.get("usedPercent"),
                      "resets_at": raw.get("resetsAt")}
            duration = raw.get("windowDurationMins")
            if (not valid_window(window) or window["resets_at"] <= now
                    or not number(duration) or duration <= 0):
                raise ValueError("Invalid or expired quota window")
            datetime.fromtimestamp(window["resets_at"])
            windows.append((name, duration, window))
        if windows[0][1] != 300:
            raise ValueError("Primary quota window is not five hours")
        blocked = [(name, window) for name, _, window in windows
                   if window["used_percentage"] >= (threshold if name == "primary" else 100)]
        if blocked:
            name, chosen = max(blocked, key=lambda item: item[1]["resets_at"])
            schedule = wakeup(chosen["resets_at"] + RESET_TOLERANCE)
            result = {"state": "PAUSED_QUOTA",
                      "reason": "threshold_reached" if name == "primary" else "secondary_exhausted",
                      "checkpoint_dir": str(root / "checkpoints"),
                      "blocking_window": name, **chosen}
            result.update(schedule)
        elif snapshot.get("rateLimitReachedType") is not None:
            result = unknown_result(root, now, "server_limit_reached", retry_minutes)
        else:
            result = {"state": "READY", "reason": "live_account_rate_limits",
                      "checkpoint_dir": str(root / "checkpoints"), **windows[0][2]}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, subprocess.SubprocessError):
        result = unknown_result(root, now, "codex_telemetry_unavailable", retry_minutes)
    result.update(provider="codex", threshold=threshold)
    return result


def wake(terminal: str, text: str, executable: str) -> int:
    """Send a resume prompt; always fail the automation precheck to skip its agent."""
    try:
        completed = subprocess.run(
            [executable, "terminal", "send", "--terminal", terminal, "--text", text, "--enter"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        print(json.dumps({"sent": completed.returncode == 0}))
    except (OSError, subprocess.SubprocessError):
        print(json.dumps({"sent": False}))
    return 1


SESSION_PREFIX = "orca_session_id:"


def wake_chat(session: str, text: str, executable: str) -> int:
    """Send a resume prompt to an Orca chat; always fail the precheck to skip its agent.

    `sent` is true only when Orca accepted the message for that same chat.
    """
    want = session.removeprefix(SESSION_PREFIX)
    try:
        completed = subprocess.run(
            [executable, "agent", "send", session, text, "--json"], capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=AGENT_SEND_TIMEOUT_SECONDS,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"sent": False, "error": f"agent send did not run: {error}"}))
        return 1
    try:
        reply = json.loads(completed.stdout)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        error = f"agent send exited {completed.returncode} without a JSON reply"
    elif reply.get("ok") is not True:
        failure = reply.get("error")
        error = (failure.get("code") if isinstance(failure, dict) else None) or "not ok"
    else:
        result = reply.get("result") if isinstance(reply.get("result"), dict) else {}
        receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else {}
        got = str(receipt.get("orcaSessionId") or "").removeprefix(SESSION_PREFIX)
        if result.get("status") != "accepted":
            error = f"status {result.get('status')!r}, not accepted"
        elif got != want:
            error = f"accepted by session {got or 'unknown'}, not {want}"
        else:
            print(json.dumps({"sent": True}))
            return 1
    print(json.dumps({"sent": False, "error": error}))
    return 1


def clear_checkpoint(root: Path, operation: str) -> tuple[int, dict]:
    """Delete one finished operation's checkpoint; absent counts as success."""
    if not OPERATION_ID.fullmatch(operation):
        return 2, {"removed": False, "reason": f"invalid operation ID: {operation!r}"}
    path = root / "checkpoints" / f"{operation}.md"
    try:
        path.unlink()
    except FileNotFoundError:
        return 0, {"removed": False, "path": str(path)}
    except OSError as error:
        return 1, {"removed": False, "path": str(path), "reason": str(error)}
    return 0, {"removed": True, "path": str(path)}


def quote_command(value):
    # Double quoted forward-slash paths work in Windows cmd and Git Bash.
    value = str(value).replace("\\", "/")
    if any(c in value for c in ('"', '$', '`', '\n', '\r', '%', '!')):
        raise ValueError("Unsupported shell metacharacter in executable/file path")
    return f'"{value}"'


def configure(root: Path, settings: Path):
    settings.parent.mkdir(parents=True, exist_ok=True)
    config = read_json(settings) if settings.exists() else {}
    if not isinstance(config, dict):
        raise ValueError("settings.json must contain an object")
    settings_key = hashlib.sha256(
        os.path.normcase(str(settings.resolve())).encode()).hexdigest()
    previous_file = root / f"previous-{settings_key}.json"
    old = config.get("statusLine")
    script = Path(__file__).resolve()
    # Launch through uv, never sys.executable: the running interpreter may be a
    # project .venv that differs per repository and can be deleted or rebuilt.
    # `uv run` exports UV as its own path; PATH may start with the venv's bin.
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        raise FileNotFoundError("uv executable unavailable")
    # The statusLine runs in the session's working directory; ignore its
    # .venv, .python-version, and uv.toml/pyproject.toml.
    command = (f'{quote_command(Path(uv).resolve())} run --isolated --no-project '
               f'--no-config --python {quote_command(">=3.10")} '
               f'{quote_command(script)} statusline '
               f'--state-dir {quote_command(root.resolve())} '
               f'--previous-config {quote_command(previous_file.resolve())}')
    if old and (not isinstance(old, dict) or old.get("type") != "command"
                or not isinstance(old.get("command"), str)):
        raise ValueError("Unsupported existing statusLine; leave settings unchanged")
    already = isinstance(old, dict) and "quota_guard.py" in old.get("command", "")
    if already:
        # Migrate the backup referenced by the installed wrapper, including the
        # legacy shared filename. Never wrap the wrapper as the old command.
        tokens = shlex.split(old["command"])
        try:
            source = Path(tokens[tokens.index("--previous-config") + 1])
        except (ValueError, IndexError):
            raise ValueError("Previous statusLine backup path missing; leave settings unchanged")
        previous = read_json(source)
        if not isinstance(previous, dict):
            raise ValueError("Invalid previous statusLine backup; leave settings unchanged")
        if source.resolve() != previous_file.resolve():
            atomic_json(previous_file, previous)
    else:
        atomic_json(previous_file, old or {})
    new = dict(old or {})
    new.update(type="command", command=command)
    interval = new.get("refreshInterval", 60)
    new["refreshInterval"] = min(interval, 60) if number(interval) and interval >= 1 else 60
    result = {"settings": str(settings), "state_dir": str(root),
              "refreshInterval": new["refreshInterval"]}
    if old == new:
        previous = read_json(previous_file)
        if not isinstance(previous, dict):
            raise ValueError("Invalid previous statusLine backup; leave settings unchanged")
        return {**result, "changed": False}
    config["statusLine"] = new
    if settings.exists():
        backup = settings.with_name(f"{settings.name}.quota-guard-{time.time_ns()}.bak")
        backup.write_bytes(settings.read_bytes())
    atomic_json(settings, config)
    return {**result, "changed": True}


def git_bash():
    """Resolve the Windows shell used by Claude; never fall back to cmd.exe."""
    explicit = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if explicit:
        if Path(explicit).is_file():
            return explicit
        raise FileNotFoundError("CLAUDE_CODE_GIT_BASH_PATH does not exist")
    candidates = []
    git = shutil.which("git")
    if git:
        candidates.append(Path(git).resolve().parent.parent / "bin" / "bash.exe")
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            candidates.append(Path(base) / ("Programs/Git" if variable == "LOCALAPPDATA"
                                           else "Git") / "bin" / "bash.exe")
    candidates.append(Path(shutil.which("bash.exe") or ""))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError("Git Bash unavailable; set CLAUDE_CODE_GIT_BASH_PATH")


def render_previous(path: Path | None, raw: str):
    if not path:
        return ""
    previous = read_json(path)
    if not isinstance(previous, dict):
        raise ValueError("Previous statusLine configuration must be an object")
    command = previous.get("command")
    if not command:
        return ""
    if not isinstance(command, str):
        raise ValueError("Previous statusLine command must be a string")
    windows = sys.platform == "win32"
    invocation = [git_bash(), "-c", command] if windows else command
    completed = subprocess.run(invocation, shell=not windows, input=raw, text=True,
                               encoding="utf-8", errors="replace", capture_output=True,
                               timeout=3,
                               creationflags=subprocess.CREATE_NO_WINDOW if windows else 0)
    if completed.returncode:
        raise RuntimeError("Existing statusLine command failed")
    return completed.stdout.rstrip("\n")


def main():
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    wake_parser = sub.add_parser("wake")
    wake_parser.add_argument("--terminal", required=True)
    wake_parser.add_argument("--text", required=True)
    wake_parser.add_argument("--orca", required=True, help="Resolved Orca executable absolute path")
    chat_parser = sub.add_parser("wake-chat")
    chat_parser.add_argument("--session", required=True, help="orca_session_id: ID of the chat")
    chat_parser.add_argument("--text", required=True)
    chat_parser.add_argument("--orca", required=True, help="Resolved Orca executable absolute path")
    default =Path.home() / ".claude" / "quota-guard"
    for name in ("statusline", "check", "configure", "clear-checkpoint"):
        item = sub.add_parser(name)
        item.add_argument("--state-dir", type=Path)
        if name in ("statusline", "check"):
            item.add_argument("--threshold", type=float)
            item.add_argument("--max-age", type=float, default=180)
        if name == "statusline":
            item.add_argument("--previous-config", type=Path)
        if name == "configure":
            item.add_argument("--settings", type=Path,
                              default=Path.home() / ".claude" / "settings.json")
        if name in ("check", "clear-checkpoint"):
            item.add_argument("--provider", choices=("claude", "codex"), default="claude")
        if name == "clear-checkpoint":
            item.add_argument("--operation", required=True)
    args = parser.parse_args()
    try:
        if args.action == "wake":
            return wake(args.terminal, args.text, args.orca)
        if args.action == "wake-chat":
            return wake_chat(args.session, args.text, args.orca)
        # Orca reports the account Orca selected; another --state-dir is another account.
        default_state_dir = args.state_dir is None
        if args.state_dir is None:
            args.state_dir = (Path.home() / ".codex" / "quota-guard"
                              if getattr(args, "provider", None) == "codex" else default)
        if args.action == "clear-checkpoint":
            code, result = clear_checkpoint(args.state_dir, args.operation)
            print(json.dumps(result))
            return code
        if args.action == "configure":
            result = configure(args.state_dir, args.settings)
            print(json.dumps(result))
            return 0
        try:
            threshold, retry_minutes = load_config()
        except ValueError as error:
            if args.action == "statusline":
                raise
            result = config_unknown(args.state_dir, str(error), args.provider)
            print(json.dumps(result, separators=(",", ":")))
            return 20
        if args.threshold is None:
            args.threshold = threshold
        if not (valid_threshold(args.threshold) and args.max_age > 0
                and math.isfinite(args.max_age)):
            raise ValueError("threshold must be (0,100]; max-age must be positive")
        if args.action == "statusline":
            raw = sys.stdin.read()
            previous = ""
            try:
                previous = render_previous(args.previous_config, raw)
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                previous = "[previous statusLine unavailable]"
            try:
                record(args.state_dir, json.loads(raw), time.time())
                result = check(args.state_dir, time.time(), args.threshold, retry_minutes,
                               args.max_age)
                pct = result.get("used_percentage")
                text = f"5h {pct:g}% {result['state']}" if pct is not None else "5h UNKNOWN"
            except (OSError, ValueError, TypeError, AttributeError):
                text = "5h UNKNOWN (telemetry write failed)"
            print((previous + "\n" if previous else "") + text)
            return 0
        if args.provider == "codex":
            result = check_codex(args.state_dir, time.time(), args.threshold, retry_minutes)
        else:
            now = time.time()
            orca, orca_error = (fetch_orca(args.state_dir, now) if default_state_dir
                                else ("skipped_state_dir", None))
            result = check(args.state_dir, now, args.threshold, retry_minutes, args.max_age,
                           orca_ready=orca in ("fetched", "reused"))
            result["orca"] = orca
            if orca_error is not None:
                result["orca_error"] = orca_error
        print(json.dumps(result, separators=(",", ":")))
        return {"READY": 0, "PAUSED_QUOTA": 10, "UNKNOWN": 20}[result["state"]]
    except (OSError, ValueError, TypeError, AttributeError) as error:
        print(json.dumps({"state": "UNKNOWN", "reason": str(error)}))
        return 20


if __name__ == "__main__":
    sys.exit(main())
