# Find the cause, triage, and file (steps 5-7)

Steps 5-7 of `SKILL.md`, done only when step 4 found a signal. Step numbers are
those of `SKILL.md`. After step 7, go on to step 8 there.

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

Start from the remedies in [remedies.md](remedies.md) and judge
the candidates with [triage.md](triage.md):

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
- Write the request from [candidate.md](candidate.md) (it holds
  the before values from `ci_durations.py` and says that the acceptance
  measurement runs on CI and is left as a pull request comment), and run
  the refine-issue skill on it with `--no-interview`.
- On each created issue: `gh issue edit <number> --add-label <ISSUE_LABEL>`,
  append the fingerprint marker (`<!-- ci-trimmer fingerprint: ... -->`) to
  its body with `gh issue edit <number> --body-file <file>`, and post the
  record with `gh issue comment <number> --body-file <file>`.
