"""Tests that THRESHOLD and UNKNOWN_RETRY_MINUTES come from config.conf,
config.local.conf overrides them, and --threshold overrides THRESHOLD.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys

import pytest


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "quota_guard.py"
spec = importlib.util.spec_from_file_location("quota_guard_config", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

NOW = 1800001002
RETRY = "UNKNOWN_RETRY_MINUTES=5\n"
NO_WAKE = {"wake_at", "wake_local", "cron", "threshold", "orca"}


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "config.conf"
    monkeypatch.setattr(guard, "CONFIG_FILE", path)
    return path


def run_check(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
              state: Path, *extra: str, used: float = 90) -> tuple[int, dict]:
    if used is not None:
        guard.record(state, {"session_id": "a", "rate_limits": {
            "five_hour": {"used_percentage": used, "resets_at": NOW + 4000}}}, NOW - 1)
    monkeypatch.setattr(guard.time, "time", lambda: NOW)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "check", "--state-dir", str(state), *extra])
    code = guard.main()
    return code, json.loads(capsys.readouterr().out)


def test_shipped_config_sets_threshold_and_retry() -> None:
    assert guard.CONFIG_FILE == SKILL_DIR / "config.conf"
    threshold, retry = guard.load_config()
    assert 0 < threshold <= 100
    assert retry == 5


def test_script_holds_no_default_threshold_or_retry() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"\b95\b", source)
    assert not re.search(r"\b900\b", source)


@pytest.mark.parametrize("threshold,code,state", [(90, 10, "PAUSED_QUOTA"), (91, 0, "READY")])
def test_config_threshold_decides_state(tmp_path, config, monkeypatch, capsys,
                                        threshold, code, state) -> None:
    config.write_text(f"# comment\n\nTHRESHOLD={threshold}\n{RETRY}", encoding="utf-8")
    result_code, result = run_check(monkeypatch, capsys, tmp_path / "state")
    assert (result_code, result["state"], result["threshold"]) == (code, state, threshold)


def test_option_overrides_config(tmp_path, config, monkeypatch, capsys) -> None:
    config.write_text(f"THRESHOLD=91\n{RETRY}", encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state", "--threshold", "80")
    assert (code, result["state"], result["threshold"]) == (10, "PAUSED_QUOTA", 80)


def test_option_still_requires_valid_config(tmp_path, config, monkeypatch, capsys) -> None:
    config.write_text("THRESHOLD=95\nUNKNOWN_RETRY_MINUTES=0\n", encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state", "--threshold", "90")
    assert (code, result["state"]) == (20, "UNKNOWN")
    assert result["reason"] == (f"{config}: line 2: UNKNOWN_RETRY_MINUTES must be a "
                                "positive integer")
    assert not NO_WAKE & result.keys()


def test_crlf_config_is_accepted(tmp_path, config, monkeypatch, capsys) -> None:
    config.write_bytes(b"THRESHOLD=90\r\nUNKNOWN_RETRY_MINUTES=5\r\n")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state")
    assert (code, result["threshold"]) == (10, 90)


@pytest.mark.parametrize("retry,content", [
    (5, None), (20, "UNKNOWN_RETRY_MINUTES=20\n")])
@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_unknown_wake_follows_retry_minutes(tmp_path, monkeypatch, capsys, provider,
                                            retry, content) -> None:
    """The shipped config.conf schedules UNKNOWN 5 minutes ahead; local overrides it."""
    local = tmp_path / "config.local.conf"
    monkeypatch.setattr(guard, "CONFIG_FILE", tmp_path / "config.conf")
    (tmp_path / "config.conf").write_text(
        (SKILL_DIR / "config.conf").read_text(encoding="utf-8"), encoding="utf-8")
    if content is not None:
        local.write_text(content, encoding="utf-8")

    def no_limits() -> dict:
        raise OSError("app-server unavailable")

    monkeypatch.setattr(guard, "read_codex_limits", no_limits)
    code, result = run_check(monkeypatch, capsys, tmp_path / "state",
                             "--provider", provider, used=None)
    assert (code, result["state"]) == (20, "UNKNOWN")
    assert {key: result[key] for key in ("wake_at", "wake_local", "cron")} == \
        guard.wakeup(NOW + retry * 60)


@pytest.mark.parametrize("content,reason", [
    (None, "{path}: cannot read"),
    ("", "{path}: missing key: THRESHOLD"),
    ("# THRESHOLD=95\n" + RETRY, "{path}: missing key: THRESHOLD"),
    ("THRESHOLD=95\n", "{path}: missing key: UNKNOWN_RETRY_MINUTES"),
    ("OTHER=1\n", "{path}: line 1: unknown key: OTHER"),
    ("THRESHOLD=90\nTHRESHOLD=91\n", "{path}: line 2: duplicate key: THRESHOLD"),
    ("\nTHRESHOLD=\n", "{path}: line 2: empty value for THRESHOLD"),
    ("THRESHOLD\n", "{path}: line 1: expected KEY=value"),
    ("THRESHOLD=abc\n" + RETRY, "{path}: line 1: THRESHOLD must be a number in (0,100]"),
    ("THRESHOLD=0\n" + RETRY, "{path}: line 1: THRESHOLD must be a number in (0,100]"),
    ("THRESHOLD=-5\n" + RETRY, "{path}: line 1: THRESHOLD must be a number in (0,100]"),
    ("THRESHOLD=100.1\n" + RETRY, "{path}: line 1: THRESHOLD must be a number in (0,100]"),
    ("THRESHOLD=nan\n" + RETRY, "{path}: line 1: THRESHOLD must be a number in (0,100]"),
    ("# c\nTHRESHOLD=inf\n" + RETRY,
     "{path}: line 2: THRESHOLD must be a number in (0,100]"),
    *[(f"THRESHOLD=95\nUNKNOWN_RETRY_MINUTES={value}\n",
       "{path}: line 2: UNKNOWN_RETRY_MINUTES must be a positive integer")
      for value in ("0", "1.5", "abc", "-1", "+5")]])
@pytest.mark.parametrize("extra", [(), ("--threshold", "90")])
def test_missing_or_invalid_config_is_unknown(tmp_path, config, monkeypatch, capsys,
                                              content, reason, extra) -> None:
    if content is not None:
        config.write_text(content, encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state", *extra)
    assert code == 20
    assert result == {
        "state": "UNKNOWN", "reason": reason.format(path=config),
        "checkpoint_dir": str(tmp_path / "state" / "checkpoints"),
        "local_retry_seconds": guard.LOCAL_RETRY_SECONDS}


def test_local_config_overrides_threshold(tmp_path, config, monkeypatch, capsys) -> None:
    config.write_text(f"THRESHOLD=95\n{RETRY}", encoding="utf-8")
    config.with_name("config.local.conf").write_text("# personal\n  THRESHOLD = 90 \n",
                                                      encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state")
    assert (code, result["state"], result["threshold"]) == (10, "PAUSED_QUOTA", 90)


def test_option_overrides_local_config(tmp_path, config, monkeypatch, capsys) -> None:
    config.write_text(f"THRESHOLD=95\n{RETRY}", encoding="utf-8")
    config.with_name("config.local.conf").write_text("THRESHOLD=80\n", encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state", "--threshold", "91")
    assert (code, result["threshold"]) == (0, 91)


@pytest.mark.parametrize("content,reason", [
    ("OTHER=1\n", "line 1: unknown key: OTHER"),
    ("THRESHOLD=90\nTHRESHOLD=91\n", "line 2: duplicate key: THRESHOLD"),
    ("THRESHOLD= \n", "line 1: empty value for THRESHOLD"),
    ("THRESHOLD=101\n", "line 1: THRESHOLD must be a number in (0,100]"),
    ("UNKNOWN_RETRY_MINUTES=0\n", "line 1: UNKNOWN_RETRY_MINUTES must be a positive integer")])
def test_invalid_local_config_is_unknown(tmp_path, config, monkeypatch, capsys,
                                         content, reason) -> None:
    config.write_text(f"THRESHOLD=95\n{RETRY}", encoding="utf-8")
    local = config.with_name("config.local.conf")
    local.write_text(content, encoding="utf-8")
    code, result = run_check(monkeypatch, capsys, tmp_path / "state")
    assert (code, result["state"], result["reason"]) == (20, "UNKNOWN", f"{local}: {reason}")
    assert not NO_WAKE & result.keys()


def test_missing_config_fails_codex_without_reading_limits(tmp_path, config, monkeypatch,
                                                           capsys) -> None:
    monkeypatch.setattr(guard, "read_codex_limits",
                        lambda: pytest.fail("must not read limits without a config"))
    monkeypatch.setattr(guard.time, "time", lambda: NOW)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "check", "--provider", "codex",
                                      "--state-dir", str(tmp_path)])
    assert guard.main() == 20
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "state": "UNKNOWN", "reason": f"{config}: cannot read", "provider": "codex",
        "checkpoint_dir": str(tmp_path / "checkpoints"),
        "local_retry_seconds": guard.LOCAL_RETRY_SECONDS}


def test_missing_config_does_not_run_orca(tmp_path, config, monkeypatch, capsys) -> None:
    monkeypatch.setattr(guard, "fetch_orca",
                        lambda root, now: pytest.fail("must not run Orca without a config"))
    monkeypatch.setattr(guard.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(guard.time, "time", lambda: NOW)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "check"])
    assert guard.main() == 20
    assert not NO_WAKE & json.loads(capsys.readouterr().out).keys()
