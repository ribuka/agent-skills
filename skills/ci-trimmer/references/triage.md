# Triage

How step 6 turns remedy ideas into scored candidates. A candidate is one
change that can be implemented and measured in one pull request.

## Estimating the saving

Every candidate states the seconds it removes from the whole CI time
(`wall` median), from CI numbers, never local ones (local machines run
1.5-2x faster or slower than CI runners; use local numbers only for shares).

- The whole CI time shrinks only down to the **new** critical job. If the
  critical job is 300 s and the next longest job is 260 s, removing 100 s
  from the critical job saves 40 s, not 100 s. Shortening a job that is
  not critical saves nothing.
- Splitting work across jobs or shards saves the difference between the
  old critical time and the longest of the new jobs, including each new
  job's setup (checkout, toolchain, dependency install: read them from the
  `step:` lines).
- GitHub bills each job rounded up to whole minutes, so splitting one job
  into several can raise the billed minutes even when the wall time drops.
  State the billed-minute change next to the saving.

## Minimum saving

The minimum saving is the larger of `iqr` on the critical job's `job:` line
and 30 s. A smaller saving is lost in the usual run-to-run variation, or is
not worth a change.

When the expected saving is a range, compare its lower end.

## Drop

Drop a candidate, and say why in the report, when:

- it does not shorten the critical job (the whole CI time stays the same);
- its expected saving is below the minimum saving (one equal to it stays);
- an open pull request already changes the same workflow or tests;
- its fingerprint matches an open issue, or a closed one with
  `state_reason` `not_planned`, or it has the same intent as a past issue
  under another fingerprint.

A candidate that removes or weakens what a test verifies (deleting tests,
loosening assertions, skipping cases) is not dropped silently and never
filed: report it as unfiled with the reason "what is verified would
change"; the user decides.

## Rating

Rate each remaining candidate 1-3 on three axes.

| Axis | 1 | 2 | 3 |
|------|---|---|---|
| Benefit | saves under 10% of the `wall` median | 10-30% | over 30% |
| Cost | a one-line workflow or config change | a few files, or new jobs | test code changes across many files |
| Risk | no change to what runs or how | tests run differently (parallel, another job) but the same tests | tests or fixtures change; flakiness or ordering bugs possible |

Raise Benefit by one (at most 3) when `per-pr` is 3 or more, or when the
change also shortens the local test run noticeably; say which in the
reason.

## Score

`score = benefit * 2 - cost - risk`. Candidates are filed highest score
first; ties go to the larger saving in seconds.
