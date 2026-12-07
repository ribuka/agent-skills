"""Tests for check_preconditions.py, using a fake command runner.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_preconditions.py"
CHECKOUT = "/home/user/repos/agent-skills"
ORCA = os.path.abspath("/opt/orca/bin/orca")
AUTO_RELEASE = "orchestration.worker-auto-release.v1"
HEAD_SHA = "1234567890abcdef1234567890abcdef12345678"
DETACHED_AT = "2026-11-26 14:55:03 +0900"


def load_module():
    spec = importlib.util.spec_from_file_location("check_preconditions", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SESSION = "orca_session_id:1da39f47-f4b1-4b6c-809d-7ed96d4b939c"
WORKTREE = "f8529268-b979-4bf9-9269-a3d795e7c253::C:/repos/agent-skills"


def status_json(reachable: bool = True, capabilities: list[str] | None = None,
                caller: dict | None = None) -> str:
    runtime = {"reachable": reachable,
               "capabilities": [AUTO_RELEASE] if capabilities is None else capabilities}
    result: dict = {"runtime": runtime}
    if caller is not None:
        result["caller"] = caller
    return json.dumps({"ok": True, "result": result})


def place(**overrides: object) -> dict:
    return {"orcaSessionId": SESSION.split(":", 1)[1], "kind": "chat", "agent": "claude",
            "worktreeId": WORKTREE, "hostId": "local", **overrides}


def agent_show_json(kind: str = "chat", places: list | None = None, ok: bool = True) -> str:
    return json.dumps({"ok": ok, "result": {"orcaSessionId": SESSION, "kind": kind,
                                            "places": [place()] if places is None else places}})


AGENT_SEND_HELP = ("orca agent send\n\nUsage: orca agent send <id> <text> [--now] "
                   "[--retry-request <id>] [--json]\n\nSend a message to a chat agent\n")


@pytest.fixture
def cp(monkeypatch: pytest.MonkeyPatch):
    module = load_module()
    orca_responses: dict[str, tuple[int, str, str]] = {
        ORCA: (0, status_json(), ""), "agent send": (0, AGENT_SEND_HELP, "")}
    responses: dict[str, tuple[int, str]] = {
        "gh": (0, "Logged in to github.com"),
        "rev-parse": (0, CHECKOUT),
        "rev-parse HEAD": (0, HEAD_SHA),
        "symbolic-ref": (0, "main"),
        "fetch": (0, ""),
        "rev-list": (0, "0 0"),
        "status": (0, ""),
        "reflog": (0, f"HEAD@{{{DETACHED_AT}}}"),
    }
    calls: list[list[str]] = []

    def fake_run(cmd: list[str]) -> tuple[int, str]:
        calls.append(cmd)
        # git commands are keyed by subcommand: git -C <dir> <subcommand> ...
        if cmd[0] == "git":
            return responses["rev-parse HEAD" if cmd[3:] == ["rev-parse", "HEAD"] else cmd[3]]
        return responses[cmd[0]]

    def fake_run_split(cmd: list[str]) -> tuple[int, str, str]:
        calls.append(cmd)
        if cmd[1:3] in (["agent", "show"], ["agent", "send"]):
            return orca_responses[" ".join(cmd[1:3])]
        return orca_responses[cmd[0]]

    executables = {"orca": ORCA}
    monkeypatch.setattr(module.shutil, "which", executables.get)
    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setattr(module, "run_split", fake_run_split)
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_test")
    module.responses = responses
    module.orca_responses = orca_responses
    module.calls = calls
    module.executables = executables
    return module


def args(*extra: str) -> list[str]:
    return ["--orca", "orca", *extra]


def test_all_checks_pass(cp, capsys: pytest.CaptureFixture[str]) -> None:
    assert cp.main(args()) == 0
    assert capsys.readouterr().out.splitlines() == [
        "preconditions: ok",
        f"skill-checkout: {CHECKOUT}",
        f"orca-executable: {ORCA}",
        "coordinator-surface: terminal",
        "coordinator-id: term_test",
    ]
    assert [ORCA, "status", "--json"] in cp.calls
    assert ["gh", "auth", "status"] in cp.calls
    assert ["git", "-C", str(cp.SKILL_DIR), "rev-parse", "--show-toplevel"] in cp.calls
    assert ["git", "-C", CHECKOUT, "symbolic-ref", "-q", "--short", "HEAD"] in cp.calls
    assert ["git", "-C", CHECKOUT, "fetch", "--quiet", "origin",
            "+refs/heads/main:refs/remotes/origin/main"] in cp.calls
    assert ["git", "-C", CHECKOUT, "rev-list", "--left-right", "--count",
            "HEAD...origin/main"] in cp.calls
    assert ["git", "-C", CHECKOUT, "status", "--porcelain", "--",
            str(cp.SKILL_DIR.parent)] in cp.calls


def test_prints_coordinator_terminal_after_orca_executable(
        cp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_1f1de89c-d8bd-49c2")
    assert cp.main(args()) == 0
    lines = capsys.readouterr().out.splitlines()
    index = lines.index(f"orca-executable: {ORCA}")
    assert lines[index + 1:] == ["coordinator-surface: terminal",
                                 "coordinator-id: term_1f1de89c-d8bd-49c2"]
    assert "coordinator-terminal:" not in "\n".join(lines)


def test_skill_dir_is_the_resolved_script_parent(cp) -> None:
    assert cp.SKILL_DIR == SCRIPT.parents[1]


@pytest.mark.parametrize("counts, expected", [
    ("0 3", "is 3 commit(s) behind origin/main,"),
    ("2 0", "has 2 commit(s) not on origin/main,"),
    ("1 4", "is 4 commit(s) behind origin/main and has 1 commit(s) not on origin/main,"),
])
def test_stale_skill_checkout_stops(cp, capsys: pytest.CaptureFixture[str],
                                    counts: str, expected: str) -> None:
    cp.responses["rev-list"] = (0, counts)
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert f"STOP: the skill checkout {CHECKOUT} {expected}" in out
    assert "stale skills" in out


def test_uncommitted_skill_changes_stop(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.responses["status"] = (0, " M skills/example/SKILL.md")
    assert cp.main(args()) == 1
    assert (f"STOP: the skill checkout {CHECKOUT} has uncommitted changes under its skills,"
            in capsys.readouterr().out)


def test_detached_skill_checkout_stops_with_restore_command(
        cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.responses["symbolic-ref"] = (1, "")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    stop = next(line for line in out.splitlines() if "is detached at" in line)
    assert stop.startswith(f"STOP: the skill checkout {CHECKOUT} is detached at {HEAD_SHA} "
                           f"(detached since {DETACHED_AT}). ")
    assert "Another Coordinator Run may have pinned it and still be running" in stop
    assert "a Run that has ended may have left it pinned" in stop
    assert "wait for it to finish and run this skill again" in stop
    assert stop.endswith(
        "Only after the user confirms that no such Run is running, ask the user to restore it "
        "with `uv run --no-project ~/.agents/skills/orca-issue-coordinator/scripts/local_main.py "
        f"finish --frozen {HEAD_SHA} --repo {CHECKOUT}`")
    assert "Stop and report this to the user. Do not work around it." in out
    assert ["git", "-C", CHECKOUT, "reflog", "-1", "--format=%gd", "--date=iso",
            "HEAD"] in cp.calls
    assert not any(cmd[3] == "fetch" for cmd in cp.calls if cmd[0] == "git")


@pytest.mark.parametrize("reflog", [
    (128, "fatal: your current branch appears to be broken"),
    (0, ""),
    (0, "HEAD@{0}x"),
])
def test_detached_skill_checkout_stops_without_time_when_reflog_unavailable(
        cp, capsys: pytest.CaptureFixture[str], reflog: tuple[int, str]) -> None:
    cp.responses["symbolic-ref"] = (1, "")
    cp.responses["reflog"] = reflog
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert (f"STOP: the skill checkout {CHECKOUT} is detached at {HEAD_SHA}. Another Coordinator "
            "Run may have pinned it and still be running") in out
    assert "detached since" not in out
    assert f"finish --frozen {HEAD_SHA} --repo {CHECKOUT}`" in out


def test_skill_checkout_on_other_branch_stops(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.responses["symbolic-ref"] = (0, "topic")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert f"STOP: the skill checkout {CHECKOUT} is on branch `topic`, not `main`;" in out
    assert "switch it to `main`" in out


@pytest.mark.parametrize("key, response, expected", [
    ("rev-parse", (128, "fatal: not a git repository"), "is not inside a git checkout (exit 128)"),
    ("symbolic-ref", (128, "fatal: bad HEAD"), "`git symbolic-ref HEAD` failed"),
    ("fetch", (128, "fatal: could not read from remote"),
     f"`git fetch origin main` failed in the skill checkout {CHECKOUT} (exit 128)"),
    ("rev-list", (128, "fatal: bad revision"), "cannot compare the skill checkout"),
    ("rev-list", (0, "garbage"), "cannot compare the skill checkout"),
    ("status", (128, "fatal: bad pathspec"), "`git status` failed in the skill checkout"),
])
def test_unverifiable_skill_checkout_stops(cp, capsys: pytest.CaptureFixture[str], key: str,
                                           response: tuple[int, str], expected: str) -> None:
    cp.responses[key] = response
    assert cp.main(args()) == 1
    assert expected in capsys.readouterr().out


def test_outside_orca_terminal_and_chat_stops(cp, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert ("STOP: not running inside an Orca terminal (ORCA_TERMINAL_HANDLE is not set) or a "
            f"local Orca chat (`{ORCA} status --json` names no caller.orcaSessionId)") in out
    assert "Do not work around it." in out
    assert not any(cmd[1:3] == ["agent", "show"] for cmd in cp.calls)


def test_blank_terminal_handle_stops(cp, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "  ")
    assert cp.main(args()) == 1


@pytest.fixture
def chat(cp, monkeypatch: pytest.MonkeyPatch):
    """A local Orca chat caller outside any Orca terminal; every other check passes."""
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
    cp.orca_responses[ORCA] = (0, status_json(caller={"orcaSessionId": SESSION, "live": True}),
                               "")
    cp.orca_responses["agent show"] = (0, agent_show_json(), "")
    return cp


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_local_chat_is_the_chat_surface(chat, capsys: pytest.CaptureFixture[str],
                                        agent: str) -> None:
    chat.orca_responses["agent show"] = (0, agent_show_json(places=[place(agent=agent)]),
                                         CRASHPAD_WARNING)
    assert chat.main(args()) == 0
    assert capsys.readouterr().out.splitlines() == [
        "preconditions: ok",
        f"skill-checkout: {CHECKOUT}",
        f"orca-executable: {ORCA}",
        "coordinator-surface: chat",
        f"coordinator-id: {SESSION}",
    ]
    assert [ORCA, "agent", "show", SESSION, "--json"] in chat.calls
    assert [ORCA, "agent", "send", "--help"] in chat.calls


def test_chat_worker_with_terminal_handle_is_the_chat_surface(
        chat, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "structworker_da79b54f")
    assert chat.main(args()) == 0
    out = capsys.readouterr().out
    assert "coordinator-surface: chat" in out
    assert f"coordinator-id: {SESSION}" in out
    assert "structworker_" not in out


def test_terminal_agent_with_session_is_the_terminal_surface(
        cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.orca_responses[ORCA] = (0, status_json(caller={"orcaSessionId": SESSION}), "")
    cp.orca_responses["agent show"] = (0, agent_show_json(kind="terminal"), "")
    assert cp.main(args()) == 0
    out = capsys.readouterr().out
    assert "coordinator-surface: terminal" in out
    assert "coordinator-id: term_test" in out
    assert not any(cmd[1:3] == ["agent", "send"] for cmd in cp.calls)


def test_terminal_without_session_never_runs_agent_show(
        cp, capsys: pytest.CaptureFixture[str]) -> None:
    assert cp.main(args()) == 0
    assert "coordinator-surface: terminal" in capsys.readouterr().out
    assert not any(cmd[1:3] == ["agent", "show"] for cmd in cp.calls)


def test_chat_with_another_failure_reports_only_that_failure(
        chat, capsys: pytest.CaptureFixture[str]) -> None:
    chat.responses["gh"] = (1, "not logged in")
    assert chat.main(args()) == 1
    out = capsys.readouterr().out
    assert out.count("STOP:") == 1
    assert "STOP: `gh auth status` failed" in out
    assert "coordinator-surface" not in out


def test_chat_with_failed_runtime_check_stops_without_agent_show(chat) -> None:
    chat.orca_responses[ORCA] = (0, status_json(
        capabilities=[], caller={"orcaSessionId": SESSION}), "")
    assert chat.main(args()) == 1
    assert not any(cmd[1:3] == ["agent", "show"] for cmd in chat.calls)


@pytest.mark.parametrize(("status_caller", "show", "reason"), [
    (None, None, "names no caller.orcaSessionId"),
    ({"orcaSessionId": "  "}, None, "names no caller.orcaSessionId"),
    ({"orcaSessionId": SESSION}, (0, agent_show_json(kind="terminal"), ""),
     f"the caller {SESSION} is not a chat"),
])
def test_neither_terminal_nor_chat_stops_with_reason(
        chat, capsys: pytest.CaptureFixture[str], status_caller: dict | None,
        show: tuple[int, str, str] | None, reason: str) -> None:
    chat.orca_responses[ORCA] = (0, status_json(caller=status_caller), "")
    if show is not None:
        chat.orca_responses["agent show"] = show
    assert chat.main(args()) == 1
    out = capsys.readouterr().out
    assert "STOP: not running inside an Orca terminal" in out
    assert reason in out
    assert "coordinator-surface" not in out
    if show is None:
        assert not any(cmd[1:3] == ["agent", "show"] for cmd in chat.calls)


@pytest.mark.parametrize(("show", "reason"), [
    ((1, "", "unknown session"), "failed (exit 1): unknown session"),
    ((0, "not json", ""), "returned unexpected output"),
    ((0, agent_show_json(ok=False), ""), "did not return ok"),
    ((0, agent_show_json(places=[]), ""), "open in 0 places"),
    ((0, agent_show_json(places=[place(), place()]), ""), "open in 2 places"),
    ((0, agent_show_json(places=[place(hostId="ssh-box")]), ""),
     "runs on host `ssh-box`, not `local`"),
    ((0, agent_show_json(places=[place(agent="gemini")]), ""), "runs agent `gemini`"),
    ((0, agent_show_json(places=[place(worktreeId="")]), ""), "has no worktreeId"),
])
@pytest.mark.parametrize("handle", [None, "structworker_da79b54f"])
def test_unconfirmed_chat_stops_even_with_terminal_handle(
        chat, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        show: tuple[int, str, str], reason: str, handle: str | None) -> None:
    if handle:
        monkeypatch.setenv("ORCA_TERMINAL_HANDLE", handle)
    chat.orca_responses["agent show"] = show
    assert chat.main(args()) == 1
    out = capsys.readouterr().out
    assert reason in out
    assert "coordinator-surface" not in out
    assert not any(cmd[1:3] == ["agent", "send"] for cmd in chat.calls)


@pytest.mark.parametrize("response", [
    (1, "", "Unknown command: agent send"),
    (0, "orca agent\n\nUsage: orca agent <command> [options]\n", ""),
    (0, "Send a message: orca agent send <id> <text>\n", ""),
])
def test_chat_without_agent_send_stops(chat, capsys: pytest.CaptureFixture[str],
                                       response: tuple[int, str, str]) -> None:
    chat.orca_responses["agent send"] = response
    assert chat.main(args()) == 1
    out = capsys.readouterr().out
    assert f"STOP: `{ORCA} agent send --help` (exit {response[0]}) does not offer" in out
    assert "ask the user to update Orca" in out


@pytest.mark.parametrize("surface, session, expected", [
    ("chat", SESSION, ["coordinator-surface: chat", f"coordinator-id: {SESSION}"]),
    ("terminal", None, ["coordinator-surface: terminal", "coordinator-id: term_test"]),
])
def test_identity_prints_only_surface_and_id(cp, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str], surface: str,
                                            session: str | None, expected: list[str]) -> None:
    if session:
        monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
        cp.orca_responses[ORCA] = (0, status_json(caller={"orcaSessionId": session}), "")
        cp.orca_responses["agent show"] = (0, agent_show_json(), "")
    cp.responses["gh"] = (1, "not logged in")
    cp.responses["rev-list"] = (0, "0 3")
    assert cp.main(args("--identity")) == 0
    assert capsys.readouterr().out.splitlines() == expected
    assert not any(cmd[0] in ("gh", "git") for cmd in cp.calls)


def test_identity_stops_on_unknown_surface_or_runtime(cp, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
    assert cp.main(args("--identity")) == 1
    assert "STOP: not running inside an Orca terminal" in capsys.readouterr().out
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_test")
    cp.orca_responses[ORCA] = (0, status_json(reachable=False), "")
    assert cp.main(args("--identity")) == 1
    out = capsys.readouterr().out
    assert "Orca runtime is not reachable" in out
    assert "coordinator-surface" not in out


CRASHPAD_WARNING = ("[1107/130026.817:ERROR:third_party/crashpad/crashpad/util/win/"
                    "registration_protocol_win.cc:108] CreateFile: (0x2)")


@pytest.mark.parametrize("response, expected", [
    ((1, "", "connection refused\n"), f"`{ORCA} status --json` failed (exit 1): connection refused"),
    ((1, "partial\n", "boom"), f"`{ORCA} status --json` failed (exit 1): partial\nboom"),
    ((127, "", "orca: command not found"),
     f"`{ORCA} status --json` failed (exit 127): orca: command not found"),
    ((0, json.dumps({"ok": True, "result": {"runtime": []}}), ""), "unexpected output"),
    ((0, status_json(reachable=False), CRASHPAD_WARNING), "Orca runtime is not reachable"),
])
def test_orca_runtime_failure_stops(cp, capsys: pytest.CaptureFixture[str],
                                    response: tuple[int, str, str], expected: str) -> None:
    cp.orca_responses[ORCA] = response
    assert cp.main(args()) == 1
    assert expected in capsys.readouterr().out


def test_orca_stderr_warning_is_ignored(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.orca_responses[ORCA] = (0, status_json(), CRASHPAD_WARNING + "\n")
    assert cp.main(args()) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "preconditions: ok"
    assert "crashpad" not in out


def test_unexpected_orca_output_shows_stderr(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.orca_responses[ORCA] = (0, "not json\n", CRASHPAD_WARNING + "\n")
    assert cp.main(args()) == 1
    assert (f"`{ORCA} status --json` returned unexpected output: not json; "
            f"stderr: {CRASHPAD_WARNING}") in capsys.readouterr().out


def test_unexpected_orca_output_without_stderr(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.orca_responses[ORCA] = (0, "not json", "  \n")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert f"`{ORCA} status --json` returned unexpected output: not json" in out
    assert "; stderr:" not in out


def test_run_joins_non_empty_output(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_module()
    monkeypatch.setattr(module, "run_split", lambda cmd: (1, "  out \n", "err\n"))
    assert module.run(["gh", "auth", "status"]) == (1, "out\nerr")
    monkeypatch.setattr(module, "run_split", lambda cmd: (0, "", " err "))
    assert module.run(["gh", "auth", "status"]) == (0, "err")


def test_gh_auth_failure_stops(cp, capsys: pytest.CaptureFixture[str]) -> None:
    cp.responses["gh"] = (1, "HTTP 401: Bad credentials")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert "STOP: `gh auth status` failed (exit 1): HTTP 401: Bad credentials" in out


def test_reports_every_failure(cp, monkeypatch: pytest.MonkeyPatch,
                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
    cp.responses["gh"] = (1, "not logged in")
    assert cp.main(args()) == 1
    assert capsys.readouterr().out.count("STOP:") == 2


def test_codex_version_cache_is_ignored(cp, tmp_path: Path,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    info = {"latest_version": "999.0.0", "last_checked_at": "2026-10-16T00:00:00Z",
            "dismissed_version": None}
    (tmp_path / "version.json").write_text(json.dumps(info), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert cp.main(args()) == 0
    assert not any(cmd[0] == "codex" for cmd in cp.calls)


def test_agent_option_is_rejected(cp, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cp.main(["--agent", "codex", "--orca", "orca"])
    assert exc.value.code == 2
    assert "unrecognized arguments: --agent codex" in capsys.readouterr().err


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_real_checkout_compares_with_fetched_main(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_module()
    remote, checkout, other = tmp_path / "remote.git", tmp_path / "checkout", tmp_path / "other"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    git(other, "config", "user.email", "test@example.com")
    git(other, "config", "user.name", "test")
    skill_md = Path("skills") / "example" / "SKILL.md"
    (other / skill_md).parent.mkdir(parents=True)
    (other / skill_md).write_text("v1", encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "v1")
    git(other, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "clone", "-q", str(remote), str(checkout)], check=True)
    monkeypatch.setattr(module, "SKILL_DIR", checkout / skill_md.parent)
    assert module.check_skill_checkout()[1] is None

    # A fetch refspec that does not track main must not hide a newer remote main.
    git(checkout, "config", "remote.origin.fetch", "+refs/heads/topic:refs/remotes/origin/topic")
    (other / skill_md).write_text("v2", encoding="utf-8")
    git(other, "commit", "-q", "-am", "v2")
    git(other, "push", "-q", "origin", "HEAD:main")
    assert "is 1 commit(s) behind origin/main" in module.check_skill_checkout()[1]

    git(checkout, "merge", "-q", "--ff-only", "origin/main")
    assert module.check_skill_checkout()[1] is None
    git(checkout, "switch", "-q", "--detach")
    # A real reflog gives the time of the detaching checkout in the message.
    assert re.search(r"is detached at [0-9a-f]{40} \(detached since "
                     r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}\)\. ",
                     module.check_skill_checkout()[1])
    git(checkout, "switch", "-q", "-c", "topic")
    assert "is on branch `topic`, not `main`" in module.check_skill_checkout()[1]
    git(checkout, "switch", "-q", "main")
    (checkout / skill_md).write_text("stale", encoding="utf-8")
    assert "has uncommitted changes under its skills" in module.check_skill_checkout()[1]


@pytest.mark.parametrize("capabilities", [[], ["orchestration.worker-keep-open.v1"]])
def test_runtime_without_auto_release_stops(cp, capsys: pytest.CaptureFixture[str],
                                            capabilities: list[str]) -> None:
    cp.orca_responses[ORCA] = (0, status_json(capabilities=capabilities), "")
    assert cp.main(args()) == 1
    out = capsys.readouterr().out
    assert f"STOP: the Orca runtime does not advertise {AUTO_RELEASE}" in out
    assert "update Orca" in out


def test_runtime_status_without_capabilities_stops(cp) -> None:
    cp.orca_responses[ORCA] = (0, json.dumps({"ok": True, "result": {"runtime": {
        "reachable": True}}}), "")
    assert cp.main(args()) == 1


def test_orca_is_required(cp) -> None:
    with pytest.raises(SystemExit):
        cp.main([])


def test_unresolvable_orca_stops_without_fallback(cp, capsys: pytest.CaptureFixture[str]) -> None:
    assert cp.main(["--orca", "orca-dev"]) == 1
    out = capsys.readouterr().out
    assert "STOP: the selected Orca executable `orca-dev` cannot be resolved" in out
    assert "do not fall back to another executable" in out
    assert not any(cmd[0] in ("orca", ORCA) for cmd in cp.calls)


def test_selected_orca_is_the_only_candidate(cp, capsys: pytest.CaptureFixture[str]) -> None:
    ide = os.path.abspath("/usr/local/bin/orca-ide")
    cp.executables["orca-ide"] = ide
    cp.orca_responses[ide] = (0, status_json(), "")
    assert cp.main(["--orca", "orca-ide"]) == 0
    assert f"orca-executable: {ide}" in capsys.readouterr().out
    assert [ide, "status", "--json"] in cp.calls
    assert not any(cmd[0] in ("orca", ORCA) for cmd in cp.calls)


def test_resolve_orca_returns_absolute_path_of_a_real_file(tmp_path: Path) -> None:
    module = load_module()
    windows = sys.platform == "win32"
    exe = tmp_path / ("orca-test.cmd" if windows else "orca-test")
    exe.write_text("@echo off" if windows else "#!/bin/sh", encoding="utf-8")
    exe.chmod(0o755)
    resolved, failure = module.resolve_orca(str(exe))
    assert failure is None
    assert os.path.isabs(resolved)
    assert Path(resolved).samefile(exe)
    assert module.resolve_orca(str(tmp_path / "missing"))[0] is None
