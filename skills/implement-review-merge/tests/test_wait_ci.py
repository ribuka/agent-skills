"""Exercise the CI wait with a stub gh and a deterministic monotonic clock."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
HEAD = "a" * 40
OTHER = "b" * 40
GH = "C:/shim/gh.cmd"
ARGS = ["--pr", "135", "--head", HEAD]


def run_(name: str, conclusion: str | None, status: str = "completed") -> dict[str, object]:
    return {"name": name, "status": status, "conclusion": conclusion, "details_url": f"https://ci/{name}"}


def status_(context: str, state: str) -> dict[str, object]:
    return {"context": context, "state": state, "target_url": None}


OK = run_("test", "success")
BAD = run_("lint", "failure")
RUNNING = run_("build", None, "in_progress")


class World:
    """What the stub gh answers: one look per list entry, the last one repeated.

    A look is `(head, check-run pages, status pages)`, or an exception or a
    completed process that the first call of that look gives.
    """

    def __init__(self) -> None:
        self.clock = 0.0
        self.looks: list[object] = []
        self.look_times: list[float] = []
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.seconds_per_call = 0.0

    def gh(self, command: list[str], **options: object) -> subprocess.CompletedProcess:
        self.calls.append(command)
        self.timeouts.append(options["timeout"])
        endpoint = command[-1].removeprefix("repos/{owner}/{repo}/")
        if endpoint == "pulls/135":
            self.look_times.append(self.clock)
        self.clock += self.seconds_per_call
        look = self.looks[min(len(self.look_times), len(self.looks)) - 1]
        if isinstance(look, Exception):
            raise look
        if isinstance(look, subprocess.CompletedProcess):
            return look
        head, runs, statuses = look
        answer = {
            "pulls/135": {"head": {"sha": head}},
            f"commits/{HEAD}/check-runs": [{"total_count": 9, "check_runs": page} for page in runs],
            # Without any status, GitHub answers `pending` with an empty list.
            f"commits/{HEAD}/status": [{"state": "pending", "statuses": page} for page in statuses],
        }[endpoint]
        return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")


def look(*runs: dict[str, object], statuses: tuple[dict[str, object], ...] = (), head: str = HEAD) -> tuple:
    return head, [list(runs)], [list(statuses)]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: World) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("wait_ci", SCRIPTS / "wait_ci.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SKILL_DIR", tmp_path)
    shutil.copy2(SCRIPTS.parent / "config.conf", tmp_path / "config.conf")
    monkeypatch.setattr(mod.shutil, "which", lambda name: GH if name == "gh" else None)
    monkeypatch.setattr(mod.subprocess, "run", world.gh)
    monkeypatch.setattr(mod.time, "monotonic", lambda: world.clock)

    def sleep(seconds: float) -> None:
        world.clock += seconds

    monkeypatch.setattr(mod.time, "sleep", sleep)
    return mod


Out = Callable[[], list[str]]


@pytest.fixture
def out(capsys: pytest.CaptureFixture[str]) -> Out:
    return lambda: capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("once", [True, False])
@pytest.mark.parametrize("given,code,lines", [
    (look(OK), 0, [f"ci: passed {HEAD} (1 checks)"]),
    (look(OK, run_("a", "neutral"), run_("b", "skipped")), 0, [f"ci: passed {HEAD} (3 checks)"]),
    (look(statuses=(status_("ext", "success"),)), 0, [f"ci: passed {HEAD} (1 checks)"]),
    (look(OK, statuses=(status_("ext", "success"),)), 0, [f"ci: passed {HEAD} (2 checks)"]),
    (look(OK, BAD), 3, [f"ci: failed {HEAD} (1 of 2 checks)", "failed: lint (failure) https://ci/lint"]),
    (look(OK, statuses=(status_("ext", "error"),)), 3,
     [f"ci: failed {HEAD} (1 of 2 checks)", "failed: ext (error) no URL"]),
    # A later page holds the failure.
    ((HEAD, [[OK], [BAD]], [[]]), 3,
     [f"ci: failed {HEAD} (1 of 2 checks)", "failed: lint (failure) https://ci/lint"]),
    ((HEAD, [[OK]], [[status_("x", "success")], [status_("ext", "failure")]]), 3,
     [f"ci: failed {HEAD} (1 of 3 checks)", "failed: ext (failure) no URL"]),
])
def test_finished_checks(module: ModuleType, world: World, out: Out, once: bool, given: tuple,
                         code: int, lines: list[str]) -> None:
    world.looks = [given]
    assert module.main([*ARGS, *(["--once"] if once else [])]) == code
    assert out() == lines
    assert world.look_times == [0.0]


@pytest.mark.parametrize("conclusion", ["cancelled", "timed_out", "action_required", "stale",
                                        "startup_failure", "new-value", None])
def test_any_other_conclusion_is_a_failure(module: ModuleType, world: World, conclusion: str | None) -> None:
    world.looks = [look(OK, run_("x", conclusion))]
    assert module.main([*ARGS, "--once"]) == 3


@pytest.mark.parametrize("given,code,line", [
    (look(OK, RUNNING), 8, f"ci: pending {HEAD} (1 of 2 checks not finished)"),
    (look(OK, run_("x", None, "queued")), 8, f"ci: pending {HEAD} (1 of 2 checks not finished)"),
    (look(OK, statuses=(status_("ext", "pending"),)), 8, f"ci: pending {HEAD} (1 of 2 checks not finished)"),
    (look(), 8, f"ci: pending {HEAD} (no checks registered)"),
    # A failure decides, whatever is still running.
    (look(BAD, RUNNING), 3, f"ci: failed {HEAD} (1 of 2 checks)"),
    (look(OK, head=OTHER), 4, f"ci: head changed: expected {HEAD}, now {OTHER}"),
])
def test_once_never_waits(module: ModuleType, world: World, out: Out, given: tuple, code: int,
                          line: str) -> None:
    world.looks = [given, look(OK)]
    assert module.main([*ARGS, "--once"]) == code
    assert out()[0] == line
    assert world.look_times == [0.0] and world.clock == 0.0


def test_reads_every_page_through_rest_without_jq(module: ModuleType, world: World) -> None:
    world.looks = [look(OK)]
    assert module.main([*ARGS, "--once"]) == 0
    get = [GH, "api", "--method", "GET"]
    pages = ["--paginate", "--slurp", "-f", "per_page=100"]
    assert world.calls == [
        [*get, "repos/{owner}/{repo}/pulls/135"],
        [*get, *pages, f"repos/{{owner}}/{{repo}}/commits/{HEAD}/check-runs"],
        [*get, *pages, f"repos/{{owner}}/{{repo}}/commits/{HEAD}/status"],
    ]


def test_waits_for_the_head_then_registration_then_every_check(
        module: ModuleType, world: World, out: Out) -> None:
    world.looks = [look(OK, head=OTHER), look(), look(BAD, RUNNING), look(BAD, run_("build", "success"))]
    assert module.main(ARGS) == 3
    assert out()[0] == f"ci: failed {HEAD} (1 of 2 checks)"
    assert world.look_times == [0.0, 10.0, 20.0, 30.0]


def test_head_that_changes_after_it_was_seen_ends_the_wait(module: ModuleType, world: World, out: Out) -> None:
    world.looks = [look(RUNNING), look(OK, head=OTHER)]
    assert module.main(ARGS) == 4
    assert out() == [f"ci: head changed: expected {HEAD}, now {OTHER}"]
    assert world.look_times == [0.0, 10.0]


@pytest.mark.parametrize("given,code,line,end", [
    (look(), 2, f"ci: timeout after 300s: no checks registered on {HEAD}", 300.0),
    (look(OK, head=OTHER), 4, f"ci: head changed: expected {HEAD}, now {OTHER}", 300.0),
    (look(OK, RUNNING), 2, f"ci: timeout after 1800s: 1 of 2 checks not finished on {HEAD}", 1800.0),
])
def test_deadlines(module: ModuleType, world: World, out: Out, given: tuple, code: int, line: str,
                   end: float) -> None:
    world.looks = [given]
    assert module.main(ARGS) == code
    assert out() == [line]
    assert world.clock == end
    assert world.look_times[-1] == end - 10


@pytest.mark.parametrize("before,line,end", [
    (look(), f"ci: timeout after 300s: no checks registered on {HEAD}", 300.0),
    (look(RUNNING), f"ci: timeout after 1800s: 1 of 1 checks not finished on {HEAD}", 1800.0),
])
def test_what_appears_at_the_deadline_is_too_late(module: ModuleType, world: World, out: Out, before: tuple,
                                                  line: str, end: float) -> None:
    world.looks = [before] * int(end / 10) + [look(OK)]
    assert module.main(ARGS) == 2
    assert out() == [line]


@pytest.mark.parametrize("before,late,line,end", [
    (look(), look(RUNNING), f"ci: timeout after 300s: no checks registered on {HEAD}", 300.0),
    (look(RUNNING), look(OK), f"ci: timeout after 1800s: 1 of 1 checks not finished on {HEAD}", 1800.0),
])
def test_an_answer_that_arrives_after_the_deadline_is_not_used(
        module: ModuleType, world: World, out: Out, before: tuple, late: tuple, line: str, end: float) -> None:
    world.looks = [before] * int(end / 10 - 1) + [late]

    def gh(command: list[str], **options: object) -> subprocess.CompletedProcess:
        # The last look starts 10 seconds before the deadline; each of its calls takes 4.
        world.seconds_per_call = 4.0 if world.clock >= end - 10 else 0.0
        return world.gh(command, **options)

    module.subprocess.run = gh
    assert module.main(ARGS) == 2
    assert out() == [line]
    assert world.look_times[-1] == end - 10
    assert world.timeouts[-3:] == [10, 6, 2]


def test_the_overall_deadline_also_bounds_registration(module: ModuleType, world: World, out: Out) -> None:
    (module.SKILL_DIR / "config.local.conf").write_text("CI_TIMEOUT_SECONDS=25\n", encoding="utf-8")
    world.looks = [look()]
    assert module.main(ARGS) == 2
    assert out() == [f"ci: timeout after 25s: no checks registered on {HEAD}"]
    assert world.look_times == [0.0, 10.0, 20.0]


def failure(kind: str) -> object:
    return {
        "exit": subprocess.CompletedProcess([], 1, "", "gh: Bad gateway\n(HTTP 502)"),
        "json": subprocess.CompletedProcess([], 0, "{", ""),
        "shape": subprocess.CompletedProcess([], 0, "[]", ""),
        "null": subprocess.CompletedProcess([], 0, "null", ""),
        "hang": subprocess.TimeoutExpired([], 60),
        "missing": FileNotFoundError("gh missing"),
    }[kind]


@pytest.mark.parametrize("kind", ["exit", "json", "shape", "null", "hang", "missing"])
def test_three_failed_looks_in_a_row_end_the_wait(module: ModuleType, world: World, out: Out, kind: str) -> None:
    world.looks = [failure(kind)]
    assert module.main(ARGS) == 1
    lines = out()
    assert len(lines) == 1 and lines[0].startswith("error: ")
    assert world.look_times == [0.0, 10.0, 20.0]


def test_recovered_failures_do_not_add_up(module: ModuleType, world: World) -> None:
    bad = failure("exit")
    world.looks = [bad, bad, look(RUNNING), bad, bad, look(OK)]
    assert module.main(ARGS) == 0
    assert len(world.look_times) == 6


@pytest.mark.parametrize("runs,statuses", [
    ({}, [status_("ext", "success")]), (None, [status_("ext", "success")]), ([OK], {}), ([OK], None),
])
def test_a_list_of_another_type_never_passes(module: ModuleType, world: World, out: Out, runs: object,
                                             statuses: object) -> None:
    world.looks = [(HEAD, [runs], [statuses])]
    assert module.main([*ARGS, "--once"]) == 1
    assert out()[0].startswith("error: unexpected gh response: ")


def test_an_answer_without_pages_never_passes(module: ModuleType, world: World) -> None:
    world.looks = [(HEAD, [], [[status_("ext", "success")]])]
    assert module.main([*ARGS, "--once"]) == 1


def test_once_does_not_try_again(module: ModuleType, world: World, out: Out) -> None:
    world.looks = [failure("exit"), look(OK)]
    assert module.main([*ARGS, "--once"]) == 1
    assert out() == ["error: gh api pulls/135 failed (exit 1): gh: Bad gateway (HTTP 502)"]
    assert world.look_times == [0.0]


def test_a_call_gets_60_seconds_or_the_time_left(module: ModuleType, world: World) -> None:
    (module.SKILL_DIR / "config.local.conf").write_text("CI_TIMEOUT_SECONDS=65\n", encoding="utf-8")
    world.looks = [look(RUNNING)]
    assert module.main(ARGS) == 2
    assert world.timeouts[0] == 60
    assert world.timeouts[3] == 55
    assert min(world.timeouts) == 5


def test_gh_not_found(module: ModuleType, world: World, out: Out, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    assert module.main(ARGS) == 1
    assert out() == ["error: gh: command not found"]
    assert world.calls == []


def test_invalid_config_prevents_gh(module: ModuleType, world: World, out: Out) -> None:
    (module.SKILL_DIR / "config.local.conf").write_text("CI_TIMEOUT_SECONDS=0\n", encoding="utf-8")
    assert module.main(ARGS) == 1
    assert "CI_TIMEOUT_SECONDS must be a positive integer" in out()[0]
    assert world.calls == []


@pytest.mark.parametrize("given", ["A" * 40, "aAbB" * 10])
def test_head_is_normalized_to_lowercase(module: ModuleType, given: str) -> None:
    assert module.parse_args(["--pr", "135", "--head", given]) == (135, given.lower(), False)


@pytest.mark.parametrize("argv", [
    [], ["--pr", "135"], ["--head", HEAD], [*ARGS, "--extra"],
    ["--pr", "135", "--head"], ["--pr", "--head", HEAD], ["--pr", "abc", "--head", HEAD],
    ["--pr", "0", "--head", HEAD], ["--pr", "-1", "--head", HEAD],
    ["--pr", "135", "--head", "a" * 39], ["--pr", "135", "--head", "a" * 41],
    ["--pr", "135", "--head", "g" * 40],
])
def test_invalid_arguments_return_1_without_gh(module: ModuleType, world: World,
                                               capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    assert module.main(argv) == 1
    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    assert len(lines) == 1 and lines[0].startswith("error: ")
    assert printed.err == ""
    assert world.calls == []


def test_help_exits_0(module: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        module.main(["--help"])
    assert error.value.code == 0
    assert "--once" in capsys.readouterr().out
