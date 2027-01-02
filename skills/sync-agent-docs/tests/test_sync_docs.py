"""Tests for sync-agent-docs' sync_docs.py, on local git repositories only.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "sync_docs.py"

spec = importlib.util.spec_from_file_location("sync_agent_docs", SCRIPT)
sync_docs = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = sync_docs  # dataclasses look the module up while the class is built
spec.loader.exec_module(sync_docs)

GIT = shutil.which("git")
COPIES = ".agents/docs/common"
OLD = {"a.md": "# A\n\nold a\n", "b.md": "# B\n\nsame b\n", "c.md": "# C\n\nold c\n"}
NEW = {"a.md": "# A\n\nnew a\n", "b.md": "# B\n\nsame b\n", "c.md": "# C\n\nnew c\n"}


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8", env=env).stdout.strip()


def _commit(repo: Path, files: dict[str, str | bytes], push: bool = False) -> str:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "--allow-empty", "-m", "change")
    if push:
        _git(repo, "push", "--quiet", "origin", "HEAD")
    return _git(repo, "rev-parse", "HEAD")


def _repo(path: Path, origin: bool = True, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "--quiet", "-b", branch)
    _git(path, "config", "core.autocrlf", "false")
    if origin:
        bare = path.parent.parent / "remotes" / f"{path.name}.git"
        bare.mkdir(parents=True)
        _git(bare, "init", "--quiet", "--bare", "-b", branch)
        _git(path, "remote", "add", "origin", str(bare))
    return path


class Source:
    """The agent-skills side: `old` and `new` are the commits of OLD and NEW."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.old = _commit(repo, {f"agent-docs/{name}": text for name, text in OLD.items()}, push=True)
        self.new = _commit(repo, {f"agent-docs/{name}": text for name, text in NEW.items()}, push=True)

    def copy(self, name: str, body: str | None = None, commit: str | None = None, blank: bool = False,
             crlf: bool = False) -> bytes:
        text = f"{_line(name, commit or self.old)}\n{'\n' if blank else ''}{OLD[name] if body is None else body}"
        return (text.replace("\n", "\r\n") if crlf else text).encode()

    def latest(self, name: str, blank: bool = False, crlf: bool = False) -> bytes:
        return self.copy(name, NEW[name], self.new, blank, crlf)


def _line(name: str, commit: str, place: str = "ribuka/agent-skills") -> str:
    return f"<!-- source: {place}/agent-docs/{name} @ {commit} -->"


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    repo = _repo(tmp_path / "repos" / "agent-skills")
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    (skill_dir / "config.conf").write_text("REPOS_DIR=\n", encoding="utf-8")
    monkeypatch.setattr(sync_docs, "SOURCE_REPO", repo)
    monkeypatch.setattr(sync_docs, "SKILL_DIR", skill_dir)
    return Source(repo)


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return _repo(tmp_path / "work" / "target", origin=False)


def _place(repo: Path, copies: dict[str, bytes]) -> None:
    folder = repo / COPIES
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in copies.items():
        (folder / name).write_bytes(content)


def _files(repo: Path) -> dict[str, bytes]:
    return {path.relative_to(repo).as_posix(): path.read_bytes() for path in repo.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(repo).parts}


def _run(capsys: pytest.CaptureFixture[str], *args: object) -> tuple[int, list[str]]:
    code = sync_docs.main([str(arg) for arg in args])
    return code, capsys.readouterr().out.splitlines()


def _expect_no_rewrite(capsys: pytest.CaptureFixture[str], repo: Path) -> None:
    """Run sync again and check that it writes no file."""
    times = {path: path.stat().st_mtime_ns for path in (repo / COPIES).iterdir()}
    code, lines = _run(capsys, "sync", "--repo", repo)
    assert code == 0
    assert {line.split(": ")[1] for line in lines[1:]} <= {"up-to-date", "not-copied", "not-in-original"}
    assert {path: path.stat().st_mtime_ns for path in (repo / COPIES).iterdir()} == times


# The state of a file


@pytest.mark.parametrize("crlf", [False, True])
@pytest.mark.parametrize("blank", [False, True])
def test_the_blank_line_and_the_newlines_are_not_a_change(source: Source, blank: bool, crlf: bool) -> None:
    originals = sync_docs.load_originals()
    assert sync_docs.judge("a.md", source.copy("a.md", blank=blank, crlf=crlf), originals).state == "behind"
    assert sync_docs.judge("a.md", source.latest("a.md", blank, crlf), originals).state == "up-to-date"


def test_each_state_is_told_apart(source: Source) -> None:
    originals = sync_docs.load_originals()
    other = "1" * 40
    legacy = f"<!-- source: someone/app/.agents/docs/common/a.md @ {source.old} -->\n"
    cases = {
        "missing copy": (None, "not-copied"),
        "no source line": (NEW["a.md"].encode(), "no-source"),
        "latest": (source.latest("a.md"), "up-to-date"),
        "unchanged since the recorded commit": (source.copy("b.md"), "up-to-date"),
        "short commit": (source.copy("a.md", commit=source.old[:7]), "behind"),
        "other repository name": (f"{_line('a.md', source.old, 'x/y')}\n{OLD['a.md']}".encode(), "behind"),
        "latest body, older commit": (source.copy("a.md", NEW["a.md"]), "source-outdated"),
        "latest body, unknown commit": (source.copy("a.md", NEW["a.md"], other), "source-outdated"),
        "latest body, other form": ((legacy + NEW["a.md"]).encode(), "source-outdated"),
        "older body, unknown commit": (source.copy("a.md", commit=other), "unknown"),
        "older body, other form": ((legacy + OLD["a.md"]).encode(), "unknown"),
        "older body, other file's line": (f"{_line('b.md', source.old)}\n{OLD['a.md']}".encode(), "unknown"),
        "older body, commit too short": (source.copy("a.md", commit=source.old[:6]), "unknown"),
        "own change": (source.copy("a.md", OLD["a.md"] + "own\n"), "modified"),
        "two blank lines": (source.copy("a.md", "\n" + OLD["a.md"], blank=True), "modified"),
        "no newline at the end": (source.copy("a.md", OLD["a.md"].rstrip("\n")), "modified"),
    }
    names = {"unchanged since the recorded commit": "b.md"}
    found = {case: sync_docs.judge(names.get(case, "a.md"), raw, originals).state for case, (raw, _) in cases.items()}
    assert found == {case: state for case, (_, state) in cases.items()}
    assert sync_docs.judge("own.md", b"text\n", originals).state == "not-in-original"


# sync


@pytest.mark.parametrize("crlf", [False, True])
@pytest.mark.parametrize("blank", [False, True])
def test_sync_updates_old_copies_and_keeps_their_layout(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str], blank: bool, crlf: bool) -> None:
    _place(target, {"a.md": source.copy("a.md", blank=blank, crlf=crlf),
                    "b.md": source.copy("b.md", commit="1" * 40, blank=blank, crlf=crlf),
                    "own.md": b"own\n"})
    expected = [f"latest: {source.new}", "a.md: updated", "b.md: updated", "c.md: not-copied",
                "own.md: not-in-original"]
    assert _run(capsys, "sync", "--repo", target) == (0, expected)
    after = {f"{COPIES}/a.md": source.latest("a.md", blank, crlf), f"{COPIES}/b.md": source.latest("b.md", blank, crlf),
             f"{COPIES}/own.md": b"own\n"}
    assert _files(target) == after
    _expect_no_rewrite(capsys, target)


@pytest.mark.parametrize("state", ["modified", "unknown", "no-source"])
def test_sync_writes_nothing_when_one_copy_must_be_kept(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str], state: str) -> None:
    raw = {"modified": source.copy("a.md", OLD["a.md"] + "own\n"),
           "unknown": source.copy("a.md", "# A\n\nown\n", "1" * 40),
           "no-source": b"# A\n\nown\n"}[state]
    _place(target, {"a.md": raw, "c.md": source.copy("c.md")})
    before = _files(target)
    code, lines = _run(capsys, "sync", "--repo", target, "--add", "b.md")
    assert code == 3
    assert lines[1:5] == [f"a.md: {state}", "b.md: not-copied", "c.md: behind", "diff: a.md"]
    assert lines[-1] == "stopped: nothing was written"
    if state == "modified":
        assert lines[5:7] == ["--- a.md (recorded original)", "+++ a.md (copy)"]
        assert [line for line in lines[7:] if line[0] in "+-"] == ["+own"]
    else:
        assert lines[5:7] == ["--- a.md (copy)", "+++ a.md (latest original)"]
        assert [line for line in lines[7:] if line[0] in "+-"] == ["-own", "+new a"]
    assert _files(target) == before


def test_overwrite_applies_only_to_the_named_files(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _place(target, {"a.md": source.copy("a.md", "own\n", blank=True, crlf=True), "b.md": b"\r\nown\r\n",
                    "c.md": source.copy("c.md", "own\n")})
    before = _files(target)
    code, lines = _run(capsys, "sync", "--repo", target, "--overwrite", "a.md", "--overwrite", "b.md")
    assert code == 3
    assert [line for line in lines if line.startswith("diff:")] == ["diff: c.md"]
    assert _files(target) == before

    _place(target, {"c.md": source.copy("c.md")})
    code, lines = _run(capsys, "sync", "--repo", target, "--overwrite", "a.md", "--overwrite", "b.md",
                       "--overwrite", "c.md")
    assert (code, lines[1:]) == (0, ["a.md: overwritten", "b.md: overwritten", "c.md: updated"])
    assert _files(target) == {f"{COPIES}/a.md": source.latest("a.md", blank=True, crlf=True),
                              f"{COPIES}/b.md": source.latest("b.md", crlf=True),
                              f"{COPIES}/c.md": source.latest("c.md")}
    _expect_no_rewrite(capsys, target)


def test_add_starts_a_repository_without_copies(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines = _run(capsys, "sync", "--repo", target, "--add", "b.md")
    assert (code, lines[1:]) == (0, ["a.md: not-copied", "b.md: added", "c.md: not-copied"])
    assert _files(target) == {f"{COPIES}/b.md": source.latest("b.md")}
    _expect_no_rewrite(capsys, target)


@pytest.mark.parametrize("start", ["sub", "sub/file.txt"])
def test_sync_finds_the_working_tree_from_a_path_in_a_linked_worktree(
        source: Source, target: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], start: str) -> None:
    _commit(target, {f"{COPIES}/a.md": source.copy("a.md"), "sub/file.txt": "x"})
    linked = tmp_path / "work" / "linked"
    _git(target, "worktree", "add", "--quiet", "--detach", str(linked))
    assert _run(capsys, "sync", "--repo", linked / start)[0] == 0
    assert _files(linked)[f"{COPIES}/a.md"] == source.latest("a.md")
    assert _files(target)[f"{COPIES}/a.md"] == source.copy("a.md")
    assert _git(linked, "diff", "--cached", "--name-only") == ""


def test_a_failed_write_keeps_the_files_before_it(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _place(target, {"a.md": source.copy("a.md"), "c.md": source.copy("c.md")})
    replace = os.replace

    def fail_on_c(old: Path, new: Path) -> None:
        if Path(new).name == "c.md":
            raise PermissionError("denied")
        replace(old, new)

    monkeypatch.setattr(sync_docs.os, "replace", fail_on_c)
    code, lines = _run(capsys, "sync", "--repo", target)
    assert (code, lines[1:]) == (1, ["a.md: updated", "b.md: not-copied", "error: denied"])
    assert _files(target) == {f"{COPIES}/a.md": source.latest("a.md"), f"{COPIES}/c.md": source.copy("c.md")}

    monkeypatch.undo()
    monkeypatch.setattr(sync_docs, "SOURCE_REPO", source.repo)
    assert _run(capsys, "sync", "--repo", target)[1][1:] == ["a.md: up-to-date", "b.md: not-copied", "c.md: updated"]


def test_a_temporary_file_of_another_run_is_kept(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    left = f".a.md.{os.getpid()}.tmp"
    _place(target, {"a.md": source.copy("a.md"), left: b"left over\n"})
    before = _files(target)
    assert _run(capsys, "sync", "--repo", target)[0] == 1
    assert _files(target) == before


# The latest originals


def test_local_changes_of_agent_skills_are_not_used(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _commit(source.repo, {"agent-docs/a.md": "not pushed\n"})
    (source.repo / "agent-docs" / "a.md").write_text("not committed\n", encoding="utf-8")
    _place(target, {"a.md": source.copy("a.md")})
    assert _run(capsys, "sync", "--repo", target)[0] == 0
    assert _files(target) == {f"{COPIES}/a.md": source.latest("a.md")}


def test_an_old_local_main_is_not_used(source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(source.repo, "reset", "--quiet", "--hard", source.old)
    _git(source.repo, "update-ref", "refs/remotes/origin/main", source.old)
    _place(target, {"a.md": source.copy("a.md")})
    assert _run(capsys, "sync", "--repo", target)[0] == 0
    assert _files(target) == {f"{COPIES}/a.md": source.latest("a.md")}


# Errors


def _expect_error(capsys: pytest.CaptureFixture[str], target: Path, pattern: str, *args: object) -> None:
    before = _files(target)
    code, lines = _run(capsys, *args)
    assert code == 1
    assert len(lines) == 1 and re.search(rf"^error: .*{pattern}", lines[0])
    assert _files(target) == before


@pytest.mark.parametrize("command", ["check", "sync"])
def test_an_unreachable_origin_stops_both_commands(
        source: Source, target: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str) -> None:
    _place(target, {"a.md": source.copy("a.md")})
    _git(source.repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    args = ["sync", "--repo", target] if command == "sync" else ["check"]
    _expect_error(capsys, target, "git fetch failed", *args)


def test_a_timeout_is_an_error(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _place(target, {"a.md": source.copy("a.md")})
    monkeypatch.setattr(sync_docs, "GIT_TIMEOUT_SECONDS", 0)
    _expect_error(capsys, target, "timed out", "sync", "--repo", target)


@pytest.mark.parametrize(("options", "expected"), [
    ("-i key", "-i key -o BatchMode=yes"),
    ("-o BatchMode=no", "-o BatchMode=yes -o BatchMode=yes"),
    ("-obatchmode=no -i key", "-obatchmode=yes -i key -o BatchMode=yes"),
    ("-o 'BatchMode no'", "-o BatchMode yes -o BatchMode=yes"),
    ("-F 'work/BatchMode=no/config'", "-F work/BatchMode=no/config -o BatchMode=yes"),
])
@pytest.mark.parametrize("place", ["environment", "config"])
def test_ssh_does_not_ask_for_input(
        source: Source, target: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch, place: str, options: str, expected: str) -> None:
    log = tmp_path / "ssh.log"
    script = tmp_path / "ssh.py"
    script.write_text(f"import sys\nwith open({log.as_posix()!r}, 'a') as log:\n"
                      "    print(*sys.argv[1:], file=log)\nsys.exit(1)\n", encoding="utf-8")
    command = f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}" {options}'
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    if place == "environment":
        monkeypatch.setenv("GIT_SSH_COMMAND", command)
    else:
        _git(source.repo, "config", "core.sshCommand", command)
    _git(source.repo, "remote", "set-url", "origin", "ssh://git@host.invalid/repo.git")
    _place(target, {"a.md": source.copy("a.md")})
    _expect_error(capsys, target, "git fetch failed", "sync", "--repo", target)
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls and all(call.startswith(expected) for call in calls)


def test_an_origin_main_without_originals_is_an_error(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.rmtree(source.repo / "agent-docs")
    _commit(source.repo, {}, push=True)
    _place(target, {"a.md": source.copy("a.md")})
    _expect_error(capsys, target, "no agent-docs/", "sync", "--repo", target)


def test_a_path_outside_a_repository_is_an_error(
        source: Source, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "plain"
    plain.mkdir()
    _expect_error(capsys, plain, "git rev-parse failed", "sync", "--repo", plain, "--add", "a.md")


def test_a_repository_without_copies_needs_add(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _expect_error(capsys, target, "no copies", "sync", "--repo", target)


@pytest.mark.parametrize(("option", "name", "pattern"), [
    ("--overwrite", "b.md", "there is no copy"),
    ("--overwrite", "own.md", "not in the latest originals"),
    ("--add", "x.md", "not in the latest originals"),
    ("--add", "a.md", "there is already something"),
])
def test_an_option_that_does_not_fit_its_file_is_an_error(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str], option: str, name: str,
        pattern: str) -> None:
    _place(target, {"a.md": source.copy("a.md"), "own.md": b"own\n"})
    _expect_error(capsys, target, pattern, "sync", "--repo", target, option, name)


def _link(link: Path, to: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(to, target_is_directory=to.is_dir())
    except OSError as error:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"cannot create a symbolic link: {error}")


@pytest.mark.parametrize("own_text", [False, True])
@pytest.mark.parametrize("linked", ["file", "folder"])
def test_a_copy_that_leads_outside_the_working_tree_is_an_error(
        source: Source, target: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], linked: str,
        own_text: bool) -> None:
    content = b"private text\n" if own_text else source.copy("a.md")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.md").write_bytes(content)
    _link(target / COPIES / "a.md" if linked == "file" else target / COPIES,
          outside / "a.md" if linked == "file" else outside)
    # One line of output: the text of the outside file is not shown in a diff.
    _expect_error(capsys, target, "outside", "sync", "--repo", target)
    assert (outside / "a.md").read_bytes() == content


@pytest.mark.parametrize("names", [["C:x.md"], ["C:\\x.md"], ["..\\x.md"], ["/x.md"], ["a.md:x.md"], ["a b.md"],
                                   ["x.md", "X.md"]])
def test_original_names_that_could_lead_to_another_file_are_an_error(names: list[str]) -> None:
    with pytest.raises(sync_docs.SyncError):
        sync_docs.check_original_names(names)


def test_sync_stops_on_an_original_with_such_a_name(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _commit(source.repo, {"agent-docs/a b.md": "text\n"}, push=True)
    _place(target, {"a.md": source.copy("a.md")})
    _expect_error(capsys, target, "the name may only have", "sync", "--repo", target)


def test_add_does_not_replace_a_file_that_differs_only_in_case(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _place(target, {"A.md": b"own\n"})
    if not (target / COPIES / "a.md").exists():
        pytest.skip("the file system tells upper and lower case apart")
    _expect_error(capsys, target, "there is already something", "sync", "--repo", target, "--add", "a.md")


def test_a_copy_that_is_a_link_to_another_copy_is_an_error(
        source: Source, target: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _place(target, {"b.md": source.latest("b.md")})
    _link(target / COPIES / "a.md", target / COPIES / "b.md")
    _expect_error(capsys, target, "another file", "sync", "--repo", target, "--overwrite", "a.md")


@pytest.mark.parametrize(("value", "pattern"), [("relative/path", "not an absolute path"),
                                                ("{tmp}/missing", "not an existing folder")])
def test_a_wrong_repos_dir_is_an_error(
        source: Source, target: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str,
        pattern: str) -> None:
    config = sync_docs.SKILL_DIR / "config.local.conf"
    config.write_text(f"REPOS_DIR={value.replace('{tmp}', str(tmp_path))}\n", encoding="utf-8")
    _expect_error(capsys, target, pattern, "check")


def test_wrong_arguments_exit_2() -> None:
    with pytest.raises(SystemExit) as error:
        sync_docs.main(["sync"])
    assert error.value.code == 2


# check


def _state(repo: Path) -> tuple[dict[str, bytes], str, str, str]:
    return (_files(repo), _git(repo, "branch", "--show-current"), _git(repo, "status", "--porcelain"),
            _git(repo, "for-each-ref", "refs/heads"))


def test_check_reads_what_is_published_and_changes_nothing(
        source: Source, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repos = tmp_path / "repos"

    def copies(**files: bytes) -> dict[str, bytes]:
        return {f"{COPIES}/{name}.md": raw for name, raw in files.items()}

    current = {name: source.latest(f"{name}.md") for name in ("a", "b", "c")}

    # The local main is older than origin; the default branch has another name.
    stale = _repo(repos / "stale-clone", branch="trunk")
    first = _commit(stale, copies(a=source.copy("a.md")), push=True)
    _commit(stale, copies(**current), push=True)
    _git(stale, "reset", "--quiet", "--hard", first)
    _git(stale, "update-ref", "refs/remotes/origin/trunk", first)

    # Work in progress on another branch; origin/HEAD does not exist.
    busy = _repo(repos / "busy")
    _commit(busy, copies(**{**current, "a": source.copy("a.md")}), push=True)
    _git(busy, "switch", "--quiet", "-c", "feature")
    _commit(busy, copies(a=b"rewritten\n"))
    _place(busy, {"b.md": b"not committed\n"})
    assert _git(busy, "for-each-ref", "refs/remotes/origin/HEAD") == ""

    local = _repo(repos / "local-only", origin=False)
    _commit(local, copies(a=source.copy("a.md", "own\n"), b=source.copy("b.md", commit="1" * 40)))

    _commit(_repo(repos / "originals"), copies(a=NEW["a.md"].encode()), push=True)
    _commit(_repo(repos / "no-docs"), {"README.md": "x"}, push=True)
    _repo(repos / "no-commit", origin=False)
    (repos / "plain-folder").mkdir()

    broken = _repo(repos / "broken")
    _commit(broken, copies(a=source.copy("a.md")), push=True)
    _git(broken, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    _git(busy, "worktree", "add", "--quiet", "--detach", str(repos / "busy-linked"), "main")

    watched = [stale, busy, local, broken]
    before = [_state(repo) for repo in watched]
    code, lines = _run(capsys, "check")
    assert code == 1
    assert lines[:3] == [f"latest: {source.new}", f"scanned: 8 repositories in {repos}",
                         lines[2]]
    assert lines[2].startswith("error: broken: git fetch failed")
    assert lines[3:] == ["repo: busy: behind", "  a.md: behind",
                         "repo: local-only: blocked", "  a.md: modified", "  b.md: source-outdated",
                         "  c.md: not-copied",
                         "repo: stale-clone: up-to-date"]
    assert [_state(repo) for repo in watched] == before


def test_check_succeeds_when_repositories_are_only_outdated(
        source: Source, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = tmp_path / "elsewhere"
    _commit(_repo(other / "repo-a", origin=False), {f"{COPIES}/b.md": source.copy("b.md", commit="1" * 40)})
    (sync_docs.SKILL_DIR / "config.local.conf").write_text(f"REPOS_DIR={other}\n", encoding="utf-8")
    code, lines = _run(capsys, "check")
    assert (code, lines[1:]) == (0, [f"scanned: 1 repositories in {other}", "repo: repo-a: behind",
                                     "  a.md: not-copied", "  b.md: source-outdated", "  c.md: not-copied"])


def test_the_script_finds_agent_skills_from_a_linked_worktree(source: Source, tmp_path: Path) -> None:
    skill = source.repo / "skills" / "sync-agent-docs"
    shutil.copytree(SKILL_DIR, skill, ignore=shutil.ignore_patterns("config.local.conf", "__pycache__", "tests"))
    _commit(source.repo, {}, push=True)
    _commit(_repo(tmp_path / "repos" / "repo-a", origin=False), {f"{COPIES}/a.md": source.copy("a.md")})
    linked = tmp_path / "worktrees" / "feature"
    _git(source.repo, "worktree", "add", "--quiet", "--detach", str(linked))
    script = linked / "skills" / "sync-agent-docs" / "scripts" / "sync_docs.py"
    result = subprocess.run([sys.executable, str(script), "check"], capture_output=True, text=True,
                            encoding="utf-8", check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines[1] == f"scanned: 2 repositories in {tmp_path / 'repos'}"
    assert lines[2:4] == ["repo: repo-a: behind", "  a.md: behind"]


# SKILL.md


def test_the_documented_commands_match_the_script(capsys: pytest.CaptureFixture[str]) -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    call = "uv run --no-project ~/.agents/skills/sync-agent-docs/scripts/sync_docs.py"
    assert text.count("sync_docs.py") == text.count(call)
    assert set(re.findall(rf"{re.escape(call)} (\w+)", text)) == {"check", "sync"}
    with pytest.raises(SystemExit):
        sync_docs.main(["sync", "--help"])
    assert set(re.findall(r"--(?!no-project)[a-z]+", text)) <= set(re.findall(r"--[a-z]+", capsys.readouterr().out))
