"""Tests for the PreToolUse hook that blocks pull requests from other people's repositories.

Run with: uv run --no-project --with pytest -m pytest hooks/block-fork-pr-checkout/tests
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "block_fork_pr_checkout.py"
spec = importlib.util.spec_from_file_location("block_fork_pr_checkout", SCRIPT)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

REAL_QUERY = hook.PullRequestChecks.query

# Owner of the repository each pull request's branch is in. 12 is trusted.
OWNERS = {"12": "ribuka", "13": "stranger", "14": "RIBUKA", "15": None, "feature": "ribuka"}
MINE = "https://github.com/ribuka/keyrein"
OTHER = "https://github.com/other/project"


@pytest.fixture
def world(tmp_path: Path, monkeypatch) -> SimpleNamespace:
    """Settings, two repositories, and stand-ins for `gh pr view` and `git ls-remote --get-url`."""
    config = tmp_path / "config.conf"
    config.write_text("# comment\n\nALLOW_OWNER = ribuka\n", encoding="utf-8")
    monkeypatch.setattr(hook, "CONFIG", config)
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    remotes = {"origin": f"{MINE}.git", "ssh": "git@github.com:ribuka/keyrein.git",
               "other": OTHER, "lab": "https://gitlab.com/ribuka/keyrein.git",
               "local": "../keyrein"}
    calls: list[tuple[list[str], str | None]] = []

    def query(self, command: list[str], cwd: str | None) -> str:
        calls.append((command, cwd))
        if command[0] == "git":
            return remotes.get(command[-1], command[-1]) + "\n"
        selector = command[3].rsplit("/", 1)[-1]
        if selector not in OWNERS:
            raise hook.QueryError("gh failed: no pull request")
        login = OWNERS[selector]
        return json.dumps({"headRepositoryOwner": login and {"login": login}})

    monkeypatch.setattr(hook.PullRequestChecks, "query", query)
    return SimpleNamespace(root=root, config=config, calls=calls)


def run_hook(monkeypatch, capsys, command: str, root: Path, **extra) -> str:
    data = {"tool_input": {"command": command}, "cwd": root.as_posix()} | extra
    stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode("utf-8")))
    monkeypatch.setattr(hook.sys, "stdin", stdin)
    hook.main()
    return capsys.readouterr().out


def denial(out: str) -> str:
    """Return the reason of a deny decision."""
    assert out.isascii()
    decision = json.loads(out)["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    return decision["permissionDecisionReason"]


# Each command brings in the pull request {n}.
BRING_IN = [
    "gh pr checkout {n}",
    "gh pr co {n}",
    "gh co {n}",
    "gh.exe pr checkout {n}",
    f"gh pr checkout {MINE}/pull/{{n}}",
    "gh pr checkout {n} -R other/project",
    "gh pr checkout {n} --repo=other/project",
    "gh pr -R other/project checkout {n}",
    "gh pr checkout -b topic {n}",
    "gh pr checkout --worktree ../wt --detach -f {n}",
    "gh pr checkout -- {n}",
    "git fetch origin pull/{n}/head",
    "git fetch origin pull/{n}/merge",
    "git fetch origin +refs/pull/{n}/head:refs/heads/pr",
    "git fetch --depth 1 -q origin main pull/{n}/head:pr",
    "git fetch -- origin pull/{n}/head",
    "git fetch ssh pull/{n}/head",
    f"git fetch {MINE} pull/{{n}}/head",
    "git pull --no-rebase origin pull/{n}/head",
    "git -C sub fetch origin pull/{n}/head",
    "git --git-dir=.git fetch origin pull/{n}/head",
    "cd sub && gh pr checkout {n}",
    "git status; gh pr checkout {n} | tail -3",
    "if true; then gh pr checkout {n}; fi",
    "env FOO=1 gh pr checkout {n}",
    "timeout -s KILL 60 gh pr checkout {n}",
    "sudo --user root gh pr checkout {n}",
    "sudo --user root git fetch origin pull/{n}/head",
    'echo "$(gh pr checkout {n})"',
    "bash -c 'git fetch origin pull/{n}/head'",
    "bash <<'EOF'\ngh pr checkout {n}\nEOF",
    "bash -lc 'gh pr checkout {n}'",
    "bash --norc -c -e -- 'gh pr checkout {n}' _ x",
    "bash --rcfile x +o history -O extglob -lc 'gh pr checkout {n}'",
    'bash -euo pipefail -c "echo $(date); gh pr checkout {n}"',
    "for x in 1; do gh pr checkout {n}; done",
    "timeout -vk 1s 30s gh pr checkout {n}",
    "timeout -k1s 30s gh pr checkout {n}",
    "timeout --kill 1s 30s gh pr checkout {n}",
    "sudo -nu root gh pr checkout {n}",
    "git fetch -qj 4 origin pull/{n}/head",
    "git pull -rmerges origin pull/{n}/head",
    "git pull -r origin pull/{n}/head",
    "git pull -Skeys -s ort origin pull/{n}/head",
    "echo 'GIT_DIR is inherited'; echo GIT_DIR HOME=x; gh pr checkout {n}",
    "printenv HOME; git fetch origin pull/{n}/head",
    "export FOO=1; unset BAR; gh pr checkout {n}",
    "env -u FOO -C sub gh pr checkout {n}",
    'echo "$HOME" "$GIT_DIR"; gh pr checkout {n}',
    "gh pr checkout \\\n  {n}",
    "gh pr check\\\nout {n} \\\n  --detach",
    "git -c core.pager=cat fetch origin pull/{n}/head",
    "git config user.name x && gh pr checkout {n}",
    "git remote -v; git config --get remote.origin.url; gh pr checkout {n}",
    f"git remote set-url origin {OTHER}; gh pr checkout {{n}} -R o/r",
]


@pytest.mark.parametrize("command", BRING_IN)
def test_own_pull_request_is_allowed(world, monkeypatch, capsys, command):
    assert run_hook(monkeypatch, capsys, command.replace("{n}", "12"), world.root) == ""
    assert world.calls


@pytest.mark.parametrize("command", BRING_IN)
def test_other_owner_is_denied(world, monkeypatch, capsys, command):
    out = run_hook(monkeypatch, capsys, command.replace("{n}", "13"), world.root)
    reason = denial(out)
    assert "stranger" in reason
    assert reason.endswith(hook.ADVICE)


NOT_BRINGING_IN = [
    "git status && git diff",
    "gh pr view 13",
    "gh pr diff 13",
    "gh pr merge 13 --merge",
    "gh pr checkout --help",
    "gh pr checkout -h",
    "gh pr comment 13 --body checkout",
    "git fetch",
    "git fetch --prune origin",
    "git fetch origin main",
    "git fetch origin 'refs/heads/*:refs/remotes/origin/*'",
    "git pull --rebase origin main",
    "git ls-remote origin 'refs/pull/*/head'",
    "git config --get-all remote.origin.fetch refs/pull/",
    "git config --unset remote.origin.fetch refs/pull/",
    "git config get --value refs/pull/ remote.origin.fetch",
    "git checkout topic",
    'git commit -m "gh pr checkout 13"',
    "git commit -F - <<'EOF'\ngit fetch origin pull/13/head\nEOF",
    "echo 'git fetch origin pull/13/head'",
    "echo ok # gh pr checkout 13",
    "orca worktree create --name x --pr 13",
    "env echo gh pr checkout 13",
    "timeout 5 echo git fetch origin pull/13/head",
    "xargs echo 'gh pr checkout'",
    "xargs git fetch origin main",
    "xargs sh -c 'git status'",
    'xargs sh -c "echo $(date); git fetch origin"',
    "xargs git -c a.b=c fetch origin 'refs/heads/*:refs/remotes/origin/*'",
    "xargs gh pr checkout --help",
    'cd "$UNKNOWN" && git status',
    "echo 'unclosed",
    "bash -c 'printf \"%s\" \"$@\"' _ -lc 'gh pr checkout'",
    "bash script.sh -c 'gh pr checkout 13'",
]


@pytest.mark.parametrize("command", NOT_BRINGING_IN)
def test_other_commands_are_allowed_without_a_query(world, monkeypatch, capsys, command):
    world.config.unlink()
    assert run_hook(monkeypatch, capsys, command, world.root) == ""
    assert world.calls == []


# (command, part of the reason): denied without asking GitHub about a pull request.
UNKNOWN = [
    ("gh pr checkout", "Pass the pull request number"),
    ("gh pr checkout -R ribuka/keyrein", "Pass the pull request number"),
    ("gh co", "Pass the pull request number"),
    ("git fetch origin 'refs/pull/*/head:refs/remotes/pr/*'", "Cannot tell which"),
    ("git fetch origin 'pull/*'", "Cannot tell which"),
    ("git fetch origin '+refs/*:refs/*'", "Cannot tell which"),
    ("git fetch origin 'refs/*/head:refs/x/*'", "Cannot tell which"),
    ("git fetch origin pull/$PR/head", "Cannot tell which"),
    ("git fetch origin pull/$(cat n)/head", "Cannot tell which"),
    ("git config --add remote.origin.fetch '+refs/pull/*/head:refs/pr/*'", "git config"),
    ("git config set remote.origin.fetch '+refs/pull/*/head:refs/pr/*'", "git config"),
    ("git -c remote.origin.fetch=+refs/pull/*/head:refs/pr/* fetch", "git -c"),
    ("echo 12 | xargs gh pr checkout", "xargs"),
    ("for n in 12; do gh pr checkout $n; done", "Write it literally"),
    ("gh pr checkout `cat n`", "Write it literally"),
    ("gh pr checkout 12 -R $REPO", "Write it literally"),
    ("git fetch $REMOTE pull/12/head", "Write it literally"),
    ("git --git-dir $DIR fetch origin pull/12/head", "Write it literally"),
    ("gh pr checkout 'a&calc'", "unexpected characters"),
    ("gh pr checkout -- --web", "unexpected characters"),
    ("GH_REPO=other/project gh pr checkout 12", "-R OWNER/REPO"),
    ("export GH_HOST=example.com; gh pr checkout 12", "-R OWNER/REPO"),
    ("cd missing; gh pr checkout 12", "-R OWNER/REPO"),
    ("echo 12 | xargs -rn 1 gh pr checkout", "xargs"),
    ("echo 12 | xargs -I {} sh -c 'gh pr checkout {}'", "xargs"),
    ("xargs -iPR sh -c 'gh pr checkout PR'", "xargs"),
    ("xargs -ri12 env FOO=1 bash -c 'gh pr checkout 12'", "xargs"),
    ("xargs git fetch origin pull/12/head", "xargs"),
    ("xargs -I {} git fetch origin pull/{}/head", "Cannot tell which"),
    ("xargs -I {} git -C {} pull origin refs/pull/12/head", "xargs"),
    ("xargs sh -c 'git fetch origin \"refs/*:refs/x/*\"'", "Cannot tell which"),
    ("xargs sh -c \"echo $(date); git fetch origin 'refs/*'\"", "Cannot tell which"),
    ("bash -c \"echo $(date); git fetch origin 'refs/*'\"", "Cannot tell which"),
    ("xargs git -c remote.origin.fetch=+refs/pull/*/head:x fetch", "git -c"),
    ("xargs sh -c 'bash <<EOF\ngh pr checkout 12\nEOF'", "could not be parsed"),
    ("xargs pwsh -Command 'gh pr checkout 12'", "xargs"),
    ("git fetch origin 'refs/*' 'unclosed", "could not be parsed"),
    ("gh pr check\\\nout 12 'unclosed", "could not be parsed"),
    ("xargs git config --add remote.origin.fetch +refs/pull/1/head:x", "git config"),
    ("GIT_DIR=../x/.git git fetch origin pull/12/head", "GIT_DIR"),
    ("env -u GIT_CONFIG_GLOBAL git fetch origin pull/12/head", "GIT_CONFIG_GLOBAL"),
    ("unset GIT_CONFIG_GLOBAL; git fetch origin pull/12/head", "GIT_CONFIG_GLOBAL"),
    ("env -u GH_REPO gh pr checkout 12", "GH_REPO"),
    ("env -i git fetch origin pull/12/head", "environment (-i)"),
    ("env --ignore-environment gh pr checkout 12", "--ignore-environment"),
    ("env - gh pr checkout 12", "environment (-)"),
    ("unset HOME; git fetch origin pull/12/head", "HOME"),
    ("unset -v FOO XDG_CONFIG_HOME && gh pr checkout 12", "XDG_CONFIG_HOME"),
    ("export HOME=/tmp; git fetch origin pull/12/head", "HOME=/tmp"),
    ("GH_REPO+=x gh pr checkout 12", "GH_REPO+=x"),
    ("GH_REPO+=x; gh pr checkout 12", "GH_REPO+=x"),
    ("export HOME+=x; git fetch origin pull/12/head", "HOME+=x"),
    ("read -r GH_REPO < f; gh pr checkout 12", "GH_REPO"),
    ("for GH_REPO in o/r; do gh pr checkout 12; done", "GH_REPO"),
    ("export GH_REPO; gh pr checkout 12", "GH_REPO"),
    ("GIT_DIR=x; git fetch origin pull/12/head", "GIT_DIR=x"),
    ("env --unset=HOME git fetch origin pull/12/head", "HOME"),
    ("env -uHOME git fetch origin pull/12/head", "HOME"),
    ("HOME=/tmp git fetch origin pull/12/head", "HOME="),
    ("GIT_CONFIG_COUNT=1 git fetch origin pull/12/head", "GIT_CONFIG"),
    ("git --config-env=url.x.insteadOf=Y fetch origin pull/12/head", "--config-env"),
    ("git -c url.$X.insteadOf=y fetch origin pull/12/head", "Write it literally"),
    (f"git remote set-url origin {OTHER} && git fetch origin pull/12/head", "alone first"),
    (f"git config url.{OTHER}.insteadOf {MINE}; git fetch {MINE} pull/12/head", "alone first"),
    ("pushd sub && gh pr checkout 12", "alone first"),
    ("gh repo set-default other/project; gh pr checkout 12", "alone first"),
    ('cd "$DIR" && git fetch https://github.com/ribuka/x pull/12/head', "Run cd alone first"),
    ('cd "$DIR" && git fetch origin pull/12/head', "Run cd alone first"),
    ("git -C missing fetch origin pull/12/head", "Run cd alone first"),
    ("gh pr checkout 12 'unclosed", "could not be parsed"),
    ("git fetch origin pull/12/head 'unclosed", "could not be parsed"),
]


@pytest.mark.parametrize(("command", "part"), UNKNOWN)
def test_undeterminable_target_is_denied(world, monkeypatch, capsys, command, part):
    reason = denial(run_hook(monkeypatch, capsys, command, world.root))
    assert part in reason
    assert reason.endswith(hook.ADVICE)
    assert not [command for command, _ in world.calls if command[0] == "gh"]


@pytest.mark.parametrize(("command", "part"), [
    ("gh pr checkout 99", "no pull request"),
    ("gh pr checkout 15", "no longer exists"),
    ("git fetch missing pull/12/head", "not a repository on github.com"),
    ("git fetch lab pull/12/head", "not a repository on github.com"),
    ("git fetch local pull/12/head", "not a repository on github.com"),
    ("git fetch https://github.com.example.com/ribuka/x pull/12/head",
     "not a repository on github.com"),
])
def test_unconfirmed_pull_request_is_denied(world, monkeypatch, capsys, command, part):
    assert part in denial(run_hook(monkeypatch, capsys, command, world.root))


@pytest.mark.parametrize("answer", ["", "[]", "{}", "null", '{"headRepositoryOwner": 1}'])
def test_unreadable_answer_is_denied(world, monkeypatch, capsys, answer):
    monkeypatch.setattr(hook.PullRequestChecks, "query", lambda *args: answer)
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "unreadable answer" in denial(out)


def test_one_foreign_pull_request_denies_the_whole_command(world, monkeypatch, capsys):
    command = "gh pr checkout 12 && git fetch origin pull/13/head"
    assert "stranger" in denial(run_hook(monkeypatch, capsys, command, world.root))


def test_owner_case_is_ignored(world, monkeypatch, capsys):
    assert run_hook(monkeypatch, capsys, "gh pr checkout 14", world.root) == ""


def test_branch_selector_is_queried_in_the_working_directory(world, monkeypatch, capsys):
    assert run_hook(monkeypatch, capsys, "cd sub; gh pr checkout feature", world.root) == ""
    [(command, cwd)] = world.calls
    assert command == ["gh", "pr", "view", "feature", "--json", "headRepositoryOwner"]
    assert Path(cwd) == world.root / "sub"


def test_fetch_queries_the_repository_of_the_remote(world, monkeypatch, capsys):
    command = "git -C sub -c a.b=c fetch other pull/12/head"
    assert run_hook(monkeypatch, capsys, command, world.root) == ""
    (git, cwd), (gh, _) = world.calls
    assert git == ["git", "-c", "a.b=c", "ls-remote", "--get-url", "--", "other"]
    assert Path(cwd) == world.root / "sub"
    assert gh[-2:] == ["-R", "github.com/other/project"]


@pytest.mark.parametrize("command", [
    "gh pr checkout topic#13",
    "gh pr checkout 'topic#13'",
    "gh pr checkout topic\\\n#13",
])
def test_hash_inside_a_word_is_part_of_the_branch(world, monkeypatch, capsys, command):
    monkeypatch.setitem(OWNERS, "topic", "ribuka")
    monkeypatch.setitem(OWNERS, "topic#13", "stranger")
    assert "topic#13" in denial(run_hook(monkeypatch, capsys, command, world.root))


@pytest.mark.parametrize(("command", "allowed"), [
    ("gh pr checkout 12", False),
    ("git fetch origin pull/12/head", False),
    ("gh pr checkout 12 -R o/r", True),
    ("git status", True),
])
def test_input_without_cwd(world, monkeypatch, capsys, command, allowed):
    out = run_hook(monkeypatch, capsys, command, world.root, cwd=None)
    if allowed:
        assert out == ""
    else:
        assert "working directory is unknown" in denial(out)


def test_repeated_pull_request_is_queried_once(world, monkeypatch, capsys):
    command = "gh pr checkout 12 -R o/r; gh pr checkout 12 -R o/r"
    assert run_hook(monkeypatch, capsys, command, world.root) == ""
    assert len(world.calls) == 1


@pytest.mark.parametrize(("text", "part"), [
    (None, "cannot read"),
    ("", "missing key"),
    ("ALLOW_OWNER=", "line 1: empty value"),
    ("ALLOW_OWNER", "line 1: expected KEY=VALUE"),
    ("ALLOW_OWNER=ribuka\nOWNER=x", "line 2: unknown key"),
])
def test_invalid_config_denies_pull_requests(world, monkeypatch, capsys, text, part):
    if text is None:
        world.config.unlink()
    else:
        world.config.write_text(text, encoding="utf-8")
    reason = denial(run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root))
    assert part in reason
    assert "config.conf" in reason


def test_local_config_replaces_the_shared_owners(world, monkeypatch, capsys):
    world.config.with_name("config.local.conf").write_text(
        "ALLOW_OWNER=someone\nALLOW_OWNER=Stranger\n", encoding="utf-8")
    assert run_hook(monkeypatch, capsys, "gh pr checkout 13", world.root) == ""
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "not of someone or stranger" in denial(out)


def test_invalid_local_config_is_denied(world, monkeypatch, capsys):
    world.config.with_name("config.local.conf").write_text("x", encoding="utf-8")
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "config.local.conf: line 1" in denial(out)


def test_shipped_config_is_valid():
    assert hook.read_config_file(SCRIPT.with_name("config.conf")) == ["ribuka"]


def test_crash_denies_only_commands_that_may_bring_in(world, monkeypatch, capsys):
    def crash(*args):
        raise IndexError("boom")

    monkeypatch.setattr(hook, "check_shell", crash)
    assert "IndexError: boom" in denial(
        run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root))
    assert run_hook(monkeypatch, capsys, "git status", world.root) == ""


def test_only_the_bash_tool_is_checked(world, monkeypatch, capsys):
    command = "gh pr checkout 13"
    assert run_hook(monkeypatch, capsys, command, world.root, tool_name="apply_patch") == ""
    denial(run_hook(monkeypatch, capsys, command, world.root, tool_name="Bash"))


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch) -> Path:
    """Put a `gh` on PATH that runs the returned Python file through a shim."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "fake_gh.py"
    if os.name == "nt":
        (bin_dir / "gh.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        shim = bin_dir / "gh"
        shim.write_text(f'#!/bin/sh\n"{sys.executable}" "{script}" "$@"\n')
        shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    return script


@pytest.fixture
def real_query(world, monkeypatch) -> None:
    """Run real processes instead of the stand-in."""
    monkeypatch.setattr(hook.PullRequestChecks, "query", REAL_QUERY)


def test_query_runs_gh(world, real_query, fake_gh, monkeypatch, capsys):
    fake_gh.write_text(
        "import json, sys\n"
        "assert sys.argv[1:] == ['pr', 'view', '12', '--json', 'headRepositoryOwner']\n"
        "print(json.dumps({'headRepositoryOwner': {'login': 'ribuka'}}))\n")
    assert run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root) == ""


def test_failed_query_is_denied(world, real_query, fake_gh, monkeypatch, capsys):
    fake_gh.write_text("import sys\nsys.exit('not logged in')\n")
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "gh failed: not logged in" in denial(out)


def test_slow_query_is_denied_in_time(world, real_query, fake_gh, monkeypatch, capsys):
    # The sleeping process is a child of the shim, so it outlives the killed shim.
    fake_gh.write_text("import time\ntime.sleep(8)\n")
    monkeypatch.setattr(hook, "QUERY_SECONDS", 0.5)
    start = time.monotonic()
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "did not answer within" in denial(out)
    assert time.monotonic() - start < 5


def test_rewritten_url_is_resolved_by_git(world, real_query, fake_gh, monkeypatch, capsys):
    out = run_hook(
        monkeypatch, capsys,
        "git -c url.https://example.com/.insteadOf=https://github.com/"
        " fetch https://github.com/ribuka/keyrein pull/12/head", world.root)
    assert "not a repository on github.com" in denial(out)


@pytest.mark.skipif(os.name != "nt", reason="batch shims exist only on Windows")
def test_batch_shim_gets_no_special_characters(
    world, real_query, fake_gh, tmp_path, monkeypatch, capsys
):
    (tmp_path / "bin" / "git.cmd").write_text(f'@echo ran> "{tmp_path / "ran"}"\n')
    monkeypatch.setenv("PATHEXT", ".CMD;.EXE")
    out = run_hook(
        monkeypatch, capsys, "git fetch 'a&calc' pull/12/head", world.root)
    assert "cannot pass this safely" in denial(out)
    assert not (tmp_path / "ran").exists()


def test_missing_gh_is_denied(world, real_query, monkeypatch, capsys):
    monkeypatch.setattr(hook.shutil, "which", lambda name: None)
    out = run_hook(monkeypatch, capsys, "gh pr checkout 12", world.root)
    assert "gh not found" in denial(out)


@pytest.mark.parametrize(("url", "repo"), [
    ("https://github.com/o/r", "github.com/o/r"),
    ("https://github.com/o/r.git", "github.com/o/r"),
    ("https://token@github.com/o/r.x.git/", "github.com/o/r.x"),
    ("git@github.com:o/r.git", "github.com/o/r"),
    ("ssh://git@ssh.github.com:443/o/r.git", "github.com/o/r"),
    ("https://example.com/github.com/r", None),
    ("https://github.com@example.com/o/r", None),
    ("git@work:o/r.git", None),
    ("https://github.com/o", None),
    ("C:/github.com/o/r", None),
])
def test_github_repo(url, repo):
    assert hook.github_repo(url) == repo
