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
- Judge the signals of step 4 without any fixed number of seconds. In step 6,
  drop a candidate that saves less than the minimum saving of
  [triage.md](references/triage.md), and decide on the rest by benefit
  against cost and risk.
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
source file). When `IMPLEMENT_FILED_ISSUES` is `true`, one more line,
`IMPLEMENT_GUIDE=<absolute path>`, names the file that step 9 follows; it is
not a setting, and `--json` leaves it out. Exit 1 means a file is invalid: report
its `error:` line and stop.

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

### 5-7. Find the cause, triage, and file (only with a signal)

Only when step 4 found at least one signal, read
[cause-and-filing.md](references/cause-and-filing.md), do its steps 5, 6, and 7,
then go on to step 8. Those steps use [remedies.md](references/remedies.md),
[triage.md](references/triage.md), and [candidate.md](references/candidate.md).
Read any of these files again if its content is lost from the conversation (e.g.
by compaction). If `cause-and-filing.md` cannot be read, file nothing, and
report the measurement and the error.

### 8. Report

Write the report in your final response with the sections and tables in
[report.md](references/report.md): Measurement, Signals, Cause, Filed
issues, Unfiled candidates. Every list is a table.

If `IMPLEMENT_FILED_ISSUES` is `false`, stop here.

### 9. Implement (only when `IMPLEMENT_FILED_ISSUES` is `true`)

Skip with `--dry-run` or when no issue was filed.

Also skip it when the user asked for this run not to implement (e.g. to stop at
filing, "起票まで"), even when `IMPLEMENT_GUIDE` was printed.

Read the file `IMPLEMENT_GUIDE` names (printed with the settings) and follow it:
[implement-new-session.md](references/implement-new-session.md) or
[implement-orca.md](references/implement-orca.md), by `IMPLEMENT_WITH`; do not
read the other one. Read it again if its content is lost from the conversation
(e.g. by compaction). If it cannot be read, start nothing, and report the error
and that the issues stay filed.
