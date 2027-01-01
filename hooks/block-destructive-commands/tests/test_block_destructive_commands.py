"""Tests for the PreToolUse hook that blocks commands that destroy work.

Run with: uv run --no-project --with pytest -m pytest hooks/block-destructive-commands/tests
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "block_destructive_commands.py"
spec = importlib.util.spec_from_file_location("block_destructive_commands", SCRIPT)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "full" / "sub").mkdir(parents=True)
    (tmp_path / "full" / "a.txt").write_text("a")
    (tmp_path / "full" / "sub" / "b.txt").write_text("b")
    (tmp_path / "full[1]").mkdir()
    (tmp_path / "full[1]" / "c.txt").write_text("c")
    (tmp_path / "empty").mkdir()
    (tmp_path / "file.txt").write_text("f")
    (tmp_path / "x.jpg").write_text("x")
    return tmp_path


def run_hook(monkeypatch, capsys, command: str, cwd: str) -> str:
    data = json.dumps({"tool_input": {"command": command}, "cwd": cwd})
    stdin = SimpleNamespace(buffer=io.BytesIO(data.encode("utf-8")))
    monkeypatch.setattr(hook.sys, "stdin", stdin)
    hook.main()
    return capsys.readouterr().out


def nonempty_reason(word: str) -> str:
    return (
        f"Cannot delete a non-empty directory ({word}). rm -r is allowed only for a"
        " folder below tmp/ of a linked git worktree that git ignores, when the folder"
        " and everything in it were created after this session started (outside Claude"
        f" Code, also only when it contains no links). Otherwise: {hook.HOW_TO}"
    )


ALLOWED = [
    "rm file.txt",
    "rm -f *.jpg",
    "rm -rf empty",
    "rm -rf nonexistent",
    "rmdir empty",
    "rm -rf file.txt empty 2>/dev/null; ls",
    "cd <tree> && rm -r empty",
    "git status && git diff",
    "git commit -F - <<'EOF'\nfix: avoid shutil.rmtree and rm -rf tmp\nEOF",
    "uv run -m pytest 2>&1 | tail -2",
    "find <tree> -type d -empty -delete",
    "find <tree> -name '*.txt'",
    "echo 'rm -rf tmp' > /dev/null",
    "git clean -n",
    "git clean --dry-run -d",
    "uv run - <<'EOF'\ns = s.replace('shutil.rmtree(x)', 'shutil.rmtree(y)')\nEOF",
    "(cd full) && rm -rf empty",
    "cat <<'EOF'\n$(rm -rf full)\nEOF",
    "if [ -d empty ]; then rmdir empty; fi",
    "timeout 10 ls",
    "find <tree> -type d -empty -delete -print",
    "echo '$(rm -rf full)'",
    "echo ok # $(rm -rf full)",
    "cd full && rm -f sub/b.txt && rmdir sub",
    'cd full; echo "$(ls sub)"',
    "env -C full ls",
    "git status && cd full; rm -rf nonexistent",
    'echo ok > "$(echo out.txt)"',
    "env -C full bash <<'EOF'\nrm -rf nonexistent\nEOF",
    "git commit -F - <<'EOF'\nmsg\nEOF\ngh pr create --body \"$(cat <<'EOF'\nbody\nEOF\n)\"",
    "gh pr create --body \"$(cat <<'EOF'\nbody\nEOF\n)\"",
    "find <tree>/full",
    "rm <tree>/full/a.txt <tree>/full/sub/b.txt && rmdir <tree>/full/sub <tree>/full",
]

DENIED = [
    "rm -rf full",
    "rm -fr full",
    "rm -r -f full",
    "rm -R full",
    "rm --recursive full",
    "rm -rf {empty,full}",
    "rm -rf fu*",
    "rm -rf <tree>/* <tree>/.[!.]*",
    "cd <tree> && rm -rf full",
    "rm -rf <tree>/full",
    "rm -rf x/$(date)",
    "rm -rf `pwd`/full",
    "bash -c 'rm -rf full'",
    "sudo rm -rf full",
    "env FOO=1 rm -rf full",
    "FOO=1 rm -rf full",
    "find <tree> -delete",
    "find <tree> -type f -delete",
    "find . -name __pycache__ -type d -exec rm -rf {} +",
    "ls | xargs rm -rf",
    "git clean -fdx",
    "git -C sub --no-pager -c core.pager=cat clean -fd",
    "git --git-dir=.git --work-tree=. clean -f",
    "uv run python -c \"import shutil; shutil.rmtree('full')\"",
    "uv run - <<'PY'\nimport shutil\nshutil.rmtree('full')\nPY",
    'powershell -Command "Remove-Item -Recurse -Force full"',
    "cmd //c rd /s /q full",
    "npx rimraf tmp",
    "node -e \"require('fs').rmSync('full', {recursive: true})\"",
    "rm -rf 'full",
    "if true; then rm -rf full; fi",
    "for item in full; do rm -rf full; done",
    'echo "$(rm -rf full)"',
    'echo "`rm -rf full`"',
    "(cd empty); rm -rf full",
    "cd missing; rm -rf full",
    "cd empty | true; rm -rf full",
    "cd empty || rm -rf full",
    "bash <<'EOF'\nrm -rf full\nEOF",
    "cat <<EOF\n$(rm -rf full)\nEOF",
    "rm -rf 'full[1]'",
    "timeout 10 rm -rf full",
    "timeout -s KILL 10 bash -c 'rm -rf full'",
    "nice -n 10 rm -rf full",
    "sudo -u root rm -rf full",
    "watch_wrapper=1 timeout --foreground 5s rm -rf full",
    "find full ! -empty -delete",
    "find full -not -empty -delete",
    "find full -empty -o -delete",
    "find full -delete -empty",
    "if false; then cd empty; fi; rm -rf full",
    "git status && cd empty; rm -rf full",
    'cd full; echo "$(rm -rf sub)"',
    "cd full; echo `rm -rf sub`",
    "cd full; bash <<'EOF'\nrm -rf sub\nEOF",
    "cd full; cat <<EOF\n$(rm -rf sub)\nEOF",
    "env -C full rm -rf sub",
    "env --chdir=full rm -rf sub",
    "sudo -D full rm -rf sub",
    'echo ok > "$(rm -rf full)"',
    'cat < "$(rm -rf full)"',
    "env -C full bash <<'EOF'\nrm -rf sub\nEOF",
    "env --chdir=full bash <<'EOF'\nrm -rf sub\nEOF",
    "x=\"$(bash <<'EOF'\nrm -rf <tree>/full\nEOF\n)\"",
    "git commit -F - <<'EOF'\nmsg\nEOF\nx=\"$(bash <<'EOF'\nrm -rf <tree>/full\nEOF\n)\"",
    "x=\"$(python3 <<'EOF'\nimport shutil; shutil.rmtree('full')\nEOF\n)\"",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_allowed(tree, monkeypatch, capsys, command):
    command = command.replace("<tree>", tree.as_posix())
    assert run_hook(monkeypatch, capsys, command, tree.as_posix()) == ""


@pytest.mark.parametrize("command", DENIED)
def test_denied(tree, monkeypatch, capsys, command):
    command = command.replace("<tree>", tree.as_posix())
    out = run_hook(monkeypatch, capsys, command, tree.as_posix())
    decision = json.loads(out)["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"]


@pytest.mark.parametrize("command", DENIED)
def test_denied_reason_is_english(tree, monkeypatch, capsys, command):
    command = command.replace("<tree>", tree.as_posix())
    out = run_hook(monkeypatch, capsys, command, tree.as_posix())
    assert json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"].isascii()


def test_rm_leaves_tree_untouched_when_denied(tree, monkeypatch, capsys):
    run_hook(monkeypatch, capsys, "rm -rf full", tree.as_posix())
    assert (tree / "full" / "sub" / "b.txt").is_file()


def test_variable_pointing_to_nonexistent_path_is_allowed(tree, monkeypatch, capsys):
    monkeypatch.setenv("TARGET_DIR", (tree / "nonexistent").as_posix())
    assert run_hook(monkeypatch, capsys, 'rm -rf "$TARGET_DIR"', tree.as_posix()) == ""


def test_unset_variable_is_denied(tree, monkeypatch, capsys):
    monkeypatch.delenv("TARGET_DIR", raising=False)
    out = run_hook(monkeypatch, capsys, 'rm -rf "$TARGET_DIR"', tree.as_posix())
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_variable_pointing_to_full_directory_is_denied(tree, monkeypatch, capsys):
    monkeypatch.setenv("HOME", (tree / "full").as_posix())
    out = run_hook(monkeypatch, capsys, 'rm -rf "$HOME"', tree.as_posix())
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.skipif(
    os.name != "nt", reason="Git Bash drive paths exist only on Windows"
)
def test_git_bash_drive_path_is_resolved(tree, monkeypatch, capsys):
    drive, rest = tree.as_posix().split(":", 1)
    out = run_hook(
        monkeypatch, capsys, f"rm -rf /{drive.lower()}{rest}/full", tree.as_posix()
    )
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_deny_reason_is_ascii_json(tree, monkeypatch, capsys):
    out = run_hook(monkeypatch, capsys, "rm -rf full", tree.as_posix())
    assert out.isascii()
    assert "rmdir" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]


def test_crash_reason_asks_to_split_the_command(tree, monkeypatch, capsys):
    def crash(*args):
        raise IndexError("list index out of range")

    monkeypatch.setattr(hook, "check_shell", crash)
    out = run_hook(monkeypatch, capsys, "git status", tree.as_posix())
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason == (
        "Stopped because the hook could not parse the command"
        " (IndexError: list index out of range)."
        " Split the command and run it again."
        " If it is still blocked, report it as a bug in block-destructive-commands."
    )
    assert hook.HOW_TO not in reason


def test_nonempty_dir_reason_tells_literal_rewrite(tree, monkeypatch, capsys):
    out = run_hook(monkeypatch, capsys, "rm -rf full", tree.as_posix())
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason == nonempty_reason("full")
    assert hook.HOW_TO == (
        "List its contents with `find <directory>`,"
        " pass the listed file paths to rm exactly as shown,"
        " then remove the emptied directories deepest first with rmdir."
        " Do not use wildcards such as `*` or variables in rm and rmdir targets,"
        " and do not cd in the same command."
        " If the shell's current directory is inside the directory to delete,"
        " first run cd alone to move out of it."
    )


def test_git_clean_reason_tells_literal_rewrite(tree, monkeypatch, capsys):
    out = run_hook(monkeypatch, capsys, "git clean -fd", tree.as_posix())
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason == (
        "git clean deletes untracked files in bulk, so it is not allowed."
        " List the targets with `git clean -n`"
        " and pass the listed file paths to rm exactly as shown. " + hook.DELETE_RULES
    )


RESET_REASON = "git reset --hard discards uncommitted changes, so it is not allowed."
CHECKOUT_REASON = (
    "git checkout with paths or --force discards uncommitted changes,"
    " so it is not allowed."
)
SWITCH_REASON = (
    "git switch --discard-changes discards uncommitted changes, so it is not allowed."
)
RESTORE_REASON = (
    "git restore discards uncommitted changes in the working tree,"
    " so it is not allowed. git restore --staged alone is allowed."
)
STASH_REASON = (
    "git stash clear and git stash drop/pop without stash@{n}"
    " affect entries that other worktrees share, so they are not allowed."
    " Find your entry by its message and pass its stash@{n}."
)
ASK_USER = " If it is really needed, ask the user to run it."

GIT_DENIED = [
    ("git reset --hard", RESET_REASON),
    ("git reset -q --hard HEAD~1", RESET_REASON),
    ("git -C sub reset --hard", RESET_REASON),
    ("git checkout -- a.py", CHECKOUT_REASON),
    ("git checkout .", CHECKOUT_REASON),
    ("git checkout -f main", CHECKOUT_REASON),
    ("git checkout -qf main", CHECKOUT_REASON),
    ("git checkout --force main", CHECKOUT_REASON),
    ("git switch --discard-changes main", SWITCH_REASON),
    ("git switch -f main", SWITCH_REASON),
    ("git switch --force main", SWITCH_REASON),
    ("git restore a.py", RESTORE_REASON),
    ("git restore --worktree --staged a.py", RESTORE_REASON),
    ("git restore -SW a.py", RESTORE_REASON),
    ("git restore --staged --worktre a.py", RESTORE_REASON),
    ("git reset --har", RESET_REASON),
    ("git checkout --forc main", CHECKOUT_REASON),
    ("git switch --discard main", SWITCH_REASON),
    ("git stash clear", STASH_REASON),
    ("git stash drop", STASH_REASON),
    ("git stash pop", STASH_REASON),
    ("git status && git reset --hard", RESET_REASON),
    ("GIT_TRACE=1 git stash clear", STASH_REASON),
    ("bash -c 'git reset --hard'", RESET_REASON),
]

GIT_ALLOWED = [
    "git reset --soft HEAD~1",
    "git reset HEAD a.py",
    "git checkout -b topic",
    "git checkout -bfix",
    "git checkout main",
    "git switch main",
    "git switch -c feature",
    "git restore --staged a.py",
    "git restore -S a.py",
    "git restore --stag a.py",
    "git stash list",
    "git stash push -u -m tag",
    "git stash drop stash@{2}",
    "git stash pop stash@{0}",
    "git stash apply stash@{1}",
    "git status",
    'git commit -m "git reset --hard"',
]


@pytest.mark.parametrize(("command", "reason"), GIT_DENIED)
def test_git_discarding_work_is_denied(tree, monkeypatch, capsys, command, reason):
    out = run_hook(monkeypatch, capsys, command, tree.as_posix())
    decision = json.loads(out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"] == reason + ASK_USER


@pytest.mark.parametrize("command", GIT_ALLOWED)
def test_git_keeping_work_is_allowed(tree, monkeypatch, capsys, command):
    assert run_hook(monkeypatch, capsys, command, tree.as_posix()) == ""


def run_tool(monkeypatch, capsys, data: dict) -> str:
    stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode("utf-8")))
    monkeypatch.setattr(hook.sys, "stdin", stdin)
    hook.main()
    return capsys.readouterr().out


def test_non_shell_tool_is_not_checked(tree, monkeypatch, capsys):
    data = {
        "tool_name": "apply_patch",
        "tool_input": {"command": "git reset --hard"},
        "cwd": tree.as_posix(),
    }
    assert run_tool(monkeypatch, capsys, data) == ""


def test_bash_tool_is_checked(tree, monkeypatch, capsys):
    data = {
        "tool_name": "Bash",
        "tool_input": {"command": "git stash clear"},
        "cwd": tree.as_posix(),
    }
    out = run_tool(monkeypatch, capsys, data)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


START = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
OLD = START.timestamp() - 1


def git(cwd: Path, *args: str) -> None:
    command = [shutil.which("git"), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*command, *args], cwd=cwd, check=True, capture_output=True)


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q")
    (path / ".gitignore").write_text("tmp/\n")
    git(path, "add", ".gitignore")
    git(path, "commit", "-q", "-m", "init")
    return path


def make_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def make_folder(path: Path) -> Path:
    (path / "sub").mkdir(parents=True)
    (path / "sub" / "a.txt").write_text("a")
    return path


def write_log(path: Path, *entries: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


class Session:
    """A linked worktree with a session's conversation logs."""

    def __init__(self, base: Path, monkeypatch, capsys) -> None:
        self.base = base
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.main = make_repo(base / "main")
        self.worktree = base / "wt"
        git(self.main, "worktree", "add", "-q", str(self.worktree))
        self.folder = make_folder(self.worktree / "tmp" / "x")
        entries = [{"type": "summary"}, {"timestamp": START.isoformat()}]
        self.claude_log = write_log(
            base / "home/.claude/projects/p/log.jsonl", *entries
        )
        self.codex_log = write_log(base / "home/.codex/sessions/log.jsonl", *entries)
        self.old: set[Path] = set()

    def run(self, *targets: object, **extra: object) -> str:
        words = [t.as_posix() if isinstance(t, Path) else str(t) for t in targets]
        data = {
            "tool_name": "Bash",
            "tool_input": {"command": "rm -rf " + " ".join(f"'{w}'" for w in words)},
            "cwd": self.worktree.as_posix(),
            "transcript_path": str(self.claude_log),
            **extra,
        }
        return run_tool(
            self.monkeypatch,
            self.capsys,
            {k: v for k, v in data.items() if v != "absent"},
        )

    def assert_denied(self, *targets: object, **extra: object) -> None:
        decision = json.loads(self.run(*targets, **extra))["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        words = [t.as_posix() if isinstance(t, Path) else str(t) for t in targets]
        reasons = [nonempty_reason(w) for w in words]
        assert decision["permissionDecisionReason"] in reasons


@pytest.fixture
def session(tmp_path: Path, monkeypatch, capsys) -> Session:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    made = Session(tmp_path, monkeypatch, capsys)
    # Linux, where CI runs, does not report when a file was created.
    def created_at(path: str) -> float:
        os.lstat(path)
        old = {os.path.join(os.path.realpath(p.parent), p.name) for p in made.old}
        return OLD if path in old else START.timestamp()

    monkeypatch.setattr(hook, "created_at", created_at)
    return made


@pytest.mark.parametrize("log", ["claude_log", "codex_log"])
def test_folder_made_in_session_is_allowed(session, log):
    assert session.run("tmp/x", transcript_path=str(getattr(session, log))) == ""
    assert session.run(session.folder / "sub") == ""


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'rm -rf tmp/x'",
        "timeout 10 rm -rf tmp/x",
        "sudo -u root rm -rf tmp/x",
        "cd tmp && rm -r x",
        "rm -r tmp/*",
        "rm -r tmp/{x,y}",
    ],
)
def test_folder_made_in_session_is_allowed_through_other_forms(session, command):
    make_folder(session.worktree / "tmp" / "y")
    assert session.run(tool_input={"command": command}) == ""


def test_folder_with_link_is_allowed_in_claude_code(session):
    make_link(session.folder / "link", session.main)
    # What the link points to is neither checked nor deleted.
    session.old.add(session.main / ".gitignore")
    assert session.run("tmp/x") == ""


def test_clone_below_tmp_is_judged_by_the_outer_worktree(session):
    clone = make_repo(session.folder / "clone")
    make_folder(clone / "tmp" / "y")
    for target in (session.folder, clone, clone / "tmp", clone / "tmp" / "y"):
        assert session.run(target) == ""


def test_tmp_outside_git_above_the_worktree_is_skipped(tmp_path, session):
    # On Linux, /tmp makes `/` a candidate; git exits with 128 there.
    worktree = tmp_path / "tmp" / "wt"
    git(session.main, "worktree", "add", "-q", "--detach", str(worktree))
    assert session.run(make_folder(worktree / "tmp" / "x")) == ""


def test_tmp_that_is_not_below_a_repository_root_is_skipped(session):
    worktree = session.main / "sub" / "tmp" / "wt"
    git(session.main, "worktree", "add", "-q", "--detach", str(worktree))
    assert session.run(make_folder(worktree / "tmp" / "x")) == ""


def test_wildcards_in_the_name_are_literal(session):
    kept = make_folder(session.worktree / "tmp" / "ab")
    git(session.worktree, "add", "-f", str(kept))
    session.assert_denied("tmp/ab")
    # Tracked but gone, so that only git could still match the names with it.
    shutil.rmtree(kept)
    for name in ["a[b]"] if os.name == "nt" else ["a[b]", "a*"]:
        assert session.run(make_folder(session.worktree / "tmp" / name)) == ""


def test_tracked_name_in_another_case_is_denied(session):
    git(session.worktree, "add", "-f", "tmp/x/sub/a.txt")
    session.folder.rename(session.folder.with_name("moved"))
    session.folder.with_name("moved").rename(session.folder.with_name("X"))
    session.assert_denied("tmp/X")


def test_folder_in_submodule_is_denied(session):
    clone = make_repo(session.worktree / "tmp" / "clone")
    git(session.worktree, "add", "-f", "tmp/clone")
    session.assert_denied(make_folder(clone / "y"))


def test_git_in_the_current_directory_is_not_run(session):
    for name in ("git", "git.bat", "git.exe"):
        (session.worktree / name).write_text("")
        (session.worktree / name).chmod(0o755)
    session.monkeypatch.chdir(session.worktree)
    session.monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    here = str(session.worktree)
    entries = [".", "", here, os.path.splitdrive(here)[1], os.environ["PATH"]]
    path = os.pathsep.join(entries)
    session.monkeypatch.setenv("PATH", path)
    found = hook.find_git()
    assert os.path.isabs(found)
    assert Path(found).parent != session.worktree
    assert session.run("tmp/x") == ""


def test_git_environment_variables_are_ignored(session):
    session.monkeypatch.setenv("GIT_DIR", str(session.main / ".git"))
    assert session.run("tmp/x") == ""


def test_tmp_itself_is_denied(session):
    session.assert_denied("tmp")


def test_folder_outside_tmp_is_denied(session):
    (session.worktree / ".gitignore").write_text("tmp/\nbuild/\n")
    make_folder(session.worktree / "build")
    session.assert_denied("build")


def test_path_through_link_out_of_tmp_is_denied(session):
    make_folder(session.base / "outside" / "y")
    make_link(session.worktree / "tmp" / "link", session.base / "outside")
    session.assert_denied("tmp/link/y")


def test_main_checkout_is_denied(session):
    session.assert_denied(make_folder(session.main / "tmp" / "x"))


def test_linked_worktree_below_tmp_of_main_checkout_is_denied(session):
    worktree = session.main / "tmp" / "wt"
    git(session.main, "worktree", "add", "-q", "--detach", str(worktree))
    session.assert_denied(make_folder(worktree / "tmp" / "x"))


def test_outer_repository_git_cannot_read_is_denied(session):
    # git also exits with 128 here, but this is not a folder outside git.
    outer = session.base / "outer"
    worktree = outer / "tmp" / "wt"
    git(session.main, "worktree", "add", "-q", "--detach", str(worktree))
    folder = make_folder(worktree / "tmp" / "x")
    assert session.run(folder) == ""
    (outer / ".git").write_text("gitdir: missing\n")
    session.assert_denied(folder)


def test_folder_not_ignored_is_denied(session):
    (session.worktree / ".gitignore").write_text("")
    session.assert_denied("tmp/x")


def test_folder_with_tracked_file_is_denied(session):
    git(session.worktree, "add", "-f", "tmp/x/sub/a.txt")
    session.assert_denied("tmp/x")


@pytest.mark.parametrize("old", ["tmp/x", "tmp/x/sub", "tmp/x/sub/a.txt", "tmp/x/link"])
def test_anything_created_before_the_session_is_denied(session, old):
    make_link(session.folder / "link", session.main)
    session.old.add(session.worktree / old)
    session.assert_denied("tmp/x")


def test_folder_with_link_is_denied_outside_claude_code(session):
    make_link(session.folder / "sub" / "link", session.main)
    session.assert_denied("tmp/x", transcript_path=str(session.codex_log))


def test_every_target_must_meet_the_conditions(session):
    old = make_folder(session.worktree / "tmp" / "old")
    session.old.add(old)
    session.assert_denied("tmp/x", "tmp/old")
    session.assert_denied("tmp/old", "tmp/x")


def test_find_delete_is_still_denied(session):
    out = session.run(tool_input={"command": "find tmp/x -delete"})
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("value", ["absent", None, 5, "", "missing.jsonl", "."])
def test_unreadable_transcript_is_denied(session, value):
    session.assert_denied("tmp/x", transcript_path=value)


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [{"type": "summary"}, ["timestamp"], {"timestamp": 5}],
        [{"message": {"timestamp": START.isoformat()}}],
        [{"timestamp": "2027-01-01T12:00:00"}],
        [{"timestamp": "yesterday"}],
        [{"timestamp": "2027-01-01T12:00:00"}, {"timestamp": START.isoformat()}],
        [{}] * 100 + [{"timestamp": START.isoformat()}],
    ],
)
def test_undecided_start_time_is_denied(session, entries):
    write_log(session.claude_log, *entries)
    session.assert_denied("tmp/x")


@pytest.mark.parametrize("stamp", ["2027-01-01T12:00:00.000Z", "2027-01-01T21:00:00+09:00"])
def test_start_time_formats(tmp_path, stamp):
    log = write_log(tmp_path / "log", *[{}] * 99, {"timestamp": stamp}, {"timestamp": "x"})
    assert hook.session_start(str(log)) == START.timestamp()


def test_line_that_is_not_json_is_skipped(session):
    log = session.claude_log
    log.write_text("{broken\n\n" + log.read_text(encoding="utf-8"), encoding="utf-8")
    assert session.run("tmp/x") == ""


def test_unknown_creation_time_is_denied(session):
    def created_at(path: str) -> float:
        raise AttributeError("st_birthtime")

    session.monkeypatch.setattr(hook, "created_at", created_at)
    session.assert_denied("tmp/x")


def test_missing_git_is_denied(session):
    session.monkeypatch.setattr(hook.shutil, "which", lambda name: None)
    session.assert_denied("tmp/x")


@pytest.mark.parametrize("failing", ["rev-parse", "check-ignore", "ls-files"])
def test_unexpected_git_exit_code_is_denied(session, failing):
    real = hook.SessionFolders._git

    def run(self, root: Path, *args: str) -> tuple[int, str]:
        return (3, "") if failing in args else real(self, root, *args)

    session.monkeypatch.setattr(hook.SessionFolders, "_git", run)
    session.assert_denied("tmp/x")


def test_error_while_walking_is_denied(session):
    real = hook.os.scandir

    def scandir(path: str):
        if os.path.basename(path) == "sub":
            raise PermissionError(path)
        return real(path)

    session.monkeypatch.setattr(hook.os, "scandir", scandir)
    session.assert_denied("tmp/x")


@pytest.mark.parametrize(
    ("seconds", "allowed", "denied"),
    [
        (hook.EXCEPTION_TIMEOUT - 1, ["tmp/x"], ["tmp/x", "tmp/y"]),
        (hook.EXCEPTION_TIMEOUT, [], ["tmp/x"]),
    ],
)
def test_time_limit_covers_one_run(session, seconds, allowed, denied):
    make_folder(session.worktree / "tmp" / "y")
    assert session.run("tmp/x", "tmp/y") == ""
    now = [0.0]
    real = hook.SessionFolders._check

    def check(self, path: str, links: bool) -> bool:
        allowed = real(self, path, links)
        now[0] += seconds
        return allowed

    session.monkeypatch.setattr(hook.time, "monotonic", lambda: now[0])
    session.monkeypatch.setattr(hook.SessionFolders, "_check", check)
    assert session.run(*allowed) == ""
    session.assert_denied(*denied)


def test_git_that_hangs_is_denied(session, tmp_path):
    session.monkeypatch.setattr(hook, "EXCEPTION_TIMEOUT", 0.5)
    killed = []

    class Hanging:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def communicate(self, timeout: float) -> tuple[bytes, None]:
            assert 0 < timeout <= 0.5
            raise subprocess.TimeoutExpired("git", timeout)

        def kill(self) -> None:
            killed.append(True)

    session.monkeypatch.setattr(hook.subprocess, "Popen", Hanging)
    session.assert_denied("tmp/x")
    assert killed


@pytest.mark.skipif(os.name != "nt", reason="Linux does not report creation times")
@pytest.mark.parametrize("log", ["claude_log", "codex_log"])
def test_real_creation_times(tmp_path, monkeypatch, capsys, log):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    session = Session(tmp_path, monkeypatch, capsys)
    if log == "claude_log":
        make_link(session.folder / "junction", session.main)
    # An update time before the session, as files taken out of git or an archive have.
    os.utime(session.folder / "sub" / "a.txt", (0, 0))
    path = getattr(session, log)
    now = datetime.now(timezone.utc)
    write_log(path, {"timestamp": (now - timedelta(hours=1)).isoformat()})
    assert session.run("tmp/x", transcript_path=str(path)) == ""
    write_log(path, {"timestamp": (now + timedelta(hours=1)).isoformat()})
    session.assert_denied("tmp/x", transcript_path=str(path))


UNCHECKED = "Cannot check the targets of Remove-Item -Recurse."
UNPARSED = (
    "Stopped because the command could not be parsed"
    " and it contains a recursive Remove-Item."
)


def variable(target: str) -> str:
    return f"Cannot check the delete target ({target}). Write the target literally."


def unknown_cwd(target: str) -> str:
    return f"The working directory is unknown ({target}). Use an absolute path."


def full(word: str) -> str:
    return nonempty_reason(word).removesuffix(f" {hook.HOW_TO}")


# The reason comes before the guidance for PowerShell.
REMOVE_ITEM_DENIED = [
    ("Remove-Item -Recurse -Force full", full("full")),
    ("Remove-Item -LiteralPath $x -Recurse -Force", variable("$x")),
    ("ri -r full", full("full")),
    ("rmdir -Recurse full", full("full")),
    ("rd full -Recurse", full("full")),
    ("del -Recurse full", full("full")),
    ("erase -Recurse full", full("full")),
    (
        "if (Test-Path full) { Remove-Item -LiteralPath full -Recurse }",
        full("full"),
    ),
    ("Get-ChildItem full | Remove-Item -Recurse", UNCHECKED),
    ("Remove-Item -LiteralPath full -Recurse", full("full")),
    ("Remove-Item -literalpath:full -Recurse", full("full")),
    ("Remove-Item -PSPath full -Recurse", full("full")),
    ("Remove-Item -lp full -Recurse", full("full")),
    ("Remove-Item -Lit full -Recurse", full("full")),
    ("Remove-Item -Path full -Recurse", full("full")),
    ("Remove-Item –Recurse full", full("full")),
    ("Remove-Item -rec full", full("full")),
    ("Remove-Item -Recurse:$true full", full("full")),
    ("Remove-Item -Recurse:$false full", full("full")),
    ("REMOVE-ITEM -RECURSE full", full("full")),
    ("Remove-Item -Recurse empty, full", full("full")),
    ("Remove-Item -Recurse empty,full", full("full")),
    ("Remove-Item -Recurse 'empty','full'", full("full")),
    ("Remove-Item -Recurse empty,\n  full", full("full")),
    ("Remove-Item -LiteralPath empty , full -Recurse", full("full")),
    ("Remove-Item @('empty', 'full') -Recurse", UNCHECKED),
    ("Remove-Item -Recurse @('empty', 'full')", UNCHECKED),
    ("Remove-Item (Join-Path full sub) -Recurse", UNCHECKED),
    ("Remove-Item -Path (Join-Path full sub) -Recurse", UNCHECKED),
    ("Remove-Item empty, (Join-Path full sub) -Recurse", UNCHECKED),
    ("Remove-Item \"$(Join-Path full sub)\" -Recurse", UNCHECKED),
    ("Remove-Item @arguments -Recurse", UNCHECKED),
    ("Remove-Item -Recurse", UNCHECKED),
    ("Remove-Item $env:TEMP\\x -Recurse", variable("$env:TEMP/x")),
    ("Remove-Item \"$HOME/x\" -Recurse", variable("$HOME/x")),
    ("Get-ChildItem | ForEach-Object { Remove-Item $_ -Recurse }", variable("$_")),
    ("foreach ($d in 'a') { Remove-Item full -Recurse }", full("full")),
    ("try { Get-Item x } finally { Remove-Item full -Recurse }", full("full")),
    ("try { Remove-Item full -Recurse } catch { }", full("full")),
    ("gci | % {Remove-Item full -Recurse}", full("full")),
    ("if ($x) {Remove-Item -Recurse full}", full("full")),
    ("if ($x)\n{\n  Remove-Item -Recurse full\n}", full("full")),
    ("& { Remove-Item -Recurse full }", full("full")),
    ("$out = Remove-Item -Recurse full", full("full")),
    ("[void](Remove-Item -Recurse full)", full("full")),
    ("Remove-Item -Recurse full\\sub", full("full/sub")),
    ("Remove-Item -Recurse 'full\\sub'", full("full/sub")),
    ("Remove-Item -Recurse \"full\\sub\"", full("full/sub")),
    ("Remove-Item -Recurse .\\full\\", full("./full/")),
    ("Remove-Item -Recurse full\\*", full("full/*")),
    ("Remove-Item -Recurse 'full[1]'", full("full[1]")),
    ("Set-Location full; Remove-Item -Recurse sub", full("sub")),
    ("sl full; Remove-Item -Recurse sub", full("sub")),
    ("chdir full; Remove-Item -Recurse sub", full("sub")),
    ("Push-Location full; Remove-Item -Recurse sub", full("sub")),
    ("Set-Location -Path full; Remove-Item -Recurse sub", full("sub")),
    ("Push-Location -LiteralPath full; Remove-Item -Recurse sub", full("sub")),
    ("cd -LiteralPath full; Remove-Item -Recurse sub", full("sub")),
    ("Set-Location full\\sub; Remove-Item -Recurse ..\\sub", full("../sub")),
    ("Set-Location full | Out-Null; Remove-Item -Recurse sub", full("sub")),
    ("Remove-Item <# don't #> full -Recurse", full("full")),
    ("Remove-Item -Recurse a` b", full("a b")),
    ("Remove-Item -Recurse 'it''s'", full("it's")),
    ("Remove-Item -Recurse C#app", full("C#app")),
    ("Remove-Item -Recurse dot\\*", full("dot/*")),
    ("pwsh -c {ri -r full}", full("full")),
    ("Get-ChildItem \\\nRemove-Item -Recurse full", full("full")),
    ("Get-ChildItem \\\r\nRemove-Item -Recurse full", full("full")),
    ("Remove-Item -Recurse \\\nGet-Location", full("/")),
    ("(Set-Location full); Remove-Item -Recurse sub", full("sub")),
    ("(cd full); Remove-Item -Recurse sub", full("sub")),
    ("(cd full); Remove-Item `\n -Recurse sub", full("sub")),
    ("(Set-Location full); Remove-Item -Recurse empty, full", full("full")),
    ("Remove-Item -LiteralPath 'FileSystem::<tree>/full' -Recurse", full("<tree>/full")),
    ("Remove-Item filesystem::full\\sub -Recurse", full("full/sub")),
    (
        "Remove-Item Microsoft.PowerShell.Core\\FileSystem::full -Recurse",
        full("full"),
    ),
    ("Set-Location FileSystem::full; Remove-Item -Recurse sub", full("sub")),
    ("Remove-Item -Recurse Registry::HKCU\\x", UNCHECKED),
    ("Remove-Item -Recurse Temp:\\x", UNCHECKED),
    ('Remove-Item -Recurse "full\\"', full("full/")),
    ('Remove-Item "full\\" -Recurse; Write-Host "a\\"', full("full/")),
    ('Remove-Item "empty\\","full\\" -Recurse', full("full/")),
    ("Remove-Item -Path 'ful[l]' -Recurse", full("ful[l]")),
    ("Pop-Location; Remove-Item -Recurse nonexistent", unknown_cwd("nonexistent")),
    ("Set-Location $x; Remove-Item -Recurse nonexistent", unknown_cwd("nonexistent")),
    ("try { Set-Location empty } catch { }; Remove-Item -Recurse full", full("full")),
    ("Remove-Item -Recurse 'full", UNPARSED),
    ("Remove-Item -Recurse \"full", UNPARSED),
    ("Remove-Item `\n  -Recurse `\n  full", full("full")),
    ("Remove-Item full `\r\n  -Recurse", full("full")),
    ("Remove-Item 'full `\n  -Recurse", UNPARSED),
    ("Write-Host \"a`n\"; Remove-Item -Recurse full; Write-Host \"`n\"", full("full")),
    ("Remove-Item full -Recurse -WhatIf", full("full")),
    ("Remove-Item full -Recurse -Include *.txt -Exclude a, b", full("full")),
    ("Remove-Item -Force:$true -ErrorAction Stop full -Recurse", full("full")),
    ("Remove-Item -Recurse full *> $null", full("full")),
    ("# don't\nRemove-Item -Recurse full", full("full")),
]


def run_as(monkeypatch, capsys, tree: Path, tool: str, command: str) -> str:
    data = {
        "tool_name": tool,
        "tool_input": {"command": command.replace("<tree>", tree.as_posix())},
        "cwd": tree.as_posix(),
    }
    return run_tool(monkeypatch, capsys, data)


def denial(out: str) -> str:
    decision = json.loads(out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    return decision["permissionDecisionReason"]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(("command", "reason"), REMOVE_ITEM_DENIED)
def test_remove_item_is_denied(tree, monkeypatch, capsys, tool, command, reason):
    for name in ("a b/x", "it's/x", "C#app/x", "dot/.git/x"):
        (tree / name).mkdir(parents=True)
    out = run_as(monkeypatch, capsys, tree, tool, command)
    reason = reason.replace("<tree>", tree.as_posix())
    assert denial(out) == f"{reason} {hook.POWERSHELL_HOW_TO}"


# Commands that PowerShell runs without deleting a non-empty directory.
POWERSHELL_ALLOWED = [
    "Remove-Item file.txt",
    "Remove-Item -LiteralPath full\\a.txt -Force",
    "Remove-Item -Recurse file.txt",
    "Remove-Item -Recurse empty",
    "Remove-Item -Recurse .\\empty\\",
    "Remove-Item -LiteralPath '<tree>/empty' -Recurse -Force",
    "Remove-Item -Recurse nonexistent, empty",
    "Remove-Item -Recurse empty *> $null",
    "Remove-Item -Recurse empty 2>$null | Out-Null",
    "Remove-Item full",
    "Remove-Item $x",
    "rmdir empty",
    "Get-ChildItem full -Recurse -File | Remove-Item",
    "Remove-Item empty -Recurse -ErrorAction full",
    "Remove-Item empty -Recurse -ea full",
    "Remove-Item empty -Recurse -Exclude empty, full -Filter full",
    "Get-ChildItem -Recurse full",
    "(Get-ChildItem -LiteralPath full -Recurse -Force).FullName",
    "Get-ChildItem full -Recurse | Where-Object { $_.Name -eq 'ri' }",
    "Write-Output 'Remove-Item -Recurse full'",
    'Write-Output "Remove-Item -Recurse full"',
    "git commit -m 'feat: Remove-Item -Recurse full'",
    "if (Test-Path empty) { Remove-Item -LiteralPath empty -Recurse }",
    "try { Remove-Item empty -Recurse } finally { Get-Location }",
    "gci | % {Remove-Item -Recurse empty}",
    "$old = Get-Location; Remove-Item -Recurse empty",
    "Set-Location full; Remove-Item -Recurse empty",
    "Push-Location full -StackName s; Remove-Item -Recurse nonexistent",
    "Remove-Item `\n  -Recurse `\n  empty",
    "# Remove-Item -Recurse full",
    "Set-Location full\\sub; rm -r nonexistent",
    'Remove-Item -LiteralPath "nonexistent\\" -Recurse',
    'Remove-Item "empty\\" -Recurse; Write-Host "a\\"',
    "Remove-Item -LiteralPath 'ful[l]' -Recurse",
    "Remove-Item -lp 'fu*' -Recurse",
    "Remove-Item -Recurse FileSystem::empty",
]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", POWERSHELL_ALLOWED)
def test_harmless_powershell_is_allowed(tree, monkeypatch, capsys, tool, command):
    (tree / "SilentlyContinue").mkdir()
    (tree / "SilentlyContinue" / "a.txt").write_text("a")
    assert run_as(monkeypatch, capsys, tree, tool, command) == ""
    command = "Remove-Item empty -Recurse -ErrorAction SilentlyContinue"
    assert run_as(monkeypatch, capsys, tree, tool, command) == ""


def test_commit_message_with_remove_item_is_allowed(tree, monkeypatch, capsys):
    message = "fix: don't allow\nRemove-Item -Recurse full\n{ rm -r full }"
    heredoc = f"git commit -F - <<'EOF'\n{message}\nEOF"
    assert run_as(monkeypatch, capsys, tree, "Bash", heredoc) == ""
    for quote in "'\"":
        here_string = f"git commit -m @{quote}\n{message}\n{quote}@"
        assert run_as(monkeypatch, capsys, tree, "PowerShell", here_string) == ""


@pytest.mark.parametrize("command", [c for c in ALLOWED if "<<" not in c])
def test_allowed_with_line_continuations(
    tree, monkeypatch, capsys, command
):
    command = command.replace(" && ", " \\\n && ")
    assert run_as(monkeypatch, capsys, tree, "Bash", command) == ""


# The same as Bash's rm, whichever shell runs it.
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    ("command", "word"),
    [
        ("rm -r full", "full"),
        ("rm -r full\\sub", "full/sub"),
        ("rm -r empty, full", "full"),
        ("rm -Recurse -Force full", "full"),
        ("if ($x) {rm -r full}", "full"),
        ("Set-Location full; rm -r sub", "sub"),
        ("cd full | Out-Null; rm -r sub", "sub"),
        ("(cd full); rm -r sub", "sub"),
        ("Get-ChildItem \\\nrm -r full", "full"),
        ("rm -r \\\nGet-Location", "/"),
        ("cd full | cat; rm -r sub", "sub"),
        ('rm -r "full\\sub\\"; echo "deleted full\\sub\\"', "full/sub/"),
        ('rm -r "full\\"', "full/"),
        ("(cd $x); rm -r <tree>/full", "<tree>/full"),
        ("Set-Location full\\sub; rm -r ..\\sub", "../sub"),
    ],
)
def test_rm_in_powershell_is_denied(tree, monkeypatch, capsys, tool, command, word):
    reason = denial(run_as(monkeypatch, capsys, tree, tool, command))
    how_to = hook.HOW_TO if tool == "Bash" else hook.POWERSHELL_HOW_TO
    word = word.replace("<tree>", tree.as_posix())
    assert reason == f"{full(word)} {how_to}"


@pytest.mark.parametrize("move", ["Set-Location $x", "Pop-Location", "cd $x"])
def test_rm_after_unknown_move_is_denied(tree, monkeypatch, capsys, move):
    for tool in ("Bash", "PowerShell"):
        command = f"{move}; rm -r nonexistent"
        reason = denial(run_as(monkeypatch, capsys, tree, tool, command))
        assert reason.startswith(unknown_cwd("nonexistent"))


@pytest.mark.parametrize(
    "command",
    [
        "(cd full && ls); rm -rf nonexistent",
        "(cd $unset_folder && ls); rm -rf nonexistent",
        "cd $unset_folder | cat; rm -rf <tree>/empty nonexistent",
        "(cd empty && ls); rm -rf sub; printf '%s' '|' 'Out-Null'",
        'echo "say \\" Remove-Item -Recurse full"',
        'echo "say \\" rm -r full"',
        'powershell -Command "\\$x=1; \\"a \\$(\\$x.Id)\\""; echo git rm',
        'echo "say \\"Remove-Item -Recurse full\\" now; or \\"rm -r full\\""',
    ],
)
def test_bash_keeps_its_own_rules(tree, monkeypatch, capsys, command):
    assert run_as(monkeypatch, capsys, tree, "Bash", command) == ""


@pytest.mark.parametrize(
    "command",
    [
        "rm \\\n -rf nonexistent",
        "rm -rf \\\n empty",
        "rm -r -i \\\n  ./empty",
        "rm -rf empty \\\n  nonexistent \\\n  file.txt",
        "timeout 10 \\\n  rm -rf empty",
    ],
)
def test_bash_line_continuation_is_not_a_folder(tree, monkeypatch, capsys, command):
    assert run_as(monkeypatch, capsys, tree, "Bash", command) == ""


def test_rm_after_set_location_to_empty_folder_is_allowed(tree, monkeypatch, capsys):
    command = "Set-Location empty; rm -r full"
    assert run_as(monkeypatch, capsys, tree, "Bash", command) == ""


def test_powershell_guidance_tells_absolute_paths():
    assert hook.POWERSHELL_HOW_TO == (
        "List its contents with"
        " `(Get-ChildItem -LiteralPath <directory> -Recurse -Force).FullName`,"
        " pass the listed file paths literally to `Remove-Item -LiteralPath` without"
        " -Recurse, then remove the emptied directories deepest first the same way."
        " Do not use variables, wildcards, expressions, or pipes for the targets,"
        " and do not change the directory in the same command."
    )


def test_rm_from_pipe_is_denied_in_powershell_tool(tree, monkeypatch, capsys):
    command = "Get-ChildItem full | rm -Recurse"
    reason = denial(run_as(monkeypatch, capsys, tree, "PowerShell", command))
    assert reason == f"{UNCHECKED} {hook.POWERSHELL_HOW_TO}"


@pytest.mark.parametrize(("command", "reason"), GIT_DENIED)
def test_git_is_checked_in_powershell_tool(
    tree, monkeypatch, capsys, command, reason
):
    out = run_as(monkeypatch, capsys, tree, "PowerShell", command)
    assert denial(out) == reason + ASK_USER


@pytest.mark.parametrize(
    "command", ["if ($x) {git reset --hard}", "try { git reset --hard } catch { }"]
)
def test_git_in_script_block_is_denied(tree, monkeypatch, capsys, command):
    out = run_as(monkeypatch, capsys, tree, "PowerShell", command)
    assert denial(out) == RESET_REASON + ASK_USER


@pytest.mark.parametrize(
    "name", ["remove-item", "ri", "rd", "rmdir", "del", "erase", "rm"]
)
def test_crash_on_a_delete_command_is_denied(tree, monkeypatch, capsys, name):
    def crash(*args):
        raise IndexError("crash")

    monkeypatch.setattr(hook, "check_shell", crash)
    out = run_as(monkeypatch, capsys, tree, "Bash", f"{name} -Recurse full")
    assert "could not parse the command" in denial(out)
    assert run_as(monkeypatch, capsys, tree, "Bash", "ls full") == ""


def test_remove_item_of_folder_made_in_session_is_allowed(session):
    for command in ("Remove-Item -Recurse tmp\\x", "rm -r tmp/x"):
        for tool in ("Bash", "PowerShell"):
            data = {"tool_input": {"command": command}, "tool_name": tool}
            assert session.run(**data) == ""


def test_folder_with_link_is_denied_in_powershell(session):
    make_link(session.folder / "link", session.main)
    for tool, command in [
        ("Bash", "Remove-Item -Recurse tmp/x"),
        ("PowerShell", "Remove-Item -Recurse tmp/x"),
        ("PowerShell", "rm -r tmp/x"),
    ]:
        out = session.run(tool_name=tool, tool_input={"command": command})
        assert denial(out) == f"{full('tmp/x')} {hook.POWERSHELL_HOW_TO}"
