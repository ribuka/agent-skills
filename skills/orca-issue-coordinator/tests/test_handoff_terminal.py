"""Tests for handoff_to_terminal.py, using fake launch and Codex app-server processes.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "handoff_to_terminal.py"
ORCA = os.path.abspath("/opt/orca/bin/orca")
CODEX = os.path.abspath("/opt/codex/bin/codex")
WORKTREE = "f8529268-b979-4bf9-9269-a3d795e7c253::C:/repos/agent-skills"
PROMPT = "/orca-issue-coordinator 74~92 直列"
THREAD = "01a23e25-108d-7f92-b512-09343d258fff"


def load_module():
    spec = importlib.util.spec_from_file_location("handoff_to_terminal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def launched(kind: str = "terminal", handle: str | None = "term_abc",
             prompt_outcome: str | None = "journaled") -> tuple[int, str, str]:
    outcome: dict = {"kind": kind}
    if handle is not None:
        outcome["handle"] = handle
    result: dict = {"outcome": outcome, "worktreeId": WORKTREE, "operationId": "op-1"}
    if prompt_outcome is not None:
        result["prompt"] = {"delivery": "submit", "outcome": prompt_outcome}
    return 0, json.dumps({"ok": True, "result": result}), ""


def failed(operation: str | None = None, message: str = "launch reply lost") -> tuple[int, str, str]:
    error: dict = {"code": "launch_failed", "message": message}
    if operation is not None:
        error["data"] = {"operationId": operation}
    return 1, json.dumps({"ok": False, "error": error}), ""


class FakeAppServer:
    """A Codex app-server whose stdout yields prepared lines (or blocks forever)."""

    def __init__(self, lines: list[str] | None) -> None:
        self.stdin = io.StringIO()
        self.lines = lines
        self.killed = False
        self.blocker = threading.Event()

    @property
    def stdout(self):
        if self.lines is None:
            self.blocker.wait()
            return iter(())
        return iter(self.lines)

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def poll(self) -> int | None:
        return 0

    def kill(self) -> None:
        self.killed = True

    def sent(self) -> list[dict]:
        text = self.stdin.getvalue() if not self.stdin.closed else self.written
        return [json.loads(line) for line in text.splitlines()]


def rpc(request_id: int, result: object = None, error: object = None) -> str:
    message: dict = {"id": request_id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return json.dumps(message) + "\n"


@pytest.fixture
def ho(monkeypatch: pytest.MonkeyPatch):
    module = load_module()
    launches: list[list[str]] = []
    replies: list[tuple[int, str, str]] = [launched()]

    def fake_run_launch(cmd: list[str]) -> tuple[int, str, str]:
        launches.append(cmd)
        return replies.pop(0)

    servers: list[FakeAppServer] = []

    def fake_popen(cmd: list[str], **kwargs: object) -> FakeAppServer:
        assert cmd == [CODEX, "app-server"]
        server = FakeAppServer(module.app_server_lines)
        # Keep what was written even after stop() closes stdin.
        original_close = server.stdin.close

        def close() -> None:
            server.written = server.stdin.getvalue()
            original_close()

        server.stdin.close = close
        servers.append(server)
        return server

    executables = {"orca": ORCA, ORCA: ORCA, "codex": CODEX}
    monkeypatch.setattr(module.shutil, "which", executables.get)
    monkeypatch.setattr(module, "run_launch", fake_run_launch)
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)
    monkeypatch.delenv("CLAUDE_EFFORT", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    module.launches = launches
    module.replies = replies
    module.servers = servers
    module.app_server_lines = [rpc(1, {}), rpc(2, {"thread": {
        "id": THREAD, "model": "gpt-6.2-sol", "reasoningEffort": "low"}})]
    return module


def args(agent: str = "claude", *extra: str) -> list[str]:
    return ["--orca", ORCA, "--agent", agent, "--worktree", WORKTREE, "--prompt", PROMPT, *extra]


def launch_cmd(agent: str, model: str, effort: str | None) -> list[str]:
    cmd = [ORCA, "agent", "launch", "--agent", agent, "--worktree", f"id:{WORKTREE}",
           "--surface", "terminal", "--focus", "--prompt", PROMPT, "--model", model]
    if effort:
        cmd += ["--effort", effort]
    return [*cmd, "--json"]


def test_explicit_model_and_effort(ho, capsys: pytest.CaptureFixture[str],
                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_EFFORT", "low")
    assert ho.main(args("claude", "--model", "claude-opus-5-5", "--effort", "xhigh")) == 0
    assert ho.launches == [launch_cmd("claude", "claude-opus-5-5", "xhigh")]
    assert capsys.readouterr().out.splitlines() == [
        "handoff: launched",
        "terminal: term_abc",
        "model: claude-opus-5-5",
        "effort: xhigh",
        "model-source: chat",
        "prompt: confirmed",
    ]


def test_claude_effort_comes_from_claude_effort(ho, capsys: pytest.CaptureFixture[str],
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_EFFORT", " high ")
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 0
    assert ho.launches == [launch_cmd("claude", "claude-opus-5-5", "high")]
    assert "effort: high" in capsys.readouterr().out


@pytest.mark.parametrize("value", [None, "", "  "])
def test_claude_without_effort_passes_model_only(ho, capsys: pytest.CaptureFixture[str],
                                                 monkeypatch: pytest.MonkeyPatch,
                                                 value: str | None) -> None:
    if value is not None:
        monkeypatch.setenv("CLAUDE_EFFORT", value)
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 0
    assert ho.launches == [launch_cmd("claude", "claude-opus-5-5", None)]
    assert "effort: default" in capsys.readouterr().out


def test_claude_without_model_needs_model(ho, capsys: pytest.CaptureFixture[str]) -> None:
    assert ho.main(args("claude")) == 3
    assert capsys.readouterr().out.startswith("need-model: no --model was given for claude")
    assert ho.launches == []


def test_effort_without_model_is_an_error(ho, capsys: pytest.CaptureFixture[str]) -> None:
    assert ho.main(args("codex", "--effort", "low")) == 1
    assert capsys.readouterr().out == "error: --effort requires --model\n"
    assert ho.launches == []
    assert ho.servers == []


def test_codex_model_and_effort_come_from_thread_read(ho, capsys: pytest.CaptureFixture[str],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    assert ho.main(args("codex")) == 0
    assert ho.launches == [launch_cmd("codex", "gpt-6.2-sol", "low")]
    sent = ho.servers[0].sent()
    assert [m.get("method") for m in sent] == ["initialize", "initialized", "thread/read"]
    assert sent[2]["params"] == {"threadId": THREAD}
    out = capsys.readouterr().out
    assert "model: gpt-6.2-sol\neffort: low\nmodel-source: chat\n" in out


def test_codex_null_effort_passes_model_only(ho, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    ho.app_server_lines = [rpc(1, {}), rpc(2, {"thread": {"model": "gpt-6.2-sol",
                                                          "reasoningEffort": None}})]
    assert ho.main(args("codex")) == 0
    assert ho.launches == [launch_cmd("codex", "gpt-6.2-sol", None)]


def test_codex_user_values_skip_thread_read(ho, capsys: pytest.CaptureFixture[str],
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    assert ho.main(args("codex", "--model", "gpt-6.2-sol", "--effort", "high",
                        "--model-source", "user")) == 0
    assert ho.servers == []
    assert ho.launches == [launch_cmd("codex", "gpt-6.2-sol", "high")]
    assert "model-source: user" in capsys.readouterr().out


@pytest.mark.parametrize(("thread_env", "lines", "reason"), [
    (None, None, "CODEX_THREAD_ID is not set"),
    (THREAD, [rpc(1, {}), rpc(2, error={"code": -32600, "message": "thread not found"})],
     "returned an error"),
    (THREAD, [rpc(1, {}), rpc(2, {"thread": {"model": None}})], "returned no model"),
    (THREAD, [rpc(1, {}), rpc(2, {})], "returned no thread"),
    (THREAD, [rpc(1, {})], "exited before replying"),
    (THREAD, "block", "did not reply within"),
])
def test_codex_unknown_model_needs_model(ho, capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch,
                                         thread_env: str | None, lines: object,
                                         reason: str) -> None:
    if thread_env is not None:
        monkeypatch.setenv("CODEX_THREAD_ID", thread_env)
    if lines == "block":
        monkeypatch.setattr(ho, "APP_SERVER_TIMEOUT_SECONDS", 0.2)
        ho.app_server_lines = None
    elif lines is not None:
        ho.app_server_lines = lines
    assert ho.main(args("codex")) == 3
    out = capsys.readouterr().out
    assert out.startswith("need-model: ")
    assert reason in out
    assert ho.launches == []


def test_codex_not_installed_needs_model(ho, capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", THREAD)
    monkeypatch.setattr(ho.shutil, "which", {ORCA: ORCA}.get)
    assert ho.main(args("codex")) == 3
    assert "codex: command not found" in capsys.readouterr().out


@pytest.mark.parametrize(("reply", "detail"), [
    (launched(kind="structured"), "did not start a terminal"),
    (launched(handle=None), "did not start a terminal"),
    (launched(handle=" "), "did not start a terminal"),
    (failed(message="worktree not found"), "worktree not found"),
    ((2, "not json", "boom"), "failed (exit 2): not json\nboom"),
])
def test_failed_launch(ho, capsys: pytest.CaptureFixture[str], reply: tuple[int, str, str],
                       detail: str) -> None:
    ho.replies[:] = [reply]
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 1
    out = capsys.readouterr().out
    assert out.startswith("error: ")
    assert detail in out
    assert len(ho.launches) == 1


@pytest.mark.parametrize(("prompt_outcome", "expected"), [
    ("journaled", "confirmed"),
    ("settled", "confirmed"),
    ("unconfirmed", "unconfirmed"),
    ("failed", "unconfirmed"),
    ("skipped", "unconfirmed"),
    (None, "unconfirmed"),
])
def test_prompt_delivery(ho, capsys: pytest.CaptureFixture[str], prompt_outcome: str | None,
                         expected: str) -> None:
    ho.replies[:] = [launched(prompt_outcome=prompt_outcome)]
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 0
    assert capsys.readouterr().out.endswith(f"prompt: {expected}\n")
    assert len(ho.launches) == 1


def test_lost_reply_is_retried_once_with_operation_id(ho,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    ho.replies[:] = [failed(operation="op-42"), launched()]
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 0
    first = launch_cmd("claude", "claude-opus-5-5", None)
    assert ho.launches == [first, [*first, "--retry-launch", "op-42"]]
    assert "terminal: term_abc" in capsys.readouterr().out


def test_failed_retry_is_not_repeated(ho, capsys: pytest.CaptureFixture[str]) -> None:
    ho.replies[:] = [failed(operation="op-42"), failed(operation="op-43", message="still lost")]
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 1
    assert len(ho.launches) == 2
    assert capsys.readouterr().out == "error: still lost\n"


def test_failure_without_operation_id_is_not_retried(ho) -> None:
    ho.replies[:] = [failed()]
    assert ho.main(args("claude", "--model", "claude-opus-5-5")) == 1
    assert len(ho.launches) == 1


def test_unresolvable_orca_is_an_error(ho, capsys: pytest.CaptureFixture[str]) -> None:
    assert ho.main(["--orca", "orca-dev", "--agent", "claude", "--worktree", WORKTREE,
                    "--prompt", PROMPT, "--model", "claude-opus-5-5"]) == 1
    assert "cannot be resolved" in capsys.readouterr().out
    assert ho.launches == []


def test_run_launch_reports_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_module()

    def timeout(*_args: object, **_kwargs: object) -> None:
        raise module.subprocess.TimeoutExpired(cmd="orca", timeout=1)

    monkeypatch.setattr(module.subprocess, "run", timeout)
    code, stdout, stderr = module.run_launch([ORCA, "agent", "launch"])
    assert (code, stdout) == (124, "")
    assert "timed out" in stderr
