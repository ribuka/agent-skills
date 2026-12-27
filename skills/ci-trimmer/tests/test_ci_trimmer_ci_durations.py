"""Tests for ci-trimmer's ci_durations.py, with a fake `gh` first on PATH.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "ci_durations.py"

spec = importlib.util.spec_from_file_location("ci_trimmer_ci_durations", SCRIPT)
ci_durations = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_durations)

GIT = shutil.which("git")
CUTOFF = datetime(2026, 1, 1, tzinfo=timezone.utc)

FAKE_GH = '''
import json, os, sys
data = json.load(open(os.environ["FAKE_GH_DATA"], encoding="utf-8"))
args = sys.argv[1:]
if args[:2] == ["repo", "view"]:
    print(json.dumps({"defaultBranchRef": {"name": "main"}}))
elif args[:2] == ["run", "list"]:
    print(json.dumps(data["runs"]))
elif args[:2] == ["run", "view"] and args[2] == "--job":
    log = data["logs"].get(args[3])
    if log is None:
        sys.exit("log not found")
    sys.stdout.write(log)
elif args[:2] == ["run", "view"]:
    print(json.dumps({"jobs": data["jobs"][args[2]]}))
else:
    sys.exit("unexpected: " + " ".join(args))
'''


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _job(job_id: int, name: str, start: datetime, seconds: float,
         conclusion: str = "success") -> dict:
    end = start + timedelta(seconds=seconds)
    return {"databaseId": job_id, "name": name, "conclusion": conclusion,
            "startedAt": _iso(start), "completedAt": _iso(end),
            "steps": [{"name": "Set up job", "number": 1, "conclusion": "success",
                       "startedAt": _iso(start), "completedAt": _iso(start + timedelta(seconds=2))},
                      {"name": "Run tests", "number": 2, "conclusion": "success",
                       "startedAt": _iso(start + timedelta(seconds=2)),
                       "completedAt": _iso(end)}]}


class Fixture:
    """Runs and jobs that the fake gh serves."""

    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.jobs: dict[str, list[dict]] = {}
        self.logs: dict[str, str] = {}

    def add_run(self, run_id: int, created: datetime, e2e: tuple[float, float, float],
                attempt: int = 1, event: str = "pull_request", branch: str = "feature",
                build: float = 30) -> None:
        self.runs.append({"databaseId": run_id, "attempt": attempt, "createdAt": _iso(created),
                          "event": event, "headBranch": branch})
        start = created + timedelta(seconds=10)
        jobs = [_job(run_id * 10, "build", start, build)]
        for index, seconds in enumerate(e2e, 1):
            jobs.append(_job(run_id * 10 + index, f"E2E ({index}/3)", start, seconds))
        jobs.append({"databaseId": run_id * 10 + 9, "name": "deploy", "conclusion": "skipped",
                     "startedAt": _iso(start), "completedAt": _iso(start + timedelta(hours=5)),
                     "steps": []})
        self.jobs[str(run_id)] = jobs

    def add_runs(self, count: int, recent_e2e3: float = 100, previous_e2e3: float = 100,
                 first_id: int = 1000) -> None:
        """Add `count` runs, newest first; the first 20 use recent_e2e3 for E2E (3/3)."""
        newest = CUTOFF + timedelta(days=60)
        for index in range(count):
            slowest = recent_e2e3 if index < ci_durations.K else previous_e2e3
            self.add_run(first_id + count - index, newest - timedelta(hours=index),
                         (50, 60 + index % 3, slowest), branch=f"b{index // 2}")

    def add_summary_jobs(self) -> None:
        """Add to every run a 3-second `E2E` job that starts after its last shard."""
        for run_id, jobs in self.jobs.items():
            last = max(ci_durations.parse_time(job["completedAt"]) for job in jobs
                       if job["name"].startswith("E2E ("))
            jobs.append(_job(int(run_id) * 10 + 8, "E2E", last + timedelta(seconds=5), 3))


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose ci.yml was last changed on origin/main at CUTOFF."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    path = tmp_path / "repo"
    workflows = path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("name: CI\non:\n  pull_request:\n", encoding="utf-8")
    (workflows / "release.yml").write_text("name: Release\non:\n  push:\n", encoding="utf-8")
    env = {**os.environ, "GIT_COMMITTER_DATE": _iso(CUTOFF), "GIT_AUTHOR_DATE": _iso(CUTOFF)}
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "ci"],
                 ["update-ref", "refs/remotes/origin/main", "HEAD"]):
        subprocess.run([GIT, "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=path, env=env, check=True, capture_output=True)
    return path


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fixture:
    """Put a fake gh first on PATH; returns the data it serves (written on each run)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "fake_gh.py"
    script.write_text(FAKE_GH, encoding="utf-8")
    if os.name == "nt":
        (bin_dir / "gh.cmd").write_text(f'@"{sys.executable}" -S "{script}" %*\r\n',
                                        encoding="utf-8")
    else:
        launcher = bin_dir / "gh"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "{script}" "$@"\n',
                            encoding="utf-8")
        launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_DATA", str(tmp_path / "gh-data.json"))
    return Fixture()


def _run(fixture: Fixture, repo: Path, capsys: pytest.CaptureFixture,
         *args: str) -> tuple[int, str, str]:
    Path(os.environ["FAKE_GH_DATA"]).write_text(json.dumps(
        {"runs": fixture.runs, "jobs": fixture.jobs, "logs": fixture.logs}), encoding="utf-8")
    code = ci_durations.main(["--repo", str(repo), *args])
    out, err = capsys.readouterr()
    return code, out, err


def _lines(out: str, prefix: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith(prefix)]


def test_auto_selects_pull_request_workflows_and_prints_the_block(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(3)
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "workflow: CI (.github/workflows/ci.yml)"
    assert lines[1].startswith("window: 3 runs since 2026-01-01T00:00:00Z (workflow-change ")
    assert lines[2] == "wall: min=100 median=100 max=100"
    assert lines[3] == "critical: E2E (3/3) last=3/3"
    assert _lines(out, "job: ")[0] == (
        "job: E2E (3/3)\tmin=100\tmedian=100\tmax=100\tiqr=0\truns=3/3")
    assert not any("deploy" in line for line in lines)
    assert _lines(out, "step: ") == ["step: E2E (3/3)\tSet up job\tmedian=2",
                                     "step: E2E (3/3)\tRun tests\tmedian=98"]
    assert _lines(out, "trend: ") == ["trend: skipped (3 runs since cutoff, need 40)"]
    assert len(_lines(out, "recent: ")) == 3
    assert "Release" not in out


def test_reruns_and_runs_before_the_cutoff_are_excluded(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(2)
    fake_gh.add_run(1, CUTOFF + timedelta(days=90), (50, 50, 900), attempt=2)
    fake_gh.add_run(2, CUTOFF - timedelta(minutes=1), (50, 50, 900))
    code, out, err = _run(fake_gh, repo, capsys, "--workflow", "ci.yml")
    assert code == 0, err
    assert " 2 runs since " in _lines(out, "window: ")[0]
    assert _lines(out, "wall: ") == ["wall: min=100 median=100 max=100"]
    recent_ids = [line.split("\t")[0] for line in _lines(out, "recent: ")]
    assert recent_ids == ["recent: 1002", "recent: 1001"]


def test_since_date_moves_the_cutoff(repo: Path, fake_gh: Fixture,
                                     capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_run(2, CUTOFF - timedelta(days=1), (50, 50, 80))
    code, out, err = _run(fake_gh, repo, capsys, "--since", "2025-12-01")
    assert code == 0, err
    assert _lines(out, "window: ") == [
        "window: 1 runs since 2025-12-01T00:00:00Z (since 2025-12-01)"]


def test_shards_form_one_group(repo: Path, fake_gh: Fixture,
                               capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_run(1, CUTOFF + timedelta(days=1), (50, 70, 100))
    fake_gh.add_run(2, CUTOFF + timedelta(days=2), (50, 60, 80))
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "shards: ") == ["shards: E2E\tjobs=3\tspread_median=40\tspread_max=50"]


def test_job_lines_count_the_runs_each_job_ran_in(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    for run_id in (1, 2, 3):
        fake_gh.add_run(run_id, CUTOFF + timedelta(days=run_id), (50, 60, 100))
    fake_gh.jobs["2"].append(_job(29, "trial", CUTOFF + timedelta(days=2, seconds=10), 500))
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "job: ") == [
        "job: trial\tmin=500\tmedian=500\tmax=500\tiqr=0\truns=1/3",
        "job: E2E (3/3)\tmin=100\tmedian=100\tmax=100\tiqr=0\truns=3/3",
        "job: E2E (2/3)\tmin=60\tmedian=60\tmax=60\tiqr=0\truns=3/3",
        "job: E2E (1/3)\tmin=50\tmedian=50\tmax=50\tiqr=0\truns=3/3",
        "job: build\tmin=30\tmedian=30\tmax=30\tiqr=0\truns=3/3"]
    code, out, err = _run(fake_gh, repo, capsys, "--json")
    assert code == 0, err
    runs = {row["job"]: row["runs"] for row in json.loads(out)["workflows"][0]["jobs"]}
    assert runs == {"trial": 1, "E2E (3/3)": 3, "E2E (2/3)": 3, "E2E (1/3)": 3, "build": 3}


@pytest.mark.parametrize(("seconds", "iqr"), [
    ((100, 110, 130, 170, 200), 60),  # the exclusive method gives 80
    ((100, 101, 102, 103), 2),  # 1.5 rounded; rounding each percentile first gives 1
    ((100, 100, 100, 100), 0),
    ((100,), 0)])
def test_iqr_is_the_same_in_text_and_json(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture,
        seconds: tuple[float, ...], iqr: int) -> None:
    for run_id, slowest in enumerate(seconds, 1):
        fake_gh.add_run(run_id, CUTOFF + timedelta(days=run_id), (50, 60, slowest))
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert f"\tmax={max(seconds)}\tiqr={iqr}\truns=" in _lines(out, "job: E2E (3/3)")[0]
    code, out, err = _run(fake_gh, repo, capsys, "--json")
    assert code == 0, err
    iqrs = {row["job"]: row["iqr"] for row in json.loads(out)["workflows"][0]["jobs"]}
    assert iqrs == {"E2E (3/3)": iqr, "E2E (2/3)": 0, "E2E (1/3)": 0, "build": 0}


def test_one_slow_run_raises_max_but_hardly_moves_the_iqr() -> None:
    usual = [100 + index for index in range(19)]
    fixture = Fixture()
    for run_id, slowest in enumerate([*usual, 400], 1):
        fixture.add_run(run_id, CUTOFF + timedelta(days=run_id), (50, 60, slowest))
    row = ci_durations.summarize(20, _measured(fixture), [])["jobs"][0]
    assert (row["job"], row["runs"]) == ("E2E (3/3)", 20)
    assert row["max"] - row["min"] == 300
    assert 0 < row["iqr"] <= max(usual) - min(usual)


def test_per_pr_counts_pull_request_runs_per_branch(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    for run_id, branch in enumerate(("a", "a", "a", "b", "c", "c"), 1):
        fake_gh.add_run(run_id, CUTOFF + timedelta(hours=run_id), (1, 1, 2), branch=branch)
    fake_gh.add_run(9, CUTOFF + timedelta(hours=9), (1, 1, 2), event="push", branch="main")
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "per-pr: ") == ["per-pr: median=2 runs per pull request branch"]


def test_forty_runs_judge_the_trend(repo: Path, fake_gh: Fixture,
                                    capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(40, recent_e2e3=130, previous_e2e3=100)
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "trend: ") == [
        "trend: recent_median=130 previous_median=100 previous_p75=100 growing=yes"]


def test_summary_job_is_not_critical(repo: Path, fake_gh: Fixture,
                                     capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(3)
    fake_gh.add_summary_jobs()
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "critical: ") == ["critical: E2E (3/3) last=3/3"]
    assert _lines(out, "step: ") == ["step: E2E (3/3)\tSet up job\tmedian=2",
                                     "step: E2E (3/3)\tRun tests\tmedian=98"]
    assert [line.split("\t")[-1] for line in _lines(out, "recent: ")] == [
        "critical=E2E (3/3)"] * 3
    assert _lines(out, "job: E2E\t") == ["job: E2E\tmin=3\tmedian=3\tmax=3\tiqr=0\truns=3/3"]
    assert _lines(out, "wall: ") == ["wall: min=108 median=108 max=108"]


def test_slower_shard_is_growing_despite_a_summary_job(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(40, recent_e2e3=130, previous_e2e3=100)
    fake_gh.add_summary_jobs()
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "trend: ") == [
        "trend: recent_median=130 previous_median=100 previous_p75=100 growing=yes"]


def _measured(fixture: Fixture) -> list[dict]:
    runs = sorted(fixture.runs, key=lambda run: run["createdAt"], reverse=True)
    return [ci_durations.measure_run(run, fixture.jobs[str(run["databaseId"])]) for run in runs]


@pytest.mark.parametrize(("recent", "previous", "growing"),
                         [(100, 100, "no"), (101, 100, "yes"), (90, 100, "no")])
def test_growing_means_above_the_previous_p75(recent: float, previous: float,
                                              growing: str) -> None:
    fixture = Fixture()
    fixture.add_runs(40, recent_e2e3=recent, previous_e2e3=previous)
    runs = _measured(fixture)
    trend = ci_durations.summarize(40, runs[:20], runs[20:])["trend"]
    assert trend["growing"] == growing


def test_thirty_nine_runs_skip_the_trend(repo: Path, fake_gh: Fixture,
                                         capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_runs(39, recent_e2e3=200)
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert _lines(out, "trend: ") == ["trend: skipped (39 runs since cutoff, need 40)"]


def test_pytest_summary_reads_the_last_summary_line(
        repo: Path, fake_gh: Fixture, capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_run(1, CUTOFF + timedelta(days=1), (50, 60, 100))
    fake_gh.add_run(2, CUTOFF + timedelta(days=2), (50, 60, 100))
    fake_gh.add_run(3, CUTOFF + timedelta(days=3), (50, 60, 100))
    fake_gh.logs["13"] = ("E2E (3/3)\tRun tests\t2026-01-02T00:00:00Z collected 12 items\n"
                          "E2E (3/3)\tRun tests\t2026-01-02T00:00:01Z "
                          "\x1b[32m===== 10 passed, 2 skipped, 1 warning in 75.62s (0:01:15) "
                          "=====\x1b[0m\n")
    fake_gh.logs["23"] = "E2E (3/3)\tRun tests\t2026-01-03T00:00:00Z no summary here\n"
    code, out, err = _run(fake_gh, repo, capsys, "--pytest-summary", "E2E (3/3)")
    assert code == 0, err
    assert _lines(out, "pytest: ") == ["pytest: 1\t2026-01-02T00:00:00Z\ttests=12\tseconds=76"]
    assert "warning: skipping run 3" in err


def test_json_matches_the_text(repo: Path, fake_gh: Fixture,
                               capsys: pytest.CaptureFixture) -> None:
    fake_gh.add_run(1, CUTOFF + timedelta(days=1), (50, 70, 100))
    fake_gh.add_run(2, CUTOFF + timedelta(days=2), (50, 60, 80), event="push", branch="main")
    code, text, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    code, out, err = _run(fake_gh, repo, capsys, "--json")
    assert code == 0, err
    blocks = json.loads(out)["workflows"]
    assert text.rstrip("\n").splitlines() == ci_durations.render(blocks[0])
    assert blocks[0]["critical"] == {"job": "E2E (3/3)", "count": 2, "runs": 2}
    assert blocks[0]["shards"] == [{"group": "E2E", "jobs": 3, "spread_median": 40,
                                    "spread_max": 50}]
    assert any(line.startswith("shards: ") for line in text.splitlines())


def test_zero_runs_print_only_the_window(repo: Path, fake_gh: Fixture,
                                         capsys: pytest.CaptureFixture) -> None:
    code, out, err = _run(fake_gh, repo, capsys)
    assert code == 0, err
    assert out.splitlines() == [
        "workflow: CI (.github/workflows/ci.yml)",
        out.splitlines()[1]]
    assert out.splitlines()[1].startswith("window: 0 runs since ")


def test_missing_workflow_file_is_exit_1(repo: Path, fake_gh: Fixture,
                                         capsys: pytest.CaptureFixture) -> None:
    code, out, err = _run(fake_gh, repo, capsys, "--workflow", "nope.yml")
    assert (code, out) == (1, "")
    assert err.startswith("error: workflow file not found")


def test_unparsable_since_is_exit_1(repo: Path, fake_gh: Fixture,
                                    capsys: pytest.CaptureFixture) -> None:
    code, out, err = _run(fake_gh, repo, capsys, "--since", "no-such-ref")
    assert (code, out) == (1, "")
    assert err.startswith("error: cannot parse --since")


def test_missing_gh_is_exit_1(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                              capsys: pytest.CaptureFixture) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    code = ci_durations.main(["--repo", str(repo)])
    out, err = capsys.readouterr()
    assert (code, out) == (1, "")
    assert err == "error: gh not found on PATH\n"


def test_measure_run_skips_skipped_and_untimed_jobs() -> None:
    start = CUTOFF
    jobs = [_job(1, "a", start, 10), _job(2, "b", start + timedelta(seconds=5), 20),
            _job(3, "c", start, 999, conclusion="skipped"),
            {"databaseId": 4, "name": "d", "conclusion": "success",
             "startedAt": _iso(start), "completedAt": "0001-01-01T00:00:00Z"}]
    run = {"databaseId": 7, "createdAt": _iso(start), "event": "push", "headBranch": "main"}
    measured = ci_durations.measure_run(run, jobs)
    assert measured["wall"] == 25
    assert measured["critical"] == "b"
    assert set(measured["jobs"]) == {"a", "b"}


@pytest.mark.parametrize("shard_conclusion", [None, "skipped"])
def test_job_named_like_a_group_is_critical_without_timed_shards(
        shard_conclusion: str | None) -> None:
    jobs = [_job(1, "build", CUTOFF, 30), _job(2, "E2E", CUTOFF, 100)]
    if shard_conclusion is not None:
        jobs.append(_job(3, "E2E (1/3)", CUTOFF, 50, conclusion=shard_conclusion))
    run = {"databaseId": 7, "createdAt": _iso(CUTOFF), "event": "push", "headBranch": "main"}
    assert ci_durations.measure_run(run, jobs)["critical"] == "E2E"


def test_shard_group_and_p75() -> None:
    assert ci_durations.shard_group("E2E (3/6)") == "E2E"
    assert ci_durations.shard_group("E2E") is None
    assert ci_durations.p75([1, 2, 3, 4, 5]) == 4
    assert ci_durations.p75([7]) == 7


def test_steps_with_the_same_name_stay_separate() -> None:
    start = CUTOFF
    job = _job(1, "test", start, 140)
    job["steps"] = [
        {"name": "Run tests", "number": 1, "conclusion": "success", "startedAt": _iso(start),
         "completedAt": _iso(start + timedelta(seconds=120))},
        {"name": "Run tests", "number": 2, "conclusion": "success",
         "startedAt": _iso(start + timedelta(seconds=120)),
         "completedAt": _iso(start + timedelta(seconds=130))}]
    run = {"databaseId": 7, "createdAt": _iso(start), "event": "push", "headBranch": "main"}
    block = ci_durations.summarize(1, [ci_durations.measure_run(run, [job])], [])
    assert [(row["step"], row["median"]) for row in block["steps"]] == [
        ("Run tests", 120), ("Run tests", 10)]
