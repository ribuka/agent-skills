---
name: ci-trimmer
description: Measure how long CI takes, and file an implementation-ready GitHub issue only when shortening the job that decides the whole CI time (the critical job) is worth its cost and risk; optionally implements the filed issue through to merge when configured. Meant to run periodically from a scheduler, or on demand; when CI is not getting longer it ends after one gh-based measurement. Use when asked to measure or shorten CI time, e.g. "ci-trimmer", "直近のCIの所要時間をまとめて", "CIが遅くなってきたので短縮案を出して".
disable-model-invocation: false
---

# CI Trimmer

Measure CI the same way every time, decide from the numbers whether the
whole CI time can shrink enough to pay for the change, and file the remedy
as an implementation-ready issue only then. One invocation is one
measurement; schedule it outside this skill.

## Rules

- Steps 1-8 are read-only on the code: never edit, format, or commit files,
  push, or create a branch or pull request (not even to try CI). Their only
  writes are issues (including the fingerprint marker appended to their
  bodies), labels, and issue comments. Code changes happen only in step 9,
  and only when `IMPLEMENT_FILED_ISSUES` is `true`.
- File at most `MAX_ISSUES_PER_RUN` candidates per run. Filing nothing is a
  valid outcome.
- Use no time threshold. Decide by the signals of step 4 and by benefit
  against cost and risk in step 6.
- Every candidate needs evidence (`ci_durations.py` output, CI logs,
  `pytest_durations.py` output) and an estimate of the seconds it saves.

## Inputs

| Argument | Meaning |
|----------|---------|
| (none) | Measure, judge, find the cause, and file (then implement, by configuration). |
| `--workflow <file>` | Workflow file name (e.g. `ci.yml`); repeatable. Default: chosen by `ci_durations.py`. |
| `--since <date\|ref>` | Compare from this date (`YYYY-MM-DD`) or commit instead of the workflow file's last change. |
| `--measure-only` | Report the measurement (step 3) and stop: no judging, cause, or filing. |
| `--dry-run` | Skip filing and implementing (steps 7 and 9); report every candidate as unfiled. |

## Configuration

This skill's `config.conf` holds every setting's default; an optional,
git-ignored `config.local.conf` beside it overrides single keys. Never read
the files yourself; resolve the settings once at the start:

```bash
uv run --no-project ~/.agents/skills/ci-trimmer/scripts/resolve_config.py
```

It prints one `KEY=value` line per setting (`--json` adds each value's
source file). Exit 1 means a file is invalid: report its `error:` line and
stop.

| Key | Meaning |
|-----|---------|
| `ISSUE_LABEL` | Label put on every filed issue; also used to find past ones. |
| `MAX_ISSUES_PER_RUN` | Upper bound on candidates filed in one run. |
| `CONFIRM_BEFORE_PUBLISH` | `true`: ask for approval of each candidate before it is filed. |
| `IMPLEMENT_FILED_ISSUES` | `true`: implement each filed issue through to merge (step 9). |
| `IMPLEMENT_WITH` | How step 9 implements: `new-session` or `orca`. |
| `LOCAL_PROFILING` | `true`: step 5 may run the whole test suite locally; `false`: CI logs only. |

## Workflow

### 1. Fix the scope

The repository must be on GitHub: `git remote` prints a remote and both
`gh auth status` and `gh repo view --json nameWithOwner,defaultBranchRef`
succeed. Otherwise report that and stop; there is no local mode. Resolve
the settings (above), then `git fetch origin <default-branch>`.

### 2. Load what was already decided

Skip with `--measure-only`. List every issue with the label, following
every page; pass the query values as `-f` fields so `gh` encodes them:

```bash
gh api --method GET --paginate "repos/{owner}/{repo}/issues" \
  -f labels=<ISSUE_LABEL> -f state=all -f per_page=100 \
  --jq '.[] | select(.pull_request | not) | {number, title, state, state_reason, body}'
```

Note each issue's fingerprint (the marker in its body, see
[candidate.md](references/candidate.md)) and its summary.

### 3. Measure

```bash
uv run --no-project ~/.agents/skills/ci-trimmer/scripts/ci_durations.py \
  [--workflow <file> ...] [--since <date|ref>]
```

Pass `--workflow` and `--since` through unchanged. The output format, and
how runs, wall, critical, shards, trend, and per-pr are defined, are in
[signals.md](references/signals.md). Exit 1 prints `error:`; report it and
stop. With `--measure-only`, report only the Measurement section of
[report.md](references/report.md) and stop.

### 4. Judge

Look for the three signals in [signals.md](references/signals.md):
growing (`growing=yes`), a structural imbalance, or a near timeout. If none
is present, report the measurement and "no signal" and stop here: run no
tests locally and file nothing.

### 5. Find the cause

Investigate the critical job:

- For a test job, rerun `ci_durations.py` with `--pytest-summary <job>` and
  compare how the test count and the test time grew.
- If `LOCAL_PROFILING` is `true`, create a work directory with a detached
  worktree of the default branch, from the repository's working directory:
  `uv run --no-project ~/.agents/skills/ci-trimmer/scripts/work_dir.py create --ref origin/<default-branch>`.
  It prints `work_dir: <path>` (`<work-dir>`), `checkout: <path>`, and
  `commit: <sha>`; exit 1 (`error:`) leaves nothing behind. In that
  checkout, run the tests as the repository's own rules say (AGENTS.md and
  the docs it names), adding `--durations=0 --durations-min=0`, save the
  output in `<work-dir>`, and sum it:
  `uv run --no-project ~/.agents/skills/ci-trimmer/scripts/pytest_durations.py [--top <n>] <output-file> ...`.
  Keep every temporary file (output, a profiling plugin) in `<work-dir>`.
  Finally, also after an error, remove it:
  `uv run --no-project ~/.agents/skills/ci-trimmer/scripts/work_dir.py remove <work-dir>`
  (exit 0 `removed:`/`absent:`; 1 `failed:` and 2 `refused:` go into the
  report).
- If `LOCAL_PROFILING` is `false`, use only the CI logs (their
  `--durations` lines, if present).
- For a test runner other than pytest, read the runner's own timing report
  and sum it the same way, without a script.
- Local and CI speeds differ: use local numbers only for shares (which file
  takes what part) and CI numbers for every estimate in seconds.

### 6. Triage

Start from the remedies in [remedies.md](references/remedies.md) and judge
the candidates with [triage.md](references/triage.md):

- Drop a candidate that does not shorten the critical job, one whose
  expected saving is below the critical job's recent `max - min`, and one
  whose workflow or tests an open pull request (`gh pr list`) already
  changes.
- A candidate that removes what a test verifies is never filed: report it
  as unfiled because what is verified would change.
- Rate the rest Benefit, Cost, and Risk 1-3 and score
  `benefit * 2 - cost - risk`.
- Drop a candidate whose fingerprint
  (`<kind>:<workflow-file>:<job-group>:<topic>`) matches an open issue or one
  closed as not planned, and one with the same intent as a past issue.

### 7. File

Skip with `--dry-run`: every candidate goes to the report's unfiled
candidates. Otherwise take the top `MAX_ISSUES_PER_RUN` candidates by
score:

- If `CONFIRM_BEFORE_PUBLISH` is `true`, ask for approval per candidate
  with a multiple-choice question; drop the rejected ones.
- `gh label create <ISSUE_LABEL> --description "Found by ci-trimmer" --force`.
- Write the request from [candidate.md](references/candidate.md) (it holds
  the before values from `ci_durations.py` and says that the acceptance
  measurement runs on CI and is left as a pull request comment), and run
  the refine-issue skill on it with `--no-interview`.
- On each created issue: `gh issue edit <number> --add-label <ISSUE_LABEL>`,
  append the fingerprint marker (`<!-- ci-trimmer fingerprint: ... -->`) to
  its body with `gh issue edit <number> --body-file <file>`, and post the
  record with `gh issue comment <number> --body-file <file>`.

### 8. Report

Write the report in your final response with the sections and tables in
[report.md](references/report.md): Measurement, Signals, Cause, Filed
issues, Unfiled candidates. Every list is a table.

If `IMPLEMENT_FILED_ISSUES` is `false`, stop here.

### 9. Implement (only when `IMPLEMENT_FILED_ISSUES` is `true`)

Skip with `--dry-run` or when no issue was filed.

**`new-session` (default):** start the unattended runner of the
implement-review-merge skill, detached, and do not wait for it:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py \
  --agent <claude|codex> --base <default-branch> --branch-prefix ci-trimmer --detach \
  --issues <number> <number> ...
```

`--agent` is the agent running this session. It prints `started: <pid>` and
`summary: <path>`; report the two lines and end. Exit 1 means nothing was
started: report its `error:` line; the issues stay filed.

**`orca`:** select the Orca executable as the orca-cli skill says
(`ORCA_CLI_COMMAND` if set, otherwise `orca`), then:

```bash
<orca> agent launch --agent <claude|codex> --surface terminal --json \
  --prompt "Use the orca-issue-coordinator skill to coordinate GitHub issues #<number> #<number> ... through to merge."
```

When `result.launch.prompt.outcome` is `journaled` or `handed-to-terminal`,
report the handle (`result.launch.outcome.handle`) and the issue numbers
and end. If the launch fails, report its error; the issues stay filed.
