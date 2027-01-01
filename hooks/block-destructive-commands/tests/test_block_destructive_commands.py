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

    def check(self, folder: Path, links: bool) -> bool:
        allowed = real(self, folder, links)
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


TOOLS = ["Bash", "PowerShell"]
POWERSHELL_HOW_TO = (
    "List its contents with `(Get-ChildItem -LiteralPath <directory> -Recurse"
    " -Force).FullName`, pass the listed file paths literally to `Remove-Item"
    " -LiteralPath` without -Recurse, then remove the emptied directories deepest first"
    " the same way. Do not use variables, wildcards, expressions, or pipes for the"
    " targets, and do not change the directory in the same command."
)
UNCHECKED = f"Cannot check the targets of Remove-Item -Recurse. {POWERSHELL_HOW_TO}"
UNPARSED = (
    "Stopped because the command could not be parsed"
    f" and it contains a recursive Remove-Item. {POWERSHELL_HOW_TO}"
)


def tool_reason(tree, monkeypatch, capsys, tool: str, command: str) -> str:
    """Run the hook as a tool and return the reason, or "" when it is allowed."""
    data = {
        "tool_name": tool,
        "tool_input": {"command": command.replace("<tree>", tree.as_posix())},
        "cwd": tree.as_posix(),
    }
    out = run_tool(monkeypatch, capsys, data)
    if not out:
        return ""
    decision = json.loads(out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"].isascii()
    return decision["permissionDecisionReason"]


# Denied for both tools, with the guidance for PowerShell.
REMOVE_ITEM_DENIED = [
    "Remove-Item -Recurse -Force full",
    "Remove-Item -LiteralPath full -Recurse -Force",
    "Remove-Item -LiteralPath:full -Recurse",
    "Remove-Item -Path: full -Recurse",
    "Remove-Item full -rec",
    "Remove-Item full -Recurse:$true",
    "Remove-Item full \u2013Recurse",
    "REMOVE-ITEM full -RECURSE",
    "ri -r full",
    "rd -r full",
    "rmdir -Recurse full",
    "del -Recurse full",
    "erase -Recurse full",
    "Remove-Item -Recurse -- full",
    "Remove-Item -Recurse empty, full",
    "Remove-Item -Recurse 'empty','full'",
    "Remove-Item -Recurse empty,\n  full",
    "Remove-Item -Recurse full\\sub",
    "Remove-Item -Recurse <tree>\\full",
    "Remove-Item -Recurse -ErrorAction SilentlyContinue full",
    "Remove-Item -Recurse -Filter x full",
    "Remove-Item -Recurse -p full",
    "Remove-Item -Recurse -Include *.txt -Path full",
    "Remove-Item -Recurse full -WhatIf",
    "Remove-Item -Recurse fu*",
    "Remove-Item -Recurse 'full`[1`]'",
    "Remove-Item -Recurse 'full``[1``]'",
    "Remove-Item -Recurse '[!-z]ull'",
    "Remove-Item -Recurse 'f*``[1``]'",
    "Remove-Item -Recurse [!f]ull",
    "Set-Location [!f]ull; Remove-Item -Recurse sub",
    "Set-Location [!-z]ull; Remove-Item -Recurse sub",
    "Set-Location 'full``[1``]'; Remove-Item -Recurse ../full",
    # PowerShell finds no folder for these, so it stays where it is.
    "Set-Location 'empt`y'; Remove-Item -Recurse full",
    "Set-Location 'e*`[1`]'; Remove-Item -Recurse full",
    "Remove-Item -Recurse full 2>$null",
    "Remove-Item -Recurse full *> $null",
    'Remove-Item -Recurse "full"-Force',
    "if (Test-Path full) { Remove-Item -LiteralPath full -Recurse }",
    "if (Test-Path full) {Remove-Item -LiteralPath full -Recurse}",
    "if ($x) { ls } Remove-Item -Recurse full",
    "foreach ($i in 1, 2) { Remove-Item -Recurse full }",
    "foreach ($i in Remove-Item -Recurse full) { $i }",
    "try { ls } finally { Remove-Item -Recurse full }",
    "try{ls}finally{Remove-Item -Recurse full}",
    "& { param($p) Remove-Item $p -Recurse } full",
    "& Remove-Item -Recurse full",
    "$x = Remove-Item -Recurse full",
    "$x=Remove-Item -Recurse full",
    "return Remove-Item -Recurse full",
    'echo "$(Remove-Item -Recurse full)"',
    "@{ a = Remove-Item -Recurse full }",
    "Remove-Item full `\n  -Recurse",
    "Remove-Item full `\r\n  -Recurse",
    "ls\r\nRemove-Item -Recurse full\r\nls",
    "ls # it's\nRemove-Item -Recurse full",
    "ls <# ' #>; Remove-Item -Recurse full",
    "Set-Location full; Remove-Item -Recurse sub",
    "Push-Location -LiteralPath full; Remove-Item -Recurse sub",
    "cd empty || Remove-Item -Recurse full",
    "Set-Location *ull; Remove-Item -Recurse sub",
    # It matches several folders, so PowerShell stays where it is.
    "Set-Location f*l*; Remove-Item -Recurse full",
    "Set-Location -LiteralPath ful*; Remove-Item -Recurse nonexistent",
]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("command", REMOVE_ITEM_DENIED)
def test_recursive_remove_item_is_denied(tree, monkeypatch, capsys, tool, command):
    reason = tool_reason(tree, monkeypatch, capsys, tool, command)
    assert reason.endswith(POWERSHELL_HOW_TO)
    assert "`find <directory>`" not in reason


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "target",
    [
        "(Join-Path a b)",
        "-LiteralPath:(Join-Path a b)",
        "@('a', 'b')",
        "@targets",
        "'a'.Trim()",
        '"a$(ls)"',
        "{full}",
        "Registry::x",
        "Temp:\\x",
        "HKCU:\\x",
    ],
)
def test_target_that_cannot_be_checked_is_denied(
    tree, monkeypatch, capsys, tool, target
):
    command = f"Remove-Item -Recurse {target}"
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == UNCHECKED


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("target", ["$x", "$env:TEMP\\x", '"$x\\y"', "$_", "${x}"])
def test_variable_target_is_denied(tree, monkeypatch, capsys, tool, target):
    command = f"Remove-Item -LiteralPath {target} -Recurse -Force"
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == (
        f"Cannot check the delete target ({target.strip(chr(34))})."
        f" Write the target literally. {POWERSHELL_HOW_TO}"
    )


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "move", ["Pop-Location", "popd", "cd missing", "cd $x", "cd (ls)", "'full' | cd"]
)
def test_relative_target_in_unknown_directory_is_denied(
    tree, monkeypatch, capsys, tool, move
):
    command = f"{move}; Remove-Item -Recurse nonexistent"
    assert tool_reason(tree, monkeypatch, capsys, tool, command).endswith(
        "The working directory is unknown (nonexistent). Use an absolute path."
        f" {POWERSHELL_HOW_TO}"
    )
    command = f"{move}; Remove-Item -Recurse <tree>/empty"
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == ""


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "Get-ChildItem full | Remove-Item -Recurse",
        "Get-ChildItem full |\n  Remove-Item -Recurse",
        "Get-ChildItem full\n| Remove-Item -Recurse",
        "Get-ChildItem full | rm -Recurse",
    ],
)
def test_targets_from_a_pipe_are_denied(tree, monkeypatch, capsys, tool, command):
    reason = tool_reason(tree, monkeypatch, capsys, tool, command)
    is_bash_rm = tool == "Bash" and "rm " in command
    how_to = hook.HOW_TO if is_bash_rm else POWERSHELL_HOW_TO
    assert reason == UNCHECKED.replace(POWERSHELL_HOW_TO, how_to)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("name", hook.DELETE_NAMES)
@pytest.mark.parametrize("end", ["-Recurse 'full", "`\n -Recurse `\n 'full"])
def test_unclosed_quote_is_denied(tree, monkeypatch, capsys, tool, name, end):
    reason = tool_reason(tree, monkeypatch, capsys, tool, f"{name} {end}")
    if tool == "Bash" and name == "rm":
        assert reason.startswith("Stopped because the command could not be parsed")
        assert reason.endswith(hook.HOW_TO)
    else:
        assert reason == UNPARSED


# `rm` is an alias in PowerShell and a program in Bash.
RM_DENIED = [
    "rm -r full",
    "rm full -r",
    "rm -r full\\sub",
    'rm -r "full\\sub\\"; echo "deleted full\\sub\\"',
    "Set-Location full; rm -r sub",
    "Set-Location -Path '*ull'; rm -Recurse sub",
    "(Set-Location full); rm -r sub",
    "cd full | Out-Null; rm -r sub",
    "if ($x) { cd full }; rm -r sub",
    '"$(cd full)"; rm -r sub',
    "{rm -r full}",
    "rm -r \\",
    "rm -r -LiteralPath \\",
    "rm -r -Force -LiteralPath \\",
    'rm -r -LiteralPath "\\"',
]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("command", RM_DENIED)
def test_recursive_rm_is_denied(tree, monkeypatch, capsys, tool, command):
    reason = tool_reason(tree, monkeypatch, capsys, tool, command)
    assert reason.endswith(hook.HOW_TO if tool == "Bash" else POWERSHELL_HOW_TO)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "Remove-Item -Recurse \\",
        "Get-ChildItem \\\nRemove-Item -Recurse full",
        "(Set-Location full); Remove-Item -LiteralPath sub -Recurse",
        "& { Set-Location full }; Remove-Item -LiteralPath sub -Recurse",
        "Remove-Item -Recurse FileSystem::<tree>/full",
        "Remove-Item -Recurse Microsoft.PowerShell.Core\\FileSystem::<tree>/full",
        "Set-Location FileSystem::<tree>/full; Remove-Item -Recurse sub",
        "Remove-Item -Recurse -Path 'ful[l]'",
    ],
)
def test_paths_are_read_as_powershell_does(tree, monkeypatch, capsys, tool, command):
    reason = tool_reason(tree, monkeypatch, capsys, tool, command)
    assert reason.startswith("Cannot delete a non-empty directory")
    assert reason.endswith(POWERSHELL_HOW_TO)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("name", ["rm", "Remove-Item"])
def test_root_is_denied_in_an_unknown_directory(
    tree, monkeypatch, capsys, tool, name
):
    command = f"Set-Location $other; {name} -Recurse \\\nls"
    assert tool_reason(tree, monkeypatch, capsys, tool, command)


@pytest.mark.parametrize("move", ["Set-Location $x", "cd $x"])
@pytest.mark.parametrize("target", ["full\\sub", "FileSystem::full", "foo\\ bar"])
def test_rm_that_bash_reads_as_another_path_is_denied(
    tree, monkeypatch, capsys, move, target
):
    command = f"{move}; rm -r {target}"
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command)


@pytest.mark.parametrize("target", ["nonexistent", "empty", "./empty"])
def test_rm_that_bash_reads_as_the_same_path_is_left_to_bash(
    tree, monkeypatch, capsys, target
):
    command = f"Set-Location $x; rm -r {target}"
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command) == ""


@pytest.mark.skipif(os.name != "nt", reason="Linux has no hidden attribute")
@pytest.mark.parametrize("tool", TOOLS)
def test_wildcard_move_does_not_find_hidden_folders(tree, monkeypatch, capsys, tool):
    for name in ("build-a", "build-b"):
        make_folder(tree / name / "data")
    subprocess.run(
        [shutil.which("attrib"), "+h", str(tree / "build-b")], check=True
    )
    for command in (
        # Only `build-a` counts, so it moves there.
        "Set-Location build-*; Remove-Item -Recurse data",
        # Nothing counts, so the move fails.
        "Set-Location *-b; Remove-Item -Recurse nonexistent",
        # A hidden folder that is named is found.
        "Set-Location build-b\\dat*; Remove-Item -Recurse sub",
    ):
        assert tool_reason(tree, monkeypatch, capsys, tool, command)
    command = "Set-Location build-*; Remove-Item -Recurse full"
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == ""


@pytest.mark.skipif(os.name != "nt", reason="Linux does not tell what was linked")
@pytest.mark.parametrize("tool", TOOLS)
def test_wildcard_move_counts_a_link_to_a_missing_folder(
    tree, monkeypatch, capsys, tool
):
    (tree / "gone").mkdir()
    make_link(tree / "link-a", tree / "gone")
    (tree / "gone").rmdir()
    (tree / "link-b").mkdir()
    command = "Set-Location link-*; Remove-Item -Recurse full"
    assert tool_reason(tree, monkeypatch, capsys, tool, command)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("target", ["full", "sub"])
def test_question_mark_in_a_move_keeps_every_candidate(
    tree, monkeypatch, capsys, tool, target
):
    command = f"Set-Location ?ull; rm -Recurse {target}"
    assert tool_reason(tree, monkeypatch, capsys, tool, command)


@pytest.mark.skipif(os.name != "nt", reason="Drives exist only on Windows")
@pytest.mark.parametrize("target", ["\\Users", "FileSystem::\\Users", "\\nonexistent"])
def test_rm_from_the_root_of_an_unknown_drive_is_denied(
    tree, monkeypatch, capsys, target
):
    command = f"Set-Location $x; rm -r {target}"
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command) == (
        f"The working directory is unknown ({target}). Use an absolute path."
    )


@pytest.mark.skipif(os.name != "nt", reason="Drives exist only on Windows")
@pytest.mark.parametrize("tool", TOOLS)
def test_root_of_an_unknown_drive_is_denied(tree, monkeypatch, capsys, tool):
    command = "Set-Location $other; Remove-Item -Recurse \\nonexistent"
    reason = tool_reason(tree, monkeypatch, capsys, tool, command)
    assert reason.startswith("The working directory is unknown (\\nonexistent).")
    command = command.replace("$other", "empty")
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == ""


@pytest.mark.parametrize("tool", TOOLS)
def test_wildcard_matches_hidden_folders(tree, monkeypatch, capsys, tool):
    (tree / "empty" / ".hidden" / "x").mkdir(parents=True)
    command = "Remove-Item -Recurse empty\\*"
    assert tool_reason(tree, monkeypatch, capsys, tool, command)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    "command",
    [
        "Remove-Item file.txt",
        "Remove-Item -Recurse file.txt",
        "Remove-Item -Recurse -Force empty",
        "Remove-Item -Recurse nonexistent",
        'Remove-Item -LiteralPath "nonexistent\\" -Recurse',
        "Remove-Item -Recurse FileSystem::<tree>/empty",
        "Remove-Item -Recurse -LiteralPath 'ful[l]'",
        "Remove-Item -Recurse 'fu`ll'",
        "Remove-Item -Recurse '~nobody'",
        "Remove-Item full",
        "Remove-Item -Force $x",
        "Remove-Item -Recurse",
        "Remove-Item -Recurse empty -ErrorAction full",
        "Remove-Item -Recurse empty -ea:full",
        "Remove-Item -Recurse empty -Exclude full, *.txt",
        "Remove-Item empty -Recurse 2>full",
        "Get-ChildItem -Recurse full",
        "Get-ChildItem -Recurse -File full | Remove-Item",
        "echo 'Remove-Item -Recurse full'",
        'echo "Remove-Item -Recurse full"',
        "echo Remove-Item -Recurse full",
        "ls # Remove-Item -Recurse full",
        "cd full; Remove-Item -Recurse nonexistent",
        # One folder and one file match, so it moves to `empty`.
        "Set-Location [xe]*; Remove-Item -Recurse full",
        # Several folders match, so it does not move to `full`.
        "Set-Location f*l*; Remove-Item -Recurse sub",
        "",
    ],
)
def test_harmless_powershell_is_allowed(tree, monkeypatch, capsys, tool, command):
    assert tool_reason(tree, monkeypatch, capsys, tool, command) == ""


@pytest.mark.parametrize(
    "command",
    [
        "rm -r -i \\\n./empty",
        "rm -rf \\\n./empty",
        'echo "say \\" Remove-Item -Recurse full"',
        'echo "say \\"Remove-Item -Recurse full\\" now"',
        "git commit -F - <<'EOF'\nfix: Remove-Item -Recurse full\nEOF",
        "(cd full && ls); rm -rf sub",
        "rm -r empty/{a,b}",
        "cd $x; rm -r <tree>/empty",
    ],
)
def test_harmless_bash_is_allowed(tree, monkeypatch, capsys, command):
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command) == ""


# Each command, and the plain one-line command that it means.
READ_AS_BASH_DENIED = [
    ("rm -rf \\\n  ./full", "rm -rf ./full"),
    ("rm \\\n  -rf full", "rm -rf full"),
    ("git reset \\\n  --hard", "git reset --hard"),
    ("find . \\\n  -delete", "find . -delete"),
    ('bash -lc "rm -rf full"', "rm -rf full"),
    ("echo a#b; rm -rf full", "rm -rf full"),
    ("X+=1 rm -rf full", "rm -rf full"),
    ("sudo --user x git reset --hard", "git reset --hard"),
    ('rm -rf "fu\\\nll"', "rm -rf full"),
    ("bash <<EOF\nrm -rf \\\n  full\nEOF", "rm -rf full"),
]


@pytest.mark.parametrize(("command", "plain"), READ_AS_BASH_DENIED)
def test_bash_is_read_as_the_shell_does(tree, monkeypatch, capsys, command, plain):
    reason = tool_reason(tree, monkeypatch, capsys, "Bash", command)
    assert reason
    assert reason == tool_reason(tree, monkeypatch, capsys, "Bash", plain)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf full#x",
        "rm -rf \\\n  ./empty",
        'bash -lc "rm -rf empty"',
        "git commit -m 'rm -rf \\\n full'",
        "cat <<'EOF'\nrm -rf \\\n full\nEOF",
    ],
)
def test_bash_that_deletes_nothing_is_allowed(tree, monkeypatch, capsys, command):
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command) == ""


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize(
    ("command", "denied"),
    [
        ("Remove-Item -Recurse '[!]x'", True),
        ("Remove-Item -Recurse '[!]*'", True),
        ("Set-Location '[!]x'; Remove-Item -Recurse sub", True),
        ("Remove-Item -Recurse '[!]y'", False),
        ("Remove-Item -Recurse -LiteralPath '[!]x'", False),
        ("Remove-Item -Recurse '`[!]x'", False),
    ],
)
def test_bracketed_exclamation_mark_is_literal(
    tree, monkeypatch, capsys, tool, command, denied
):
    (tree / "!x" / "sub" / "deep").mkdir(parents=True)
    assert bool(tool_reason(tree, monkeypatch, capsys, tool, command)) == denied


@pytest.mark.parametrize(
    "command",
    [
        "printf 'rm \\\\\\n  -rf full' > s.sh; bash -c \"$(cat s.sh)\"",
        "printf 'git reset --hard' > s.sh; bash -lc \"cd . && $(cat s.sh)\"",
        "cat > s.sh <<'EOF'\nrm -rf full\nEOF\nsh -c \"`cat s.sh`\"",
        "printf 'rm -rf full' > s.sh; bash -c \"bash -c '$(cat s.sh)'\"",
        "printf 'rm -rf full' > s.sh; bash -c \"eval '$(cat s.sh)'\"",
        "printf 'rm -rf full' > s.sh; bash -c \"X=1 sudo $(cat s.sh)\"",
    ],
)
def test_shell_running_unknown_commands_is_denied(tree, monkeypatch, capsys, command):
    reason = tool_reason(tree, monkeypatch, capsys, "Bash", command)
    assert reason.startswith("Cannot check what ")


@pytest.mark.parametrize(
    "command",
    [
        'bash -c "echo $(date)"',
        "git status; bash -c 'echo $(date)'",
        'git status; bash -c "echo $(date)"',
        'git status; bash -lc "X=$(date) ls && cd \'$(pwd)\' # $(date)"',
        'git status; bash s.sh "$(date)"',
        'git status; powershell -Command "ls \'$(cygpath -w x)\'"',
    ],
)
def test_harmless_substitution_is_allowed(tree, monkeypatch, capsys, command):
    assert tool_reason(tree, monkeypatch, capsys, "Bash", command) == ""


@pytest.mark.parametrize("quote", ["'", '"'])
def test_here_string_is_text(tree, monkeypatch, capsys, quote):
    command = f"git commit -m @{quote}\nit's: Remove-Item -Recurse full\n{quote}@"
    assert tool_reason(tree, monkeypatch, capsys, "PowerShell", command) == ""
    command += "; Remove-Item -Recurse full"
    assert tool_reason(tree, monkeypatch, capsys, "PowerShell", command)


def test_rm_that_only_powershell_can_split_is_denied(tree, monkeypatch, capsys):
    command = 'rm -rf full; echo "a\\"'
    # Bash would run none of it, so `-rf` is not left to the Bash reading.
    assert not hook.splits_in_bash(command)
    reason = tool_reason(tree, monkeypatch, capsys, "Bash", command)
    assert reason == nonempty_reason("full")


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf full",
        "rm --recursive full",
        "git reset --hard",
        "if ($x) {git reset --hard}",
        "if ($x) { ls } else {git reset --hard}",
        "$x = git stash clear",
        "ls | xargs rm -r",
        "find full -delete",
        "bash -c 'rm -rf full'",
        'bash -lc "rm -rf full"',
        "sudo --user x git reset --hard",
        "cd full; bash -c 'rm -rf sub'",
        "python -c \"import shutil; shutil.rmtree('full')\"",
        "cmd /c rd /s /q full",
        "git clean -fdx",
        "ls 'a; npx rimraf full",
    ],
)
def test_powershell_tool_keeps_the_other_checks(tree, monkeypatch, capsys, command):
    reason = tool_reason(tree, monkeypatch, capsys, "PowerShell", command)
    assert reason
    assert hook.HOW_TO not in reason


@pytest.mark.parametrize(
    "command", ["git status", "git commit -m 'git reset --hard'", "rm -Force $x"]
)
def test_powershell_tool_allows_other_commands(tree, monkeypatch, capsys, command):
    assert tool_reason(tree, monkeypatch, capsys, "PowerShell", command) == ""


@pytest.mark.parametrize(
    ("tool", "command", "with_link"),
    [
        ("Bash", "rm -r tmp/x", True),
        ("Bash", "Remove-Item -Recurse tmp/x", False),
        ("PowerShell", "rm -r tmp/x", False),
    ],
)
def test_links_count_against_the_exception_in_powershell(
    session, tool, command, with_link
):
    call = {"tool_name": tool, "tool_input": {"command": command}}
    assert session.run(**call) == ""
    make_link(session.folder / "link", session.main)
    assert (session.run(**call) == "") == with_link


def test_both_readings_share_one_decision(session):
    checked = []
    real = hook.SessionFolders._check

    def check(self, folder: Path, links: bool) -> bool:
        checked.append(folder)
        return real(self, folder, links)

    session.monkeypatch.setattr(hook.SessionFolders, "_check", check)
    assert session.run(tool_input={"command": "rm -r tmp/x"}) == ""
    assert len(checked) == 1


def test_decision_is_not_shared_with_a_folder_behind_a_link(session):
    kept = make_folder(session.base / "data" / "x")
    (session.base / "data" / "child").mkdir()
    make_link(session.worktree / "tmp" / "link", session.base / "data" / "child")
    folders = hook.SessionFolders(str(session.claude_log))
    assert folders.allows(str(session.folder))
    # The system decides whether `..` follows the link, so ask for its real path.
    path = os.path.join(str(session.worktree), "tmp", "link", "..", "x")
    is_kept = os.path.realpath(path) == os.path.realpath(kept)
    assert folders.allows(path) == (not is_kept)


def test_decision_is_kept_for_the_folder_it_was_made_for(session):
    kept = make_folder(session.main / "tmp" / "kept")
    answers = [str(kept), str(session.folder)]
    real = os.path.realpath

    def realpath(path: str, **options: object) -> str:
        # A link that another process changes after the first look.
        is_link = str(path).endswith("changing") and answers
        return answers.pop(0) if is_link else real(path, **options)

    session.monkeypatch.setattr(hook.os.path, "realpath", realpath)
    folders = hook.SessionFolders(str(session.claude_log))
    assert not folders.allows(str(session.worktree / "tmp" / "changing"))
    assert not folders.allows(str(kept))


def crash(*args: object) -> None:
    raise IndexError("list index out of range")


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("name", hook.DELETE_NAMES)
@pytest.mark.parametrize("end", ["-Recurse full", "full `\n  -Recurse"])
def test_crash_of_the_powershell_reading_denies_deletes(
    tree, monkeypatch, capsys, tool, name, end
):
    monkeypatch.setattr(hook, "check_powershell", crash)
    reason = tool_reason(tree, monkeypatch, capsys, tool, f"{name} {end}")
    if tool == "Bash" and f"{name} {end}" == "rm -Recurse full":
        assert reason == nonempty_reason("full")
    else:
        assert reason.startswith("Stopped because the hook could not parse the command")
    assert tool_reason(tree, monkeypatch, capsys, tool, "ls full") == ""


def test_crash_of_the_powershell_reading_denies_risky_commands(
    tree, monkeypatch, capsys
):
    monkeypatch.setattr(hook, "check_powershell", crash)
    assert tool_reason(tree, monkeypatch, capsys, "PowerShell", "git status")
    assert tool_reason(tree, monkeypatch, capsys, "Bash", "git status") == ""


def test_crash_of_the_bash_reading_leaves_the_powershell_reading(
    tree, monkeypatch, capsys
):
    monkeypatch.setattr(hook, "check_shell", crash)
    assert tool_reason(tree, monkeypatch, capsys, "Bash", "ri -Recurse full")
    assert tool_reason(tree, monkeypatch, capsys, "Bash", "ri -Recurse 'full")
    assert tool_reason(tree, monkeypatch, capsys, "Bash", "ls 'full") == ""


@pytest.mark.parametrize("tool", TOOLS)
def test_deeply_nested_command_is_denied(tree, monkeypatch, capsys, tool):
    command = "(" * 5000 + "ri -Recurse full" + ")" * 5000
    assert tool_reason(tree, monkeypatch, capsys, tool, command)
