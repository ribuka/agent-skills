#!/usr/bin/env python3
"""Measure how long a repository's GitHub Actions workflows take.

    ci_durations.py [--repo <path>] [--workflow <file> ...] [--since <date|ref>]
                    [--pytest-summary <job-name>] [--json]

Workflows: each `--workflow <file>` under `<repo>/.github/workflows/`, or
else every `*.yml` / `*.yaml` there whose text holds the word `pull_request`.

Runs: `gh run list --workflow <file> --status success --limit 200`, keeping
only first attempts (`attempt` 1) created at or after the cutoff. The cutoff
is the committer date of the last first-parent commit on
`origin/<default-branch>` that changed the workflow file, or `--since`: a
`YYYY-MM-DD` date (00:00 UTC) or the committer date of a ref. Newest first,
the first K runs are "recent" and the next K "previous" (K = 20).

Per run, over jobs with `startedAt` and `completedAt` that were not skipped:
wall is the earliest start to the latest completion (queue time excluded),
and the critical job is the one that completed last, leaving out summary
jobs: a job named exactly `<name>` in a run with a timed `<name> (<i>/<n>)`
job only collects the shards' results. The workflow's `critical` is the job
critical in most recent runs. Shards are jobs whose names match after
dropping a trailing ` (<i>/<n>)`; spread is the longest minus the shortest
shard in one run. Trend compares the critical job's
median in the recent runs with the previous runs' 75th percentile
(inclusive method); it is skipped below 2K runs since the cutoff. Per-pr is
the median number of recent `pull_request` runs per head branch.

Output (exit 0), whole seconds, one block per workflow, blocks separated by
one blank line (a block with 0 runs has only its first two lines):

    workflow: <name> (<path>)
    window: <n> runs since <ISO time> (<workflow-change <short-sha> | since <value>>)
    wall: min=<s> median=<s> max=<s>
    critical: <job> last=<count>/<n>
    job: <job>	min=<s>	median=<s>	max=<s>	iqr=<s>	runs=<k>/<n>
    step: <job>	<step>	median=<s>
    shards: <group>	jobs=<k>	spread_median=<s>	spread_max=<s>
    trend: recent_median=<s> previous_median=<s> previous_p75=<s> growing=<yes|no>
    per-pr: median=<x> runs per pull request branch
    recent: <run-id>	<createdAt>	<event>	<headBranch>	wall=<s>	critical=<job>
    pytest: <run-id>	<createdAt>	tests=<n>	seconds=<s>

`job:` lines give in `iqr` the 75th minus the 25th percentile of the job's
time (inclusive method; 0 for a single run), and in `runs` the number of
recent runs where the job was timed (`<k>`) out of the recent runs (`<n>`, as
in `critical:`). `step:` lines are the critical job's steps in run order
(steps of the same name stay separate lines); `shards:` only for shard groups;
`recent:` the newest 5 runs; `pytest:` only with `--pytest-summary`, one per
recent and previous run whose job of that name logged a pytest summary line
(`<n> passed ... in <s>s`). Too few runs print
`trend: skipped (<n> runs since cutoff, need 40)`. `--json` prints the same
content as JSON. Exit 1 with `error: <reason>` on stderr when nothing could be
measured (gh or git missing, not a GitHub repository, a missing `--workflow`
file, an unparsable `--since`, a gh failure).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

K = 20
RECENT_SHOWN = 5
RUN_LIST_LIMIT = 200
TIMEOUT_SECONDS = 120
SHARD_SUFFIX = re.compile(r"^(.*) \(\d+/\d+\)$")
PULL_REQUEST_WORD = re.compile(r"\bpull_request\b")
WORKFLOW_NAME = re.compile(r"^name:\s*(.+?)\s*$", re.MULTILINE)
DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PYTEST_SUMMARY = re.compile(r"(\d+ [a-z]+(?:, \d+ [a-z]+)*) in (\d+(?:\.\d+)?)s\b")
COUNTED_OUTCOMES = ("passed", "failed", "skipped", "xfailed", "xpassed", "error", "errors")


class MeasureError(Exception):
    """Nothing could be measured."""


def _which(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise MeasureError(f"{name} not found on PATH")
    return path


def _last_line(completed: subprocess.CompletedProcess, tool: str) -> str:
    lines = (completed.stderr or completed.stdout or "").strip().splitlines()
    return lines[-1] if lines else f"{tool} exited with code {completed.returncode}"


def run_gh(gh: str, args: list[str], cwd: Path) -> str:
    """Run gh in the repository and return its stdout; every gh call goes through here."""
    try:
        completed = subprocess.run([gh, *args], cwd=cwd, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", check=False,
                                   timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MeasureError(f"gh {' '.join(args[:2])} failed: {error}") from None
    if completed.returncode != 0:
        raise MeasureError(f"gh {' '.join(args[:2])} failed: {_last_line(completed, 'gh')}")
    return completed.stdout


def _git(git: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([git, *args], cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False,
                              timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MeasureError(f"git {args[0]} failed: {error}") from None


def parse_time(value: str | None) -> datetime | None:
    """Parse a GitHub timestamp; None for a missing or zero (0001-01-01) one."""
    if not value or value.startswith("0001-"):
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timed(item: dict) -> tuple[datetime, datetime] | None:
    """Return (start, end) of a job or step that ran, or None."""
    if item.get("conclusion") == "skipped":
        return None
    start, end = parse_time(item.get("startedAt")), parse_time(item.get("completedAt"))
    if start is None or end is None:
        return None
    return start, end


def measure_run(run: dict, jobs: list[dict]) -> dict:
    """Return one run's wall, critical job, and per-job and per-step seconds."""
    timed = [(job, span) for job in jobs if (span := _timed(job)) is not None]
    result = {"id": run["databaseId"], "createdAt": run["createdAt"], "event": run["event"],
              "headBranch": run["headBranch"], "wall": None, "critical": None,
              "jobs": {}, "steps": {}, "job_ids": {}}
    if not timed:
        return result
    result["wall"] = (max(end for _job, (_s, end) in timed)
                      - min(start for _job, (start, _e) in timed)).total_seconds()
    # A job named like a shard group only collects the shards' results. Never empty:
    # the job with the longest name cannot be another job's group.
    groups = {shard_group(job["name"]) for job, _span in timed}
    candidates = [item for item in timed if item[0]["name"] not in groups]
    result["critical"] = max(candidates, key=lambda item: item[1][1])[0]["name"]
    for job, (start, end) in timed:
        result["jobs"][job["name"]] = (end - start).total_seconds()
        result["job_ids"][job["name"]] = job.get("databaseId")
        steps = {}
        for step in sorted(job.get("steps") or [], key=lambda s: s.get("number", 0)):
            span = _timed(step)
            if span is not None:
                # Step names need not be unique within a job: key by (number, name).
                steps[(step.get("number", 0), step["name"])] = (span[1] - span[0]).total_seconds()
        result["steps"][job["name"]] = steps
    return result


def shard_group(name: str) -> str | None:
    """Return the shard group of a job name like `E2E (3/6)`, or None."""
    match = SHARD_SUFFIX.match(name)
    return match.group(1) if match else None


def p75(values: list[float]) -> float:
    """75th percentile, inclusive method (a single value is its own percentile)."""
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=4, method="inclusive")[2]


def iqr(values: list[float]) -> float:
    """75th minus 25th percentile, inclusive method (0 for a single value)."""
    if len(values) == 1:
        return 0
    first, _, third = statistics.quantiles(values, n=4, method="inclusive")
    return third - first


def _whole(value: float) -> int:
    return int(round(value))


def _number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 1)


def _critical(recent: list[dict]) -> dict | None:
    counts: dict[str, int] = {}
    for run in recent:
        if run["critical"] is not None:
            counts[run["critical"]] = counts.get(run["critical"], 0) + 1
    if not counts:
        return None

    def rank(name: str) -> tuple:
        durations = [run["jobs"][name] for run in recent if name in run["jobs"]]
        return (-counts[name], -statistics.median(durations), name)

    job = min(counts, key=rank)
    return {"job": job, "count": counts[job], "runs": len(recent)}


def _job_stats(recent: list[dict]) -> list[dict]:
    durations: dict[str, list[float]] = {}
    for run in recent:
        for name, seconds in run["jobs"].items():
            durations.setdefault(name, []).append(seconds)
    rows = [{"job": name, "min": _whole(min(values)), "median": _whole(statistics.median(values)),
             "max": _whole(max(values)), "iqr": _whole(iqr(values)), "runs": len(values)}
            for name, values in durations.items()]
    return sorted(rows, key=lambda row: (-row["median"], row["job"]))


def _step_stats(recent: list[dict], job: str) -> list[dict]:
    durations: dict[tuple[int, str], list[float]] = {}
    for run in recent:
        for key, seconds in run["steps"].get(job, {}).items():
            durations.setdefault(key, []).append(seconds)
    return [{"job": job, "number": number, "step": name,
             "median": _whole(statistics.median(values))}
            for (number, name), values in sorted(durations.items())]


def _shard_stats(recent: list[dict]) -> list[dict]:
    names: dict[str, set[str]] = {}
    spreads: dict[str, list[float]] = {}
    for run in recent:
        per_group: dict[str, list[float]] = {}
        for name, seconds in run["jobs"].items():
            group = shard_group(name)
            if group is not None:
                names.setdefault(group, set()).add(name)
                per_group.setdefault(group, []).append(seconds)
        for group, values in per_group.items():
            spreads.setdefault(group, []).append(max(values) - min(values))
    return [{"group": group, "jobs": len(names[group]),
             "spread_median": _whole(statistics.median(spreads[group])),
             "spread_max": _whole(max(spreads[group]))} for group in sorted(names)]


def _trend(total: int, recent: list[dict], previous: list[dict], job: str | None) -> dict:
    if total < 2 * K:
        return {"skipped": f"{total} runs since cutoff, need {2 * K}"}
    recent_values = [run["jobs"][job] for run in recent if job and job in run["jobs"]]
    previous_values = [run["jobs"][job] for run in previous if job and job in run["jobs"]]
    if not recent_values or not previous_values:
        return {"skipped": f"{job} did not run in both the recent and the previous runs"}
    recent_median = statistics.median(recent_values)
    previous_p75 = p75(previous_values)
    return {"recent_median": _whole(recent_median),
            "previous_median": _whole(statistics.median(previous_values)),
            "previous_p75": _whole(previous_p75),
            "growing": "yes" if recent_median > previous_p75 else "no"}


def _per_pr(recent: list[dict]) -> int | float:
    counts: dict[str, int] = {}
    for run in recent:
        if run["event"] == "pull_request":
            counts[run["headBranch"]] = counts.get(run["headBranch"], 0) + 1
    return _number(statistics.median(counts.values())) if counts else 0


def summarize(total: int, recent: list[dict], previous: list[dict]) -> dict:
    """Return the measured fields of one workflow from its measured runs (newest first)."""
    walls = [run["wall"] for run in recent if run["wall"] is not None]
    critical = _critical(recent)
    job = critical["job"] if critical else None
    return {
        "wall": ({"min": _whole(min(walls)), "median": _whole(statistics.median(walls)),
                  "max": _whole(max(walls))} if walls else None),
        "critical": critical,
        "jobs": _job_stats(recent),
        "steps": _step_stats(recent, job) if job else [],
        "shards": _shard_stats(recent),
        "trend": _trend(total, recent, previous, job),
        "per_pr": _per_pr(recent),
        "recent": [{"id": run["id"], "createdAt": run["createdAt"], "event": run["event"],
                    "headBranch": run["headBranch"],
                    "wall": None if run["wall"] is None else _whole(run["wall"]),
                    "critical": run["critical"]} for run in recent[:RECENT_SHOWN]],
    }


def pytest_summary(log: str) -> tuple[int, float] | None:
    """Return (tests, seconds) from the last pytest summary line of a log, or None."""
    found = None
    for line in log.splitlines():
        for match in PYTEST_SUMMARY.finditer(ANSI_ESCAPE.sub("", line)):
            counts = {}
            for part in match.group(1).split(", "):
                number, outcome = part.split(" ", 1)
                counts[outcome] = int(number)
            if any(key in counts for key in ("passed", "failed", "error", "errors")):
                found = (sum(counts.get(key, 0) for key in COUNTED_OUTCOMES),
                         float(match.group(2)))
    return found


def render(block: dict) -> list[str]:
    """Return the text lines of one workflow block."""
    window = block["window"]
    lines = [f"workflow: {block['name']} ({block['path']})",
             f"window: {window['runs']} runs since {window['since']} ({window['basis']})"]
    if window["runs"] == 0:
        return lines
    if block["wall"]:
        wall = block["wall"]
        lines.append(f"wall: min={wall['min']} median={wall['median']} max={wall['max']}")
    if block["critical"]:
        critical = block["critical"]
        lines.append(f"critical: {critical['job']} last={critical['count']}/{critical['runs']}")
    # A block with jobs always has a critical job; its `runs` is the number of recent runs.
    lines += [f"job: {row['job']}\tmin={row['min']}\tmedian={row['median']}\tmax={row['max']}"
              f"\tiqr={row['iqr']}\truns={row['runs']}/{block['critical']['runs']}"
              for row in block["jobs"]]
    lines += [f"step: {row['job']}\t{row['step']}\tmedian={row['median']}"
              for row in block["steps"]]
    lines += [f"shards: {row['group']}\tjobs={row['jobs']}\tspread_median={row['spread_median']}"
              f"\tspread_max={row['spread_max']}" for row in block["shards"]]
    trend = block["trend"]
    if "skipped" in trend:
        lines.append(f"trend: skipped ({trend['skipped']})")
    else:
        lines.append(f"trend: recent_median={trend['recent_median']} "
                     f"previous_median={trend['previous_median']} "
                     f"previous_p75={trend['previous_p75']} growing={trend['growing']}")
    lines.append(f"per-pr: median={block['per_pr']} runs per pull request branch")
    lines += [f"recent: {row['id']}\t{row['createdAt']}\t{row['event']}\t{row['headBranch']}"
              f"\twall={row['wall']}\tcritical={row['critical']}" for row in block["recent"]]
    if "pytest" in block:
        lines += [f"pytest: {row['id']}\t{row['createdAt']}\ttests={row['tests']}"
                  f"\tseconds={row['seconds']}" for row in block["pytest"]]
    return lines


class Measurer:
    """Collects runs and jobs through gh and git for one repository."""

    def __init__(self, repo: Path, gh: str, git: str) -> None:
        self.repo, self.gh, self.git = repo, gh, git
        data = json.loads(run_gh(gh, ["repo", "view", "--json", "defaultBranchRef"], repo))
        self.default_branch = (data.get("defaultBranchRef") or {}).get("name")
        if not self.default_branch:
            raise MeasureError("gh repo view did not return a default branch")

    def workflows(self, names: list[str]) -> list[Path]:
        directory = self.repo / ".github" / "workflows"
        if names:
            paths = [directory / name for name in names]
            for path in paths:
                if not path.is_file():
                    raise MeasureError(f"workflow file not found: {path}")
            return paths
        paths = sorted(p for p in directory.glob("*") if p.suffix in (".yml", ".yaml")
                       and PULL_REQUEST_WORD.search(p.read_text(encoding="utf-8",
                                                                errors="replace")))
        if not paths:
            raise MeasureError(f"no workflow in {directory} mentions pull_request; "
                               "pass --workflow")
        return paths

    def cutoff(self, path: Path, since: str | None) -> tuple[datetime, str]:
        """Return (cutoff time, basis text) for one workflow file."""
        if since is not None:
            if DATE_ONLY.match(since):
                try:
                    moment = datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                except ValueError:
                    raise MeasureError(f"cannot parse --since {since!r}") from None
            else:
                shown = _git(self.git, ["show", "-s", "--format=%cI", f"{since}^{{commit}}"],
                             self.repo)
                if shown.returncode != 0 or not shown.stdout.strip():
                    raise MeasureError(f"cannot parse --since {since!r} as a date or a commit")
                moment = parse_time(shown.stdout.strip().splitlines()[-1])
            return moment, f"since {since}"
        relative = path.relative_to(self.repo).as_posix()
        logged = _git(self.git, ["log", "-1", "--first-parent", "--format=%H%x09%cI",
                                 f"origin/{self.default_branch}", "--", relative], self.repo)
        if logged.returncode != 0 or not logged.stdout.strip():
            raise MeasureError(f"no commit on origin/{self.default_branch} changed {relative}; "
                               "fetch it or pass --since")
        sha, _tab, date = logged.stdout.strip().partition("\t")
        return parse_time(date), f"workflow-change {sha[:7]}"

    def jobs(self, run_ids: list[int]) -> dict[int, list[dict]]:
        def fetch(run_id: int) -> list[dict]:
            out = run_gh(self.gh, ["run", "view", str(run_id), "--json", "jobs"], self.repo)
            return json.loads(out).get("jobs") or []

        with ThreadPoolExecutor(max_workers=8) as pool:
            return dict(zip(run_ids, pool.map(fetch, run_ids)))

    def pytest_rows(self, runs: list[dict], job: str) -> list[dict]:
        def fetch(run: dict) -> dict | None:
            job_id = run["job_ids"].get(job)
            if job_id is None:
                return None
            try:
                log = run_gh(self.gh, ["run", "view", "--job", str(job_id), "--log"], self.repo)
            except MeasureError as error:
                print(f"warning: skipping run {run['id']}: {error}", file=sys.stderr)
                return None
            summary = pytest_summary(log)
            if summary is None:
                return None
            return {"id": run["id"], "createdAt": run["createdAt"],
                    "tests": summary[0], "seconds": _whole(summary[1])}

        with ThreadPoolExecutor(max_workers=8) as pool:
            return [row for row in pool.map(fetch, runs) if row is not None]

    def measure(self, path: Path, since: str | None, pytest_job: str | None) -> dict:
        moment, basis = self.cutoff(path, since)
        text = path.read_text(encoding="utf-8", errors="replace")
        name_match = WORKFLOW_NAME.search(text)
        name = name_match.group(1).strip("'\"") if name_match else path.name
        listed = json.loads(run_gh(self.gh, [
            "run", "list", "--workflow", path.name, "--status", "success",
            "--limit", str(RUN_LIST_LIMIT),
            "--json", "databaseId,attempt,createdAt,event,headBranch"], self.repo))
        runs = [run for run in listed if run.get("attempt") == 1
                and (created := parse_time(run.get("createdAt"))) is not None
                and created >= moment]
        runs.sort(key=lambda run: parse_time(run["createdAt"]), reverse=True)
        block = {"name": name, "path": path.relative_to(self.repo).as_posix(),
                 "window": {"runs": len(runs), "since": _iso(moment), "basis": basis}}
        if not runs:
            return block
        wanted = runs[:K]
        if len(runs) >= 2 * K or pytest_job is not None:
            wanted = runs[:2 * K]
        jobs = self.jobs([run["databaseId"] for run in wanted])
        measured = [measure_run(run, jobs[run["databaseId"]]) for run in wanted]
        recent, previous = measured[:K], measured[K:]
        block.update(summarize(len(runs), recent, previous))
        if pytest_job is not None:
            block["pytest"] = self.pytest_rows(measured, pytest_job)
        return block


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="repository path (default: .)")
    parser.add_argument("--workflow", action="append", default=[],
                        help="workflow file name under .github/workflows (repeatable)")
    parser.add_argument("--since", help="cutoff date (YYYY-MM-DD) or ref")
    parser.add_argument("--pytest-summary", metavar="JOB",
                        help="read the pytest summary line from this job's logs")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    try:
        gh, git = _which("gh"), _which("git")
        top = _git(git, ["rev-parse", "--show-toplevel"], Path(args.repo))
        if top.returncode != 0:
            raise MeasureError(f"not a git repository: {_last_line(top, 'git')}")
        measurer = Measurer(Path(top.stdout.strip()), gh, git)
        blocks = [measurer.measure(path, args.since, args.pytest_summary)
                  for path in measurer.workflows(args.workflow)]
    except MeasureError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"error: unexpected gh or git output: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"workflows": blocks}, ensure_ascii=False, indent=2))
    else:
        print("\n\n".join("\n".join(render(block)) for block in blocks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
