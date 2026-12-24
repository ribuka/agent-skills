"""Tests for lookback's sessions.py (review window, session search, digest).

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "sessions.py"

spec = importlib.util.spec_from_file_location("lookback_sessions", SCRIPT)
sessions = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = sessions  # dataclasses look the module up while the class is built
spec.loader.exec_module(sessions)

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _git(repo: Path, *args: str, date: str | None = None) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    if date:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = date
    subprocess.run([shutil.which("git"), "-C", str(repo), *args], check=True,
                   capture_output=True, env=env)


def _jsonl(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def _skill_use(ts: str, skill: str) -> dict:
    return {"type": "assistant", "timestamp": ts, "cwd": "/w",
            "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": skill}}]}}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    skill = root / "skills" / "demo"
    (skill / "tests").mkdir(parents=True)
    _git(root, "init", "-q")
    (skill / "SKILL.md").write_text("v1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "first", date="2026-11-01T00:00:00Z")
    (skill / "SKILL.md").write_text("v2\n", encoding="utf-8")
    _git(root, "commit", "-qam", "change skill", date="2026-11-05T00:00:00Z")
    (skill / "tests" / "test_x.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "tests only", date="2026-11-09T00:00:00Z")
    return root


def test_window_starts_at_last_skill_commit_ignoring_tests(repo: Path) -> None:
    window = sessions.fix_window(repo / "skills" / "demo")
    assert sessions._iso(window.since) == "2026-11-05T00:00:00Z"
    assert window.basis.endswith("change skill")


def test_window_uncommitted_change_moves_start(repo: Path) -> None:
    (repo / "skills" / "demo" / "SKILL.md").write_text("v3\n", encoding="utf-8")
    window = sessions.fix_window(repo / "skills" / "demo")
    assert window.basis.startswith("uncommitted ")
    assert window.since > datetime(2026, 11, 9, tzinfo=timezone.utc)


def test_window_uncommitted_change_to_non_ascii_path(repo: Path) -> None:
    doc = repo / "skills" / "demo" / "説明.md"
    doc.write_text("a\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add doc", date="2026-11-06T00:00:00Z")
    doc.write_text("b\n", encoding="utf-8")
    window = sessions.fix_window(repo / "skills" / "demo")
    assert window.basis == f"uncommitted {doc}"
    assert window.since > datetime(2026, 11, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize("target", ["references/reference.md", "reference.md"])
def test_window_uncommitted_deletion_moves_start(repo: Path, target: str) -> None:
    doc = repo / "skills" / "demo" / target
    doc.parent.mkdir(exist_ok=True)
    doc.write_text("a\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add reference", date="2026-11-06T00:00:00Z")
    shutil.rmtree(doc.parent) if doc.parent.name == "references" else doc.unlink()
    window = sessions.fix_window(repo / "skills" / "demo")
    assert window.basis == f"uncommitted {doc}"
    assert window.since > datetime(2026, 11, 9, tzinfo=timezone.utc)


def test_window_since_accepts_date_and_commit(repo: Path) -> None:
    skill_dir = repo / "skills" / "demo"
    assert sessions._iso(sessions.fix_window(skill_dir, "2026-10-01").since) == "2026-10-01T00:00:00Z"
    assert sessions._iso(sessions.fix_window(skill_dir, "HEAD~2").since) == "2026-11-01T00:00:00Z"
    for value in ("no-such-ref", "HEAD~1..HEAD", "HEAD~1...HEAD", "^HEAD", "HEAD:skills"):
        with pytest.raises(sessions.LookbackError):
            sessions.fix_window(skill_dir, value)


def test_claude_invocations_in_window_until_lookback(tmp_path: Path) -> None:
    path = _jsonl(tmp_path / "claude" / "p" / "s.jsonl", [
        _skill_use("2026-10-30T00:00:00Z", "demo"),
        {"type": "user", "timestamp": "2026-11-02T00:00:00Z",
         "message": {"content": "<command-name>/demo</command-name>"}},
        _skill_use("2026-11-03T00:00:00Z", "demo"),
        _skill_use("2026-11-04T00:00:00Z", "lookback"),
        _skill_use("2026-11-05T00:00:00Z", "demo"),
    ])
    found = sessions.scan_file(path, "claude", {"demo": T0, "other": T0})["demo"]
    assert (sessions._iso(found.first), found.count, found.cwd) == ("2026-11-02T00:00:00Z", 2, "/w")
    assert sessions.scan_file(path, "claude", {"other": T0}) == {}


def test_codex_skill_block_and_skill_md_read(tmp_path: Path) -> None:
    path = _jsonl(tmp_path / "codex" / "2026" / "rollout-x.jsonl", [
        {"type": "session_meta", "timestamp": "2026-11-02T00:00:00Z", "payload": {"cwd": "/c"}},
        {"type": "response_item", "timestamp": "2026-11-02T00:00:01Z",
         "payload": {"type": "message", "role": "user",
                     "content": [{"type": "input_text", "text": "<skill>\n<name>demo</name>\n..."}]}},
        {"type": "response_item", "timestamp": "2026-11-02T00:00:02Z",
         "payload": {"type": "function_call", "name": "shell",
                     "arguments": "Get-Content C:\\\\x\\\\skills\\\\demo\\\\SKILL.md"}},
        {"type": "response_item", "timestamp": "2026-11-02T00:00:03Z",
         "payload": {"type": "message", "role": "developer",
                     "content": [{"type": "input_text", "text": "- demo: ... (file: skills/demo/SKILL.md)"}]}},
    ])
    found = sessions.scan_file(path, "codex", {"demo": T0})["demo"]
    assert (found.count, found.cwd) == (2, "/c")


def test_find_sessions_newest_first(tmp_path: Path) -> None:
    _jsonl(tmp_path / "claude" / "a" / "1.jsonl", [_skill_use("2026-11-02T00:00:00Z", "demo")])
    _jsonl(tmp_path / "claude" / "b" / "2.jsonl", [_skill_use("2026-11-03T00:00:00Z", "demo")])
    found = sessions.find_sessions({"demo": T0}, "all", tmp_path / "claude", tmp_path / "codex", 1)["demo"]
    assert [s.path.name for s in found] == ["2.jsonl", "1.jsonl"]


def test_digest_skips_meta_and_keeps_errors(tmp_path: Path) -> None:
    path = _jsonl(tmp_path / "s.jsonl", [
        {"type": "file-history-snapshot", "message": {"content": "noise"}},
        {"type": "user", "isMeta": True, "timestamp": "2026-11-02T00:00:00Z", "message": {"content": "skill body"}},
        {"type": "user", "timestamp": "2026-11-02T00:00:01Z",
         "message": {"content": "do it<system-reminder>hidden</system-reminder>"}},
        _skill_use("2026-11-02T00:00:02Z", "demo"),
        {"type": "user", "timestamp": "2026-11-02T00:00:03Z", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "boom"},
            {"type": "tool_result", "content": "fine"}]}},
    ])
    text = sessions.digest(path, None, 10000)
    assert "noise" not in text and "skill body" not in text and "hidden" not in text
    assert "USER: do it" in text
    assert 'TOOL Skill: {"skill": "demo"}' in text
    assert "TOOL ERROR: boom" in text and "fine" not in text
    assert sessions.digest(path, datetime(2026, 11, 2, 0, 0, 2, tzinfo=timezone.utc), 10000).startswith(
        "[2026-11-02T00:00:02Z] TOOL Skill")


def _run(monkeypatch: pytest.MonkeyPatch, cwd: Path, *args: str) -> int:
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", ["sessions.py", *args])
    return sessions.main()


@pytest.fixture
def installed(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install demo and second (repo), foreign (another repository), and loose (no git)."""
    second = repo / "skills" / "second"
    second.mkdir()
    (second / "SKILL.md").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add second", date="2026-11-10T00:00:00Z")
    other = tmp_path / "other"
    (other / "foreign").mkdir(parents=True)
    _git(other, "init", "-q")
    (other / "foreign" / "SKILL.md").write_text("v1\n", encoding="utf-8")
    _git(other, "add", ".")
    _git(other, "commit", "-qm", "foreign", date="2026-11-01T00:00:00Z")
    root = tmp_path / "installed"
    (root / "loose").mkdir(parents=True)
    (root / "loose" / "SKILL.md").write_text("v1\n", encoding="utf-8")
    (root / "no-skill").mkdir()
    for target in (repo / "skills" / "demo", second, other / "foreign"):
        if os.name == "nt":  # a junction needs no privilege, unlike a symlink
            subprocess.run(["cmd", "/c", "mklink", "/J", str(root / target.name), str(target)],
                           check=True, capture_output=True)
        else:
            (root / target.name).symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(sessions, "INSTALL_ROOTS", (root, tmp_path / "missing-root"))
    monkeypatch.setattr(sessions, "CLAUDE_ROOT", tmp_path / "claude")
    monkeypatch.setattr(sessions, "CODEX_ROOT", tmp_path / "codex")
    monkeypatch.setattr(sessions, "SCAN_WORKERS", 1)
    return root


def test_repo_skills_are_the_same_from_a_worktree(installed: Path, repo: Path, tmp_path: Path) -> None:
    worktree = tmp_path / "worktree"
    _git(repo, "worktree", "add", "-q", "--detach", str(worktree))
    expected = {name: (repo / "skills" / name).resolve() for name in ("demo", "second")}
    assert sessions.repo_skills(repo, (installed,)) == expected
    assert sessions.repo_skills(worktree / "skills", (installed,)) == expected


def test_repo_skills_first_root_wins(installed: Path, repo: Path, tmp_path: Path) -> None:
    shadow = tmp_path / "shadow"
    (shadow / "demo").mkdir(parents=True)
    (shadow / "demo" / "SKILL.md").write_text("elsewhere\n", encoding="utf-8")
    assert list(sessions.repo_skills(repo, (shadow, installed))) == ["second"]


def _write_all_sessions(tmp_path: Path) -> None:
    """demo's window starts 2026-11-05, second's 2026-11-10."""
    claude = tmp_path / "claude" / "p"
    _jsonl(claude / "both.jsonl", [
        _skill_use("2026-11-06T00:00:00Z", "demo"),
        _skill_use("2026-11-07T00:00:00Z", "second"),
        _skill_use("2026-11-11T00:00:00Z", "second"),
        _skill_use("2026-11-12T00:00:00Z", "demo"),
    ])
    _jsonl(claude / "demo.jsonl", [_skill_use("2026-11-08T00:00:00Z", "demo")])
    _jsonl(claude / "early.jsonl", [_skill_use("2026-11-04T00:00:00Z", "demo"),
                                    _skill_use("2026-11-09T00:00:00Z", "second")])


@pytest.mark.parametrize(("limit", "demo_files"), [("10", ["demo.jsonl", "both.jsonl"]), ("1", ["demo.jsonl"])])
def test_find_all_keeps_window_and_limit_per_skill(
        installed: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], limit: str, demo_files: list[str]) -> None:
    _write_all_sessions(tmp_path)
    assert _run(monkeypatch, repo, "find", "--all", "--limit", limit) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [f"repo: {repo.resolve()}", "skills: 2"]
    rows = [line.replace(": ", "\t", 1).split("\t") for line in lines[2:]]
    assert [row[:2] for row in rows] == [["skill", "demo"], *[["session", "demo"]] * len(demo_files),
                                         ["skill", "second"], ["session", "second"]]
    skills = {row[1]: row for row in rows if row[0] == "skill"}
    assert skills["demo"][3] == "2026-11-05T00:00:00Z" and skills["demo"][4].endswith("change skill")
    assert skills["demo"][5:] == ["2", str(len(demo_files))]
    assert skills["second"][3] == "2026-11-10T00:00:00Z" and skills["second"][5:] == ["1", "1"]
    used = [row for row in rows if row[0] == "session"]
    assert [Path(row[3]).name for row in used if row[1] == "demo"] == demo_files
    if "both.jsonl" in demo_files:
        demo = next(row for row in used if row[1] == "demo" and Path(row[3]).name == "both.jsonl")
        assert demo[4:] == ["2026-11-06T00:00:00Z", "2", "/w"]
    second = next(row for row in used if row[1] == "second")
    assert (second[2], Path(second[3]).name, second[4:]) == (
        "claude", "both.jsonl", ["2026-11-11T00:00:00Z", "1", "/w"])


def test_find_all_resolves_since_in_the_current_checkout(
        installed: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    worktree = tmp_path / "worktree"
    _git(repo, "worktree", "add", "-q", "--detach", str(worktree), "HEAD~2")
    assert _run(monkeypatch, worktree, "find", "--all", "--since", "HEAD") == 0
    skills = [line.split("\t") for line in capsys.readouterr().out.splitlines() if line.startswith("skill: ")]
    assert [row[2:4] for row in skills] == [["2026-11-05T00:00:00Z", "--since HEAD"]] * 2


def test_scan_does_not_read_a_file_older_than_every_window(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _jsonl(tmp_path / "old.jsonl", [_skill_use("2026-11-02T00:00:00Z", "demo")])
    os.utime(path, (T0.timestamp() - 1, T0.timestamp() - 1))
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"read {self}"))
    assert sessions.scan_file(path, "claude", {"demo": T0}) == {}


def test_find_all_scans_each_file_once(installed: Path, repo: Path, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    _write_all_sessions(tmp_path)
    scanned: list[str] = []
    scan_file = sessions.scan_file
    monkeypatch.setattr(sessions, "scan_file",
                        lambda path, *args: scanned.append(path.name) or scan_file(path, *args))
    assert _run(monkeypatch, repo, "find", "--all") == 0
    assert sorted(scanned) == ["both.jsonl", "demo.jsonl", "early.jsonl"]


def test_find_all_goes_on_after_a_skill_without_a_window(
        installed: Path, repo: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    draft = repo / "skills" / "draft"
    draft.mkdir()
    (draft / "SKILL.md").write_text("new\n", encoding="utf-8")
    monkeypatch.setattr(sessions, "INSTALL_ROOTS", (repo / "skills",))
    assert _run(monkeypatch, repo, "find", "--all") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == "skills: 3"
    assert [line.split("\t")[0] for line in lines[2:]] == ["skill: demo", "skill_error: draft", "skill: second"]


@pytest.mark.parametrize(("where", "args", "message"), [
    ("repo", ("demo", "--all"), "either a skill or --all"),
    ("repo", (), "either a skill or --all"),
    ("installed", ("--all",), "needs a git checkout"),
    ("empty", ("--all",), "no installed skill belongs"),
    ("repo", ("--all", "--since", "no-such-ref"), "neither a date nor a commit"),
    ("repo", ("--all", "--since", "HEAD~1..HEAD"), "neither a date nor a commit"),
])
def test_find_errors_exit_1(installed: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                            capsys: pytest.CaptureFixture[str], where: str, args: tuple[str, ...],
                            message: str) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    cwd = {"repo": repo, "installed": installed, "empty": empty}[where]
    assert _run(monkeypatch, cwd, "find", *args) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ") and message in captured.err


def test_worker_processes_give_the_same_result(tmp_path: Path) -> None:
    """The script itself (not this imported copy) can start worker processes."""
    _write_all_sessions(tmp_path)
    runner = tmp_path / "runner.py"
    runner.write_text(
        "import sys\nfrom datetime import datetime, timezone\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(SCRIPT.parent)!r})\nimport sessions\n"
        "if __name__ == '__main__':\n"
        "    since = datetime(2026, 11, 1, tzinfo=timezone.utc)\n"
        f"    root = Path({str(tmp_path)!r})\n"
        "    found = sessions.find_sessions({'demo': since}, 'all', root / 'claude', root / 'codex', 2)\n"
        "    print(*[s.path.name for s in found['demo']])\n", encoding="utf-8")
    result = subprocess.run([sys.executable, str(runner)], capture_output=True, text=True, check=True)
    assert result.stdout.split() == ["demo.jsonl", "both.jsonl", "early.jsonl"]
