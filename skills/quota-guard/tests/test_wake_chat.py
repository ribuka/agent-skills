"""Tests for `wake-chat`, which wakes an Orca chat with `orca agent send`.

Orca is always a fake (`subprocess.run` is patched).

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "quota_guard.py"
spec = importlib.util.spec_from_file_location("quota_guard_wake_chat", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

ORCA = "C:/fake/orca.exe"
UUID = "41afe71f-ba65-49ce-9bf8-ea571b9d76ee"
SESSION = f"orca_session_id:{UUID}"
TEXT = 'Resume the existing Run run_1; checkpoint "C:/a b/coordinator.md"'


def accepted(session_id: str = UUID, status: str = "accepted") -> dict:
    """The shape Orca 1.4.291 prints for `agent send --json`, trimmed."""
    return {"id": "x", "ok": True, "result": {
        "status": status,
        "receipt": {"v": 1, "kind": "chat", "orcaSessionId": session_id,
                    "requestId": "r", "delivery": "admitted_submitted"},
        "mutation": {"requestId": "r", "replayed": False}}}


class FakeOrca:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, stdout: object, returncode: int = 0,
                 error: BaseException | None = None) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.stdout = stdout if isinstance(stdout, str) else json.dumps(stdout)
        self.returncode = returncode
        self.error = error
        monkeypatch.setattr(guard.subprocess, "run", self.run)

    def run(self, cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append((cmd, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, "")


def test_accepted_send_to_the_same_chat_is_sent(monkeypatch, capsys):
    orca = FakeOrca(monkeypatch, accepted())
    assert guard.wake_chat(SESSION, TEXT, ORCA) == 1
    assert json.loads(capsys.readouterr().out) == {"sent": True}
    command, kwargs = orca.calls[0]
    assert command == [ORCA, "agent", "send", SESSION, TEXT, "--json"]
    assert kwargs["timeout"] == guard.AGENT_SEND_TIMEOUT_SECONDS
    assert "shell" not in kwargs


def test_receipt_with_prefixed_session_matches(monkeypatch, capsys):
    FakeOrca(monkeypatch, accepted(session_id=SESSION))
    assert guard.wake_chat(SESSION, TEXT, ORCA) == 1
    assert json.loads(capsys.readouterr().out) == {"sent": True}


@pytest.mark.parametrize("stdout, returncode, error", [
    (accepted(session_id="00000000-0000-4000-8000-000000000000"), 0,
     "accepted by session 00000000-0000-4000-8000-000000000000, not " + UUID),
    (accepted(session_id=""), 0, f"accepted by session unknown, not {UUID}"),
    (accepted(status="queued"), 0, "status 'queued', not accepted"),
    ({"ok": False, "error": {"code": "agent_unknown", "message": "No agent"}}, 0,
     "agent_unknown"),
    ({"ok": False}, 1, "not ok"),
    ("not json", 1, "agent send exited 1 without a JSON reply"),
    ("[]", 0, "agent send exited 0 without a JSON reply"),
    ({"ok": True, "result": None}, 0, "status None, not accepted"),
])
def test_anything_but_an_accepted_send_to_that_chat_is_not_sent(
        monkeypatch, capsys, stdout: object, returncode: int, error: str):
    FakeOrca(monkeypatch, stdout, returncode)
    assert guard.wake_chat(SESSION, TEXT, ORCA) == 1
    assert json.loads(capsys.readouterr().out) == {"sent": False, "error": error}


@pytest.mark.parametrize("error", [FileNotFoundError("orca"),
                                   subprocess.TimeoutExpired("orca", 60)])
def test_send_that_cannot_run_still_skips_agent(monkeypatch, capsys, error):
    FakeOrca(monkeypatch, "", error=error)
    assert guard.wake_chat(SESSION, TEXT, ORCA) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["sent"] is False
    assert result["error"].startswith("agent send did not run:")


def test_cli_wake_chat_exits_one(monkeypatch, capsys):
    orca = FakeOrca(monkeypatch, accepted())
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "wake-chat", "--orca", ORCA,
                                      "--session", SESSION, "--text", TEXT])
    assert guard.main() == 1
    assert json.loads(capsys.readouterr().out) == {"sent": True}
    assert orca.calls[0][0][1:4] == ["agent", "send", SESSION]


@pytest.mark.parametrize("missing", ["--orca", "--session", "--text"])
def test_cli_wake_chat_requires_every_argument(monkeypatch, missing):
    argv = {"--orca": ORCA, "--session": SESSION, "--text": TEXT}
    argv.pop(missing)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "wake-chat",
                                      *[item for pair in argv.items() for item in pair]])
    with pytest.raises(SystemExit) as exc:
        guard.main()
    assert exc.value.code == 2
