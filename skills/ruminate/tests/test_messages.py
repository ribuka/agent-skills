"""Tests for ruminate's messages.py (message extraction, range, and record of runs).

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
from compression import zstd
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "messages.py"

spec = importlib.util.spec_from_file_location("ruminate_messages", SCRIPT)
messages = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = messages  # dataclasses look the module up while the class is built
spec.loader.exec_module(messages)

NOW = datetime.now(timezone.utc)


def _ago(**delta: float) -> str:
    return messages._iso(NOW - timedelta(**delta))


def _git(repo: Path, *args: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run([shutil.which("git"), "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _write(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return path


def _user(text: object, cwd: object = "", **fields: object) -> dict:
    return {"type": "user", "timestamp": _ago(hours=1), "cwd": str(cwd),
            "message": {"role": "user", "content": text}, **fields}


def _codex(text: str, **fields: object) -> dict:
    return {"type": "response_item", "timestamp": _ago(hours=1), "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}, **fields}


def _meta(cwd: object, source: object = "cli") -> dict:
    return {"type": "session_meta", "timestamp": _ago(hours=1), "payload": {"cwd": str(cwd), "source": source}}


def _at(days: float, text: str) -> dict:
    return _user(text) | {"timestamp": _ago(days=days)}


class Home:
    """A fake home with a repository `demo` that has one extra worktree."""

    def __init__(self, root: Path) -> None:
        self.claude = root / "home" / "projects"
        self.codex = root / "home" / "sessions"
        self.archived = root / "home" / "archived"
        self.marks = root / "home" / "state" / "marks.json"
        self.scans = self.marks.parent / "scans"
        self.repo = root / "repos" / "demo"
        self.worktree = root / "elsewhere" / "feature"
        self.repo.mkdir(parents=True)
        _git(self.repo, "init", "-q")
        _git(self.repo, "commit", "-q", "--allow-empty", "-m", "first")
        _git(self.repo, "worktree", "add", "-q", "--detach", str(self.worktree))

    def session(self, *records: dict, name: str = "s", cwd: Path | None = None) -> Path:
        """Write a Claude Code log whose first record has the working directory."""
        start = {"type": "system", "cwd": str(cwd or self.repo)}
        return _write(self.claude / "p" / f"{name}.jsonl", [start, *records])

    def scan(self, since: str | None = None, cwd: Path | None = None) -> tuple[dict[str, str], str]:
        """Return the output lines by key and the text of all files."""
        lines = messages.scan(cwd or self.repo, since)
        files = [line.removeprefix("file: ") for line in lines if line.startswith("file: ")]
        text = "".join(Path(file).read_text(encoding="utf-8") for file in files)
        return dict(line.split(": ", 1) for line in lines), text


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Home:
    fake = Home(tmp_path)
    monkeypatch.setattr(messages, "CLAUDE_ROOT", fake.claude)
    monkeypatch.setattr(messages, "CODEX_ROOTS", (fake.codex, fake.archived))
    monkeypatch.setattr(messages, "MARKS", fake.marks)
    monkeypatch.setattr(messages, "SCANS", fake.scans)
    monkeypatch.setattr(messages, "SCAN_WORKERS", 1)
    return fake


def _entries(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"^(?:\[20[^\]]+Z\] |## .*\n)", text, flags=re.M) if part.strip()]


# What counts as a message


def test_claude_messages_keep_only_what_the_user_wrote(home: Home) -> None:
    home.session(
        _user("plain text"),
        _user([{"type": "text", "text": "with a block"}, {"type": "image"}]),
        _user("<system-reminder>\nnoise\n</system-reminder>\nafter a reminder"),
        _user("<command-name>/demo</command-name>\n<command-args>do it this way</command-args>"),
        _user("<command-name>/compact</command-name>\n<command-args></command-args>"),
        _user("<local-command-stdout>noise</local-command-stdout>"),
        _user("<task-notification>noise</task-notification>"),
        _user([{"type": "text", "text": "[Request interrupted by user for tool use]"}]),
        _user([{"type": "tool_result", "content": "noise"}]),
        _user("You have 2 orchestration messages. noise"),
        _user("──── From: SOMEONE noise"),
        _user("noise", isMeta=True),
        _user("noise", isSidechain=True),
        _user("noise", isCompactSummary=True),
        _user("noise", isVisibleInTranscriptOnly=True),
        _user("noise", promptSource="system"),
        _user("noise", origin={"kind": "task-notification"}),
        _user("noise", entrypoint="sdk-cli"),
        _user("typed", origin={"kind": "human"}, promptSource="typed"),
        {"type": "assistant", "timestamp": _ago(hours=1), "message": {"role": "user", "content": "noise"}},
    )
    output, text = home.scan()
    assert _entries(text) == ["plain text", "with a block", "after a reminder", "/demo do it this way", "typed"]
    assert output["messages"] == "5 (0 repeats merged)"


def test_messages_queued_while_the_agent_works_are_kept(home: Home) -> None:
    def queued(text: str, mode: str = "prompt", **fields: object) -> dict:
        return {"type": "attachment", "timestamp": _ago(hours=1), "attachment": {
            "type": "queued_command", "commandMode": mode, "prompt": text, **fields}}

    home.session(queued("wait, stop"), queued("by hand", origin={"kind": "human"}),
                 queued("noise", mode="task-notification"),
                 queued("noise", origin={"kind": "task-notification"}),
                 *(queued("noise") | mark for mark in (
                     {"isMeta": True}, {"isSidechain": True}, {"promptSource": "system"},
                     {"entrypoint": "sdk-cli"}, {"origin": {"kind": "task-notification"}})))
    assert _entries(home.scan()[1]) == ["wait, stop", "by hand"]


def test_only_typed_answers_to_questions_are_kept(home: Home) -> None:
    def answer(question: str, text: str) -> dict:
        return _user([{"type": "tool_result", "content": "noise"}], toolUseResult={
            "questions": [{"question": question, "options": [{"label": "Yes"}, {"label": "No"}]}],
            "answers": {question: text}})

    home.session(answer("Q1", "Yes"), answer("Q2", "Yes — with its description"), answer("Q3", "Yes, No"),
                 answer("Q4", "I do not understand"), answer("Q5", "Yes but shorter"),
                 answer("Q6", "[User did not answer this question — noise]"))
    assert _entries(home.scan()[1]) == ['(answer to "Q4") I do not understand', '(answer to "Q5") Yes but shorter']


CODEX_ANNOTATED = """
# Response annotations:
Each item contains noise.
<response-annotations>
[{"text":"the old answer","annotation":"not like this","source":{}}, {"text":"unmarked","annotation":""}]
</response-annotations>

## My request:
and do that too"""


@pytest.mark.parametrize("packed", [False, True])
def test_codex_messages_keep_only_what_the_user_wrote(home: Home, packed: bool) -> None:
    log = _write(home.codex / "2026" / "rollout-1.jsonl", [
        _meta(home.repo),
        _codex("# AGENTS.md instructions for x noise"), _codex("<environment_context>noise</environment_context>"),
        _codex("<skill><name>x</name>noise</skill>"), _codex("a request"), _codex(CODEX_ANNOTATED),
        _codex("# Files mentioned by the user:\n\n## a.png: noise\n\n## My request for Codex:\nlook at this"),
        {"type": "response_item", "timestamp": _ago(hours=1), "payload": {
            "type": "message", "role": "assistant", "content": [{"type": "text", "text": "noise \"user\""}]}},
    ])
    if packed:
        log.with_name(log.name + ".zst").write_bytes(zstd.compress(log.read_bytes()))
        log.unlink()
    output, text = home.scan()
    assert _entries(text) == ["a request", "> the old answer\nnot like this", "and do that too", "look at this"]
    assert output["sessions"] == "1 (claude 0, codex 1)"


@pytest.mark.parametrize("source", ["exec", {"subagent": {"other": "guardian"}}])
def test_codex_sessions_without_a_person_are_left_out(home: Home, source: object) -> None:
    _write(home.codex / "rollout-1.jsonl", [_meta(home.repo, source), _codex("noise")])
    assert home.scan()[0]["messages"] == "0 (0 repeats merged)"


def test_a_codex_log_in_both_forms_is_read_once(home: Home) -> None:
    log = _write(home.archived / "rollout-1.jsonl", [_meta(home.repo), _codex("once")])
    log.with_name(log.name + ".zst").write_bytes(zstd.compress(log.read_bytes()))
    assert home.scan()[0]["messages"] == "1 (0 repeats merged)"


# Which sessions, and what is written


def test_sessions_of_every_worktree_belong_also_deleted_ones(home: Home) -> None:
    outside = home.repo.parent
    for name, cwd in {"main": home.repo / "sub", "live": home.worktree, "deleted": outside / "DEMO" / "gone",
                      "other": outside / "other", "prefix": outside / "demo-2"}.items():
        home.session(_user(f"in {name}"), name=name, cwd=cwd)
    expected = {"in main", "in live", "in deleted"}
    assert set(_entries(home.scan()[1])) == expected
    assert set(_entries(home.scan(cwd=home.worktree)[1])) == expected


def test_windows_paths_are_split_on_every_platform() -> None:
    assert messages.belongs(r"C:\work\Demo\feature", [], "demo")
    assert messages.belongs(r"c:\Repos\x\sub", ["C:/repos/x"], "demo")
    assert not messages.belongs(r"C:\work\demo-2", ["C:/work/demo"], "demo")


def test_repeats_tell_how_many_sessions_they_came_from(home: Home) -> None:
    home.session(_at(9, "say  it\nagain"), _at(8, "one session"), _at(7, "one session"), name="a")
    home.session(_at(5, "say it again"), _at(4, "say it again"), name="b")
    output, text = home.scan()
    assert _entries(text) == [f"say  it\nagain (x3 in 2 sessions: {_ago(days=9)[:10]}, {_ago(days=5)[:10]})",
                              f"one session (x2 in 1 session: {_ago(days=8)[:10]})"]
    assert output["sessions"] == "2 (claude 2, codex 0)"
    assert output["messages"] == "2 (3 repeats merged)"


def test_the_copy_in_a_forked_session_is_not_a_repeat(home: Home) -> None:
    home.session(_at(9, "once"), name="a")
    home.session(_at(9, "once"), name="fork")
    assert _entries(home.scan()[1]) == ["once"]


def test_long_messages_are_cut(home: Home) -> None:
    home.session(_user("x" * 700))
    assert _entries(home.scan()[1]) == ["x" * 600 + " …"]


def test_sessions_without_a_working_directory_are_left_out(home: Home) -> None:
    _write(home.claude / "p" / "s.jsonl", [_user("whose?")])
    _write(home.codex / "rollout-1.jsonl", [_codex("whose?"), {"type": "turn_context", "payload": {
        "cwd": str(home.repo)}}, _codex("whose?")])
    assert home.scan()[0]["messages"] == "0 (0 repeats merged)"


def test_files_are_split_and_each_names_its_session(home: Home) -> None:
    log = home.session(*(_user(f"{number:03d}" + "x" * 500) for number in range(100)))
    lines = messages.scan(home.repo, None)
    files = [Path(line.removeprefix("file: ")) for line in lines if line.startswith("file: ")]
    texts = [file.read_text(encoding="utf-8") for file in files]
    assert len(texts) > 1
    assert all(len(text) <= messages.FILE_CHARS + 1000 and text.startswith(f"## claude {log}\n") for text in texts)
    assert [entry[:3] for text in texts for entry in _entries(text)] == [f"{number:03d}" for number in range(100)]


def test_unreadable_logs_are_counted_and_do_not_stop_the_scan(home: Home) -> None:
    home.session(_user("readable"))
    broken = home.codex / "rollout-1.jsonl.zst"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(zstd.compress(json.dumps(_meta(home.repo)).encode() * 50)[:-4])
    (home.codex / "rollout-2.jsonl.zst").write_bytes(b"not compressed")
    output, text = home.scan()
    assert _entries(text) == ["readable"]
    assert output["unreadable"] == "2"


def test_memory_directory_of_the_main_checkout(home: Home) -> None:
    expected = home.claude / re.sub(r"[^A-Za-z0-9]", "-", str(home.repo.resolve())) / "memory"
    assert home.scan(cwd=home.worktree)[0]["memory"] == f"{expected} (missing)"
    expected.mkdir(parents=True)
    assert home.scan()[0]["memory"] == str(expected)


# The range and the record of runs


def test_a_run_continues_where_the_last_one_ended(home: Home) -> None:
    home.session(_at(100, "too old"), _at(80, "old"), _at(1, "new"))
    output, text = home.scan()
    assert (_entries(text), output["basis"]) == (["old", "new"], "first run (90 days)")
    assert messages.done(output["scan"]) == f"mark: {output['until']}"
    assert not list(home.scans.iterdir())

    later = messages._iso(datetime.now(timezone.utc))
    home.session(_user("later") | {"timestamp": later}, name="next")
    output, text = home.scan(cwd=home.worktree)
    assert (_entries(text), output["basis"]) == (["later"], "last run")


def test_since_replaces_the_start(home: Home) -> None:
    home.session(_at(100, "too old"), _at(80, "old"), _at(1, "new"))
    output, text = home.scan(since=_ago(days=2))
    assert (_entries(text), output["basis"]) == (["new"], "--since")


def test_the_record_is_kept_when_messages_were_skipped(home: Home) -> None:
    messages.done(home.scan()[0]["scan"])
    before = home.marks.read_text(encoding="utf-8")
    skipped = home.scan(since=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat())[0]
    assert messages.done(skipped["scan"]).startswith("mark: kept ")
    assert home.marks.read_text(encoding="utf-8") == before


def test_the_record_never_moves_back(home: Home) -> None:
    older, newer = home.scan()[0], home.scan()[0]
    messages.done(newer["scan"])
    assert messages.done(older["scan"]).startswith(f"mark: kept {newer['until']}")


def test_other_repositories_keep_their_records(home: Home) -> None:
    home.marks.parent.mkdir(parents=True, exist_ok=True)
    home.marks.write_text(json.dumps({"other": "2026-11-01T00:00:00Z"}), encoding="utf-8")
    messages.done(home.scan()[0]["scan"])
    marks = json.loads(home.marks.read_text(encoding="utf-8"))
    assert len(marks) == 2 and marks["other"] == "2026-11-01T00:00:00Z"


def test_done_deletes_nothing_outside_its_own_directory(home: Home, tmp_path: Path) -> None:
    scanned = home.scan()[0]["scan"]
    outside = home.scans.parent / scanned  # a copy of a scan, reachable as a relative path
    shutil.copytree(home.scans / scanned, outside)
    for value in (str(outside), f"../{scanned}", "..", ".", "", f"{scanned}/..", "20260101T000000Z-missing"):
        with pytest.raises(messages.RuminateError):
            messages.done(value)
    assert (outside / messages.SCAN_FILE).exists() and (home.scans / scanned).is_dir()
    assert not home.marks.exists()


@pytest.mark.parametrize("record", ["{broken", "{}", "[]", '{"repository": "r", "since": "x", "until": "y"}'])
def test_done_stops_on_a_broken_scan_record(home: Home, record: str) -> None:
    scanned = home.scan()[0]["scan"]
    (home.scans / scanned / messages.SCAN_FILE).write_text(record, encoding="utf-8")
    with pytest.raises(messages.RuminateError):
        messages.done(scanned)
    assert not home.marks.exists()


def test_done_in_parallel_loses_no_record(home: Home) -> None:
    scans = []
    for number in range(3):
        scans.append(home.scan()[0]["scan"])
        record_file = home.scans / scans[-1] / messages.SCAN_FILE
        record = json.loads(record_file.read_text(encoding="utf-8")) | {"repository": f"r{number}"}
        record_file.write_text(json.dumps(record), encoding="utf-8")
    with ThreadPoolExecutor(3) as pool:
        lines = list(pool.map(messages.done, scans))
    assert all(re.fullmatch(r"mark: \d{4}\S+Z", line) for line in lines)
    assert set(json.loads(home.marks.read_text(encoding="utf-8"))) == {"r0", "r1", "r2"}


def test_a_failed_scan_leaves_no_messages_behind(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    home.session(_user("text"))
    write = Path.write_text

    def fail(path: Path, *args: object, **kwargs: object) -> int:
        write(path, *args, **kwargs)
        if path.name.startswith("messages-"):
            raise OSError("disk full")
        return 0

    monkeypatch.setattr(Path, "write_text", fail)
    with pytest.raises(OSError, match="disk full"):
        messages.scan(home.repo, None)
    assert not list(home.scans.iterdir())


def test_unfinished_scans_are_deleted_after_a_week(home: Home) -> None:
    def named(days: float) -> Path:
        directory = home.scans / f"{NOW - timedelta(days=days):%Y%m%dT%H%M%SZ}-abc"
        directory.mkdir(parents=True)
        return directory

    old, recent = named(7.5), named(6.5)
    undated = home.scans / "20260230T000000Z-abc"
    undated.mkdir()
    scanned = home.scan()[0]["scan"]
    assert {path.name for path in home.scans.iterdir()} == {recent.name, undated.name, scanned}
    assert not old.exists()


def test_an_unfinished_scan_that_another_run_deletes_first_is_no_error(
        home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    old = home.scans / "20260101T000000Z-abc"
    old.mkdir(parents=True)
    rmtree = shutil.rmtree

    def late(path: Path) -> None:
        rmtree(path)
        rmtree(path)

    monkeypatch.setattr(messages.shutil, "rmtree", late)
    scanned = messages.scan(home.repo, None)
    assert [f"scan: {path.name}" for path in home.scans.iterdir()] == [line for line in scanned if line.startswith("scan: ")]


def test_an_unfinished_scan_that_cannot_be_deleted_is_an_error(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    old = home.scans / "20260101T000000Z-abc"
    old.mkdir(parents=True)

    def fail(path: Path) -> None:
        raise PermissionError(f"in use: {path}")

    monkeypatch.setattr(messages.shutil, "rmtree", fail)
    with pytest.raises(OSError, match="in use"):
        messages.scan(home.repo, None)
    assert [path.name for path in home.scans.iterdir()] == [old.name]


@pytest.mark.parametrize("content", ["{broken", "[]", '{"other": "yesterday"}'])
def test_a_broken_record_is_an_error_and_stays(home: Home, content: str) -> None:
    scanned = home.scan()[0]["scan"]
    home.marks.parent.mkdir(parents=True, exist_ok=True)
    home.marks.write_text(content, encoding="utf-8")
    for command in (lambda: messages.scan(home.repo, None), lambda: messages.done(scanned)):
        with pytest.raises(messages.RuminateError):
            command()
    assert home.marks.read_text(encoding="utf-8") == content
    assert (home.scans / scanned).is_dir()


# Arguments and settings


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8")


def test_errors_exit_1_with_one_line(home: Home, tmp_path: Path) -> None:
    env_free = tmp_path / "not-a-repository"
    env_free.mkdir()
    for args, cwd in ((("scan",), env_free), (("done", str(env_free)), home.repo)):
        result = _run(*args, cwd=cwd)
        assert result.returncode == 1 and not result.stdout
        assert result.stderr.startswith("error: ") and len(result.stderr.splitlines()) == 1


def test_an_invalid_since_is_an_error(home: Home) -> None:
    with pytest.raises(messages.RuminateError, match="--since"):
        messages.scan(home.repo, "last week")


def test_local_settings_override_the_defaults(tmp_path: Path) -> None:
    shutil.copy(SKILL_DIR / "config.conf", tmp_path)
    assert messages.load_config(tmp_path) == {"FIRST_RUN_DAYS": 90, "MAX_MESSAGE_CHARS": 600}
    (tmp_path / "config.local.conf").write_text("# mine\nFIRST_RUN_DAYS = 30\n", encoding="utf-8")
    assert messages.load_config(tmp_path) == {"FIRST_RUN_DAYS": 30, "MAX_MESSAGE_CHARS": 600}


@pytest.mark.parametrize("line", ["FIRST_RUN_DAYS=0", "FIRST_RUN_DAYS=", "OTHER=1", "FIRST_RUN_DAYS",
                                  "FIRST_RUN_DAYS=1\nFIRST_RUN_DAYS=2"])
def test_invalid_settings_are_errors(tmp_path: Path, line: str) -> None:
    shutil.copy(SKILL_DIR / "config.conf", tmp_path)
    (tmp_path / "config.local.conf").write_text(line + "\n", encoding="utf-8")
    with pytest.raises(messages.RuminateError, match="config.local.conf"):
        messages.load_config(tmp_path)


def test_the_skill_names_every_setting_and_existing_commands() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in text for key in messages.CONFIG_KEYS)
    commands = re.findall(r"uv run --no-project ~/\.agents/skills/ruminate/scripts/messages\.py (\w+)", text)
    assert set(commands) == {"scan", "done"}
