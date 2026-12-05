"""Tests for question_status.py, using a fake command runner.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "question_status.py"
ORCA = "/opt/orca/bin/orca"


def load_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("question_status", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ok(result: dict) -> tuple[int, str]:
    return 0, json.dumps({"id": "x", "ok": True, "result": result})


def failed(code: str) -> tuple[int, str]:
    return 1, json.dumps({"id": "x", "ok": False, "error": {"code": code, "message": code}})


@pytest.fixture
def qs(monkeypatch: pytest.MonkeyPatch):
    module = load_module(monkeypatch)
    calls: list[list[str]] = []
    module.reply = ok({"terminal": {"handle": "term_1"}})

    def fake_run(cmd: list[str], timeout_seconds: float) -> tuple[int, str]:
        assert timeout_seconds == 60
        calls.append(cmd)
        return module.reply

    monkeypatch.setattr(module, "run_stdout", fake_run)
    module.calls = calls
    return module


def option(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1]


def test_start_opens_terminal_in_current_worktree_running_hold(qs, capsys) -> None:
    code = qs.main(["start", "--orca", ORCA, "--title", "返事待ち: #124",
                    "--message", "#124 の判断待ち\n返信例: 1: A"])
    assert code == 0
    assert capsys.readouterr().out == "question-status: started term_1\n"
    (cmd,) = qs.calls
    assert cmd[:3] == [ORCA, "terminal", "create"]
    assert option(cmd, "--worktree") == "current"
    assert option(cmd, "--title") == "返事待ち: #124"
    assert cmd[-1] == "--json"
    command = option(cmd, "--command")
    assert command.startswith(f'uv run --no-project "{SCRIPT.as_posix()}" hold --message-b64 ')
    encoded = command.rsplit(" ", 1)[1]
    assert base64.b64decode(encoded).decode("utf-8") == "#124 の判断待ち 返信例: 1: A"


@pytest.mark.parametrize("reply", [failed("runtime_unavailable"), (1, "not json"),
                                   ok({"terminal": {}})])
def test_start_reports_failure_without_handle(qs, capsys, reply) -> None:
    qs.reply = reply
    assert qs.main(["start", "--orca", ORCA, "--title", "t", "--message", "m"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("error: ")
    assert "question-status" not in out


def test_start_rejects_blank_text(qs) -> None:
    with pytest.raises(SystemExit) as raised:
        qs.main(["start", "--orca", ORCA, "--title", " \n ", "--message", "m"])
    assert raised.value.code == 2
    assert qs.calls == []


def test_message_is_cut_to_orca_limit_on_a_character_boundary(qs) -> None:
    message = qs.clean_message("あ" * 1000)
    assert len(message.encode("utf-8")) <= 2048
    assert message == "あ" * 682


def test_stop_closes_the_whole_tab(qs, capsys) -> None:
    qs.reply = ok({"close": {"handle": "term_1", "ptyKilled": True}})
    assert qs.main(["stop", "--orca", ORCA, "--terminal", "term_1"]) == 0
    assert capsys.readouterr().out == "question-status: stopped term_1\n"
    assert qs.calls == [[ORCA, "terminal", "close", "--terminal", "term_1", "--tab", "--json"]]


def test_stop_of_unknown_handle_is_gone(qs, capsys) -> None:
    qs.reply = failed("terminal_handle_stale")
    assert qs.main(["stop", "--orca", ORCA, "--terminal", "term_1"]) == 0
    assert capsys.readouterr().out == "question-status: gone term_1\n"


def test_stop_reports_other_failures(qs, capsys) -> None:
    qs.reply = failed("runtime_unavailable")
    assert qs.main(["stop", "--orca", ORCA, "--terminal", "term_1"]) == 1
    assert capsys.readouterr().out == "error: terminal close failed: runtime_unavailable\n"


def test_hold_reports_blocked_then_clears_on_interrupt(qs, capsys, monkeypatch) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(qs.time, "sleep", interrupt)
    encoded = base64.b64encode("#124 の判断待ち".encode("utf-8")).decode("ascii")
    assert qs.main(["hold", "--message-b64", encoded]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"\x1b]7501;state=blocked:msg={encoded}\x1b\\")
    assert "#124 の判断待ち" in out
    assert out.endswith("\x1b]7501;state=clear\x1b\\")
