"""Tests for Orca's account-wide five-hour usage (`orca account list --json`) as Claude evidence.

Orca is always a fake (`shutil.which` and `subprocess.run` are patched); the
state directory and config live under tmp_path.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "quota_guard.py"
spec = importlib.util.spec_from_file_location("quota_guard_orca", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

NOW = 1800001000.0
RESET = NOW + 4000
ORCA = "C:/fake/orca.exe"


def orca_output(used=7, reset_ms=RESET * 1000, updated_ms=(NOW - 60) * 1000,
                window=300, status="ok", ok=True) -> dict:
    """The shape Orca 1.4.284 prints, trimmed to the fields quota-guard reads."""
    return {"id": "x", "ok": ok, "result": {"accounts": [], "rateLimits": {"claude": {
        "provider": "claude",
        "session": {"usedPercent": used, "windowMinutes": window, "resetsAt": reset_ms,
                    "resetDescription": "23:40"},
        "weekly": {"usedPercent": 52, "windowMinutes": 10080, "resetsAt": reset_ms},
        "updatedAt": updated_ms, "error": None, "status": status}}}}


class FakeOrca:
    """Stands in for `orca account list --json`; counts the calls."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[list[str]] = []
        self.output: object = orca_output()
        self.returncode = 0
        self.error: BaseException | None = None
        self.found = True
        monkeypatch.setattr(guard.shutil, "which",
                            lambda name: ORCA if name == "orca" and self.found else None)
        monkeypatch.setattr(guard.subprocess, "run", self.run)

    def run(self, cmd: list[str], **kwargs) -> SimpleNamespace:
        self.calls.append(cmd)
        assert cmd == [ORCA, "account", "list", "--json"]
        assert kwargs["timeout"] == guard.ORCA_TIMEOUT_SECONDS
        if self.error is not None:
            raise self.error
        stdout = self.output if isinstance(self.output, str) else json.dumps(self.output)
        return SimpleNamespace(returncode=self.returncode, stdout=stdout, stderr="")


@pytest.fixture
def orca(monkeypatch: pytest.MonkeyPatch) -> FakeOrca:
    return FakeOrca(monkeypatch)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the default state directory and config.conf at tmp_path."""
    config = tmp_path / "config.conf"
    config.write_text("THRESHOLD=95\nUNKNOWN_RETRY_MINUTES=5\n", encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_FILE", config)
    monkeypatch.setattr(guard.Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home" / ".claude" / "quota-guard"


def run_check(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
              now: float = NOW, *extra: str) -> tuple[int, dict]:
    monkeypatch.setattr(guard.time, "time", lambda: now)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "check", *extra])
    code = guard.main()
    return code, json.loads(capsys.readouterr().out)


def record_local(state: Path, used: float, at: float = NOW - 1) -> None:
    guard.record(state, {"session_id": "a", "rate_limits": {
        "five_hour": {"used_percentage": used, "resets_at": RESET}}}, at)


def test_fresh_orca_value_is_ready_without_statusline(home, orca, monkeypatch, capsys):
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"], result["reason"]) == (0, "READY", "recent_orca_evidence")
    assert (result["used_percentage"], result["orca"]) == (7, "fetched")
    assert guard.read_json(home / "sessions" / "orca.json") == {
        "schema": 1, "source": "orca", "observed_at": NOW, "source_at": NOW - 60,
        "window": {"used_percentage": 7, "resets_at": RESET}}


def test_high_orca_value_pauses_over_low_statusline(home, orca, monkeypatch, capsys):
    record_local(home, 5)
    orca.output = orca_output(used=96)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"], result["used_percentage"]) == (10, "PAUSED_QUOTA", 96)
    assert result["wake_at"] == guard.wakeup(RESET + guard.RESET_TOLERANCE)["wake_at"]


def test_orca_freshness_is_measured_from_updated_at(home, orca, monkeypatch, capsys):
    assert guard.ORCA_MAX_AGE_SECONDS == 360
    orca.output = orca_output(updated_ms=(NOW - 360) * 1000)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"], result["reason"]) == (0, "READY", "recent_orca_evidence")
    orca.output = orca_output(updated_ms=(NOW - 361) * 1000)
    code, result = run_check(monkeypatch, capsys, NOW + guard.ORCA_REUSE_SECONDS)
    assert (code, result["state"], result["reason"]) == (
        20, "UNKNOWN", "missing_or_stale_telemetry")


def test_max_age_does_not_change_the_orca_limit(home, orca, monkeypatch, capsys):
    orca.output = orca_output(updated_ms=(NOW - 300) * 1000)
    code, result = run_check(monkeypatch, capsys, NOW, "--max-age", "60")
    assert (code, result["state"]) == (0, "READY")
    code, result = run_check(monkeypatch, capsys, NOW + 61, "--max-age", "900")
    assert (code, result["state"], result["orca"]) == (20, "UNKNOWN", "fetched")


def test_statusline_records_keep_max_age(home, orca, monkeypatch, capsys):
    orca.found = False
    record_local(home, 5, NOW - 181)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"]) == (20, "UNKNOWN")
    code, result = run_check(monkeypatch, capsys, NOW, "--max-age", "300")
    assert (code, result["state"], result["reason"]) == (0, "READY", "recent_local_evidence")


def invalid_outputs() -> list:
    def without(path: tuple[str, ...]) -> dict:
        data = orca_output()
        node = data
        for key in path[:-1]:
            node = node[key]
        del node[path[-1]]
        return data

    session = ("result", "rateLimits", "claude", "session")
    return [
        "not json", [], orca_output(ok=False), orca_output(status=None),
        orca_output(status=1), without(("result", "rateLimits", "claude", "status")),
        without(session), orca_output(used=101), orca_output(used=True),
        orca_output(used="7"), orca_output(window=10080),
        without(session + ("resetsAt",)),
        without(("result", "rateLimits", "claude", "updatedAt")),
        without(("result", "rateLimits"))]


@pytest.mark.parametrize("output", invalid_outputs())
def test_invalid_orca_output_falls_back_to_statusline(home, orca, monkeypatch, capsys,
                                                      output):
    record_local(home, 10)
    orca.output = output
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["reason"], result["used_percentage"]) == (
        0, "recent_local_evidence", 10)
    assert result["orca"] == "invalid"
    assert "orca_error" not in result
    assert not (home / "sessions" / "orca.json").exists()


STALE_TOKEN = {"provider": "claude", "session": None, "weekly": None,
               "error": "Claude usage updates the next time Claude runs.",
               "status": "error",
               "usageMetadata": {"failureKind": "stale-token", "accountId": "acct-1",
                                 "email": "someone@example.com",
                                 "credentialSource": "profile"}}


def orca_error_output(**claude) -> dict:
    """Orca's current shape, reporting that it could not read Claude usage."""
    data = orca_output()
    data["result"]["rateLimits"]["claude"] = claude
    return data


def test_orca_error_reports_orcas_reason(home, orca, monkeypatch, capsys):
    orca.output = orca_error_output(**STALE_TOKEN)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"], result["reason"]) == (
        20, "UNKNOWN", "missing_or_stale_telemetry")
    assert result["orca"] == "error"
    assert result["orca_error"] == {
        "status": "error", "failure_kind": "stale-token",
        "message": "Claude usage updates the next time Claude runs."}
    assert not (home / "sessions" / "orca.json").exists()


@pytest.mark.parametrize("claude,expected", [
    ({"status": "error"}, {"status": "error"}),
    ({"status": "unavailable", "error": "Not signed in."},
     {"status": "unavailable", "message": "Not signed in."}),
    ({"status": "error", "error": None, "usageMetadata": None},
     {"status": "error"}),
    ({"status": "error", "error": {"text": "x"},
      "usageMetadata": {"failureKind": 3, "accountId": "acct-1"}},
     {"status": "error"}),
    ({"status": "error", "usageMetadata": "stale-token"}, {"status": "error"}),
    # A status other than "ok" is an error even when usage is present.
    ({**orca_output()["result"]["rateLimits"]["claude"], "status": "error"},
     {"status": "error"})])
def test_orca_error_copies_only_string_reasons(home, orca, monkeypatch, capsys,
                                               claude, expected):
    orca.output = orca_error_output(**claude)
    _, result = run_check(monkeypatch, capsys)
    assert (result["orca"], result["orca_error"]) == ("error", expected)
    assert not (home / "sessions" / "orca.json").exists()


def test_orca_error_falls_back_to_statusline(home, orca, monkeypatch, capsys):
    record_local(home, 10)
    orca.output = orca_error_output(**STALE_TOKEN)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["reason"], result["used_percentage"], result["orca"]) == (
        0, "recent_local_evidence", 10, "error")


def test_orca_error_is_fetched_again_next_check(home, orca, monkeypatch, capsys):
    orca.output = orca_error_output(**STALE_TOKEN)
    run_check(monkeypatch, capsys)
    orca.output = orca_output(updated_ms=(NOW + 1) * 1000)
    code, result = run_check(monkeypatch, capsys, NOW + 1)
    assert (code, result["orca"], len(orca.calls)) == (0, "fetched", 2)
    assert "orca_error" not in result


@pytest.mark.parametrize("setup,status", [
    ({"found": False}, "not_found"),
    ({"error": subprocess.TimeoutExpired("orca", 10)}, "failed"),
    ({"error": OSError("cannot run")}, "failed"),
    ({"returncode": 1}, "failed")])
def test_unavailable_orca_falls_back_to_statusline(home, orca, monkeypatch, capsys,
                                                   setup, status):
    record_local(home, 10)
    for key, value in setup.items():
        setattr(orca, key, value)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["reason"], result["used_percentage"]) == (
        0, "recent_local_evidence", 10)
    assert result["orca"] == status
    assert not (home / "sessions" / "orca.json").exists()


def test_orca_value_is_reused_for_30_seconds(home, orca, monkeypatch, capsys):
    statuses = []
    for offset in (0, 29, 31):
        orca.output = orca_output(updated_ms=(NOW + offset) * 1000)
        statuses.append((run_check(monkeypatch, capsys, NOW + offset)[1]["orca"],
                         len(orca.calls)))
    assert statuses == [("fetched", 1), ("reused", 1), ("fetched", 2)]


def test_explicit_state_dir_skips_orca(home, orca, monkeypatch, capsys, tmp_path):
    code, result = run_check(monkeypatch, capsys, NOW, "--state-dir", str(tmp_path / "other"))
    assert (code, result["orca"], orca.calls) == (20, "skipped_state_dir", [])


def test_orca_window_keeps_high_and_never_regresses(home, orca, monkeypatch, capsys):
    orca.output = orca_output(used=96)
    assert run_check(monkeypatch, capsys)[1]["state"] == "PAUSED_QUOTA"
    later = NOW + 60
    orca.output = orca_output(used=40, reset_ms=(RESET + 60) * 1000,
                              updated_ms=later * 1000)
    assert run_check(monkeypatch, capsys, later)[1]["state"] == "PAUSED_QUOTA"
    saved = guard.read_json(home / "sessions" / "orca.json")
    assert saved["window"] == {"used_percentage": 96, "resets_at": RESET + 60}
    assert saved["source_at"] == later
    older = later + 60
    orca.output = orca_output(used=3, reset_ms=(NOW - 3 * 3600) * 1000,
                              updated_ms=older * 1000)
    code, result = run_check(monkeypatch, capsys, older)
    assert (code, result["state"], result["orca"]) == (10, "PAUSED_QUOTA", "fetched")
    assert guard.read_json(home / "sessions" / "orca.json")["window"]["used_percentage"] == 96


def test_new_orca_window_replaces_old(home, orca, monkeypatch, capsys):
    orca.output = orca_output(used=96)
    run_check(monkeypatch, capsys)
    later = RESET + 600
    orca.output = orca_output(used=2, reset_ms=(later + 18000) * 1000,
                              updated_ms=later * 1000)
    code, result = run_check(monkeypatch, capsys, later)
    assert (code, result["state"], result["used_percentage"]) == (0, "READY", 2)


def test_statusline_does_not_run_orca(home, orca, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps({
        "session_id": "a", "rate_limits": {"five_hour": {
            "used_percentage": 12, "resets_at": RESET}}})))
    monkeypatch.setattr(guard.time, "time", lambda: NOW)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "statusline"])
    assert guard.main() == 0
    assert capsys.readouterr().out.strip() == "5h 12% READY"
    assert orca.calls == []


def test_concurrent_higher_value_is_not_lost(home, orca, monkeypatch, capsys):
    """Another check saves 96% while this one's Orca call (7%) is still running."""
    def run_while_another_check_saves(cmd: list[str], **kwargs) -> SimpleNamespace:
        guard.atomic_json(home / "sessions" / "orca.json", {
            "schema": 1, "source": "orca", "observed_at": NOW, "source_at": NOW - 10,
            "window": {"used_percentage": 96, "resets_at": RESET}})
        return SimpleNamespace(returncode=0, stdout=json.dumps(orca_output(used=7)),
                               stderr="")

    monkeypatch.setattr(guard.subprocess, "run", run_while_another_check_saves)
    code, result = run_check(monkeypatch, capsys)
    assert (code, result["state"], result["used_percentage"]) == (10, "PAUSED_QUOTA", 96)
    saved = guard.read_json(home / "sessions" / "orca.json")
    assert (saved["window"]["used_percentage"], saved["source_at"]) == (96, NOW - 10)


def test_file_lock_excludes_other_holders(tmp_path):
    """A second holder (another handle, as another process would use) waits."""
    events: list[str] = []
    held = threading.Event()

    def other() -> None:
        held.wait(5)
        with guard.file_lock(tmp_path / "orca.lock"):
            events.append("other")

    thread = threading.Thread(target=other)
    thread.start()
    with guard.file_lock(tmp_path / "orca.lock"):
        held.set()
        time.sleep(0.3)
        events.append("first")
    thread.join(15)
    assert events == ["first", "other"]


@pytest.mark.parametrize("setup,status", [
    ({"found": False}, "not_found"), ({"returncode": 1}, "failed"),
    ({"output": "not json"}, "invalid"),
    ({"output": orca_error_output(**STALE_TOKEN)}, "error")])
@pytest.mark.parametrize("saved,local,expected", [
    (7, None, ("UNKNOWN", None)),
    (7, 10, ("READY", 10)),
    (96, 10, ("PAUSED_QUOTA", 96))])
def test_unreadable_orca_never_makes_saved_value_ready(home, orca, monkeypatch, capsys,
                                                       setup, status, saved, local,
                                                       expected):
    """A saved Orca value still latches high usage, but only a fresh read makes READY."""
    guard.atomic_json(home / "sessions" / "orca.json", {
        "schema": 1, "source": "orca", "observed_at": NOW - 31, "source_at": NOW - 60,
        "window": {"used_percentage": saved, "resets_at": RESET}})
    if local is not None:
        record_local(home, local)
    for key, value in setup.items():
        setattr(orca, key, value)
    _, result = run_check(monkeypatch, capsys)
    assert (result["state"], result.get("used_percentage"), result["orca"]) == (
        *expected, status)
