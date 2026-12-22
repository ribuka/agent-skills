"""Tests for ask_user.py, using a fake command runner.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import shlex
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ask_user.py"
ORCA = "/opt/orca/bin/orca"
RUN = "run_f64e58c5c8b2"
QUESTION = {
    "question": "PR #97 の \"レビュー\" が上限です。\n`$HOME` {x} どうしますか？",
    "header": "PR #97",
    "options": [{"label": "仕切り直す", "description": "Issue を直してやり直す"},
                {"label": "止める", "description": "PR を開いたまま終える"}],
}


def ok(result: dict) -> tuple[int, str]:
    return 0, json.dumps({"id": "x", "ok": True, "result": result})


def failed(code: str) -> tuple[int, str]:
    return 1, json.dumps({"id": "x", "ok": False, "error": {"code": code, "message": code}})


def launched(kind: str = "structured", delivery: str = "journaled") -> tuple[int, str]:
    outcome = {"kind": kind, "handle": "term_9"}
    if kind == "structured":
        outcome["sessionId"] = "chat-new"
    return ok({"outcome": outcome, "prompt": {"outcome": delivery}})


def listed(state: str) -> tuple[int, str]:
    return ok({"agents": [{"orcaSessionId": None, "state": "done"},
                          {"orcaSessionId": "chat-old", "state": state}]})


@pytest.fixture
def ask(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("ask_user", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.calls = []
    module.replies = {"launch": launched(), "send": ok({"kind": "chat"}),
                      "list": listed("done"), "close": ok({})}

    def fake_run(cmd: list[str], timeout_seconds: float) -> tuple[int, str]:
        assert timeout_seconds == 60
        assert cmd[0] == ORCA and cmd[-1] == "--json"
        module.calls.append(cmd)
        return module.replies[cmd[2]]

    monkeypatch.setattr(module, "run_stdout", fake_run)
    return module


@pytest.fixture
def run(ask, tmp_path):
    def call(*extra: str, content: object = None, question_id: str = "q1", run_id: str = RUN) -> int:
        path = tmp_path / "question.json"
        text = content if isinstance(content, str) else json.dumps(
            [QUESTION] if content is None else content, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")
        return ask.main(["--orca", ORCA, "--run", run_id, "--id", question_id,
                         "--questions-file", str(path), *extra])
    return call


def option(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1]


def commands(ask: ModuleType) -> list[str]:
    return [cmd[2] for cmd in ask.calls]


def test_starts_a_claude_chat_in_this_worktree(ask, run, capsys) -> None:
    assert run() == 0
    assert capsys.readouterr().out == "question-chat: started chat-new\n"
    (cmd,) = ask.calls
    assert cmd[1:3] == ["agent", "launch"]
    assert [option(cmd, name) for name in ("--agent", "--surface", "--model", "--worktree")] == [
        "claude", "chat", "haiku", "current"]


def sent_command(prompt: str) -> list[str]:
    (line,) = [line for line in prompt.splitlines() if " orchestration send " in line]
    return shlex.split(line)


def test_prompt_carries_the_questions_unchanged_and_the_reply_command(ask, run, tmp_path) -> None:
    second = {**QUESTION, "question": "2 問目"}
    assert run(content=[QUESTION, second], question_id="q12") == 0
    prompt = option(ask.calls[0], "--prompt")
    sent = json.loads(prompt[prompt.index("[\n"):prompt.index("\n]") + 2])
    assert sent == [{**QUESTION, "multiSelect": False}, {**second, "multiSelect": False}]
    answer_file = (tmp_path.resolve() / "question-answer.txt").as_posix()
    assert f"\n{answer_file}\n" in prompt
    assert sent_command(prompt) == [
        ORCA, "orchestration", "send", "--to", f"run:{RUN}", "--type", "handoff",
        "--subject", "question-answer q12", "--body-file", answer_file, "--json"]


def test_answer_never_passes_through_the_shell(ask) -> None:
    prompt = ask.build_prompt(ORCA, RUN, "q1", [], Path("/r/a.txt"))
    assert "<<" not in prompt
    assert "<answer>" not in " ".join(sent_command(prompt))


def test_paths_work_in_the_chats_bash(ask) -> None:
    prompt = ask.build_prompt("C:\\Program Files\\orca.exe", RUN, "q1", [], Path("/r $x/a.txt"))
    command = sent_command(prompt)
    assert command[0] == "C:/Program Files/orca.exe"
    assert command[command.index("--body-file") + 1] == "/r $x/a.txt"


def test_reuses_an_idle_chat(ask, run, capsys) -> None:
    assert run("--reuse", "chat-old") == 0
    assert capsys.readouterr().out == "question-chat: reused chat-old\n"
    assert commands(ask) == ["list", "send"]
    assert ask.calls[1][3] == "chat-old"
    assert "question-answer q1" in ask.calls[1][4]


@pytest.mark.parametrize(("replies", "expected"), [
    ({"list": listed("waiting")}, ["list", "launch"]),
    ({"list": ok({"agents": []})}, ["list", "launch"]),
    ({"list": failed("runtime_unavailable")}, ["list", "launch"]),
    ({"send": failed("refused")}, ["list", "send", "launch"]),
])
def test_starts_a_new_chat_when_the_old_one_cannot_take_it(ask, run, capsys, replies,
                                                          expected) -> None:
    ask.replies.update(replies)
    assert run("--reuse", "chat-old") == 0
    assert capsys.readouterr().out == "question-chat: started chat-new\n"
    assert commands(ask) == expected


def test_closes_a_terminal_started_instead_of_a_chat(ask, run, capsys) -> None:
    ask.replies["launch"] = launched("terminal", "handed-to-terminal")
    assert run() == 1
    assert capsys.readouterr().out == "error: agent launch started a terminal instead of a chat\n"
    assert ask.calls[1][1:] == ["terminal", "close", "--terminal", "term_9", "--tab", "--json"]


def test_names_a_terminal_it_could_not_close(ask, run, capsys) -> None:
    ask.replies.update(launch=launched("terminal"), close=failed("busy"))
    assert run() == 1
    out = capsys.readouterr().out
    assert out.startswith("error: ") and "term_9" in out and "still open" in out


@pytest.mark.parametrize("reply", [
    failed("runtime_unavailable"), (124, ""), (0, "[]"), ok({}),
    ok({"outcome": {"kind": "structured"}}), launched(delivery="failed"),
])
def test_reports_a_chat_that_did_not_start(ask, run, capsys, reply) -> None:
    ask.replies["launch"] = reply
    assert run() == 1
    out = capsys.readouterr().out
    assert out.startswith("error: ") and "question-chat:" not in out


@pytest.mark.parametrize("content", [
    "not json", {}, [], [QUESTION] * 5, ["text"],
    [{**QUESTION, "question": " "}], [{**QUESTION, "header": 1}],
    [{**QUESTION, "options": None}], [{**QUESTION, "options": QUESTION["options"][:1]}],
    [{**QUESTION, "options": QUESTION["options"] * 3}],
    [{**QUESTION, "options": [{"label": "A", "description": ""}, *QUESTION["options"]]}],
])
def test_invalid_questions_run_nothing(ask, run, content) -> None:
    with pytest.raises(SystemExit) as raised:
        run(content=content)
    assert raised.value.code == 2
    assert ask.calls == []


@pytest.mark.parametrize("arguments", [{"question_id": "1"}, {"question_id": "q1\n"},
                                       {"run_id": "run_1; rm x"}, {"run_id": "term_1"}])
def test_invalid_arguments_run_nothing(ask, run, arguments) -> None:
    with pytest.raises(SystemExit) as raised:
        run(**arguments)
    assert raised.value.code == 2
    assert ask.calls == []


def test_missing_questions_file_runs_nothing(ask, tmp_path) -> None:
    with pytest.raises(SystemExit) as raised:
        ask.main(["--orca", ORCA, "--run", RUN, "--id", "q1",
                  "--questions-file", str(tmp_path / "none.json")])
    assert raised.value.code == 2
    assert ask.calls == []
