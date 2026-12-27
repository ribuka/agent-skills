# Report

The report that ends every run (step 8, or earlier when the run stops at
step 3 or 4). Write it in Markdown, in the language you answer the user in,
with the sections below in this order.

- Put every list of items in a table, one row per item, never as a run of
  bullets; keep each cell to one line.
- A section with nothing to report keeps its heading and says "None" in
  one line. With `--measure-only` the report is the Measurement section
  only; when step 4 finds no signal, it is Measurement and Signals.
- Open with one or two sentences: which workflows were measured, whether a
  signal was found, how many candidates were filed, and the mode
  (`--measure-only`, `--dry-run`).

## Measurement

One subsection per workflow, from the `ci_durations.py` output:

```markdown
### <workflow name> (<path>)

| Item | Value |
|------|-------|
| Window | <n> runs since <time> (<basis>) |
| Wall | min <s> / median <s> / max <s> |
| Critical | <job> (<count>/<n> runs) |
| Trend | recent median <s>, previous median <s>, previous p75 <s>, growing <yes/no>, or skipped (<reason>) |
| Per pull request | <x> runs |

| Job | Min | Median | Max | IQR | Runs |
|-----|-----|--------|-----|-----|------|
| <job> | <s> | <s> | <s> | <s> | <k>/<n> |

| Shard group | Jobs | Spread median | Spread max |
|-------------|------|---------------|------------|
| <group> | <k> | <s> | <s> |

| Run | Created | Event | Branch | Wall | Critical |
|-----|---------|-------|--------|------|----------|
| <run-id> | <time> | <event> | <branch> | <s> | <job> |
```

Leave out the shard table when there are no shard groups.

## Signals

| Signal | Present | Evidence |
|--------|---------|----------|
| Growing | yes / no / skipped | the `trend:` line |
| Structural imbalance | yes / no | the `job:`, `shards:`, or `step:` lines |
| Near timeout | yes / no | `timeout-minutes`, the critical job's max and `max - min` |

## Cause

| Finding | Evidence | Source |
|---------|----------|--------|
| <what takes the time> | <numbers> | CI log / `--pytest-summary` / `pytest_durations.py` (local, share only) |

Add the `work_dir.py remove` line here when it was not `removed:` or
`absent:`.

## Filed issues

| # | Issue | Title | Saving | Score | B / C / R |
|---|-------|-------|--------|-------|-----------|
| 1 | <URL> | <title> | <s> s (<percent>%) | <score> | <benefit> / <cost> / <risk> |

## Unfiled candidates

Every candidate that was dropped or not filed, highest score first:

| # | Title | Fingerprint | Saving | Score | Why not filed |
|---|-------|-------------|--------|-------|---------------|
| 1 | <title> | `<fingerprint>` | <s> s | <score or -> | <reason> |

Why not filed is one of: does not shorten the critical job, below the
minimum saving (<s> s; IQR <s> s), open pull request #<number>, matches
issue #<number>, what is verified would change, beyond `MAX_ISSUES_PER_RUN`,
rejected at confirmation, refine-issue did not file it (<its reason>), or
`--dry-run`.

## Implementation

Only when step 9 ran: the `started:` and `summary:` lines, or the Orca
handle and issue numbers, or the error.
