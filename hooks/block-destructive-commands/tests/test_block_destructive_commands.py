"""Tests for the PreToolUse hook that blocks deleting non-empty directories.

Run with: uv run --no-project --with pytest -m pytest hooks/block-destructive-commands/tests
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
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
    assert reason == "Cannot delete a non-empty directory (full). " + hook.HOW_TO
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
