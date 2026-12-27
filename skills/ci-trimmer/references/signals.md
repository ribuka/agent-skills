# Signals

How to read `ci_durations.py` output, and the three signals of step 4. Any
one signal is enough to continue to step 5; none means the run stops after
reporting the measurement.

## Output lines

| Line | Meaning |
|------|---------|
| `workflow: <name> (<path>)` | One block per workflow; blocks are separated by a blank line. |
| `window: <n> runs since <time> (<basis>)` | First-attempt successful runs created at or after the cutoff: the workflow file's last change on the default branch (`workflow-change <sha>`) or `--since`. With 0 runs the block ends here. |
| `wall: min= median= max=` | Over the recent 20 runs: earliest job start to latest job completion; queue time is not included. This is the whole CI time. |
| `critical: <job> last=<count>/<n>` | The job that completed last in most recent runs: the job that decides the whole CI time. A job that only collects shard results (named exactly `<name>` in a run that also has a `<name> (<i>/<n>)` job that was not skipped and has start and completion times) is left out here, but keeps its `job:` line and counts in `wall:`. |
| `job: <job> min= median= max= iqr= runs=<k>/<n>` | Each job's own time over the recent runs, longest median first; `iqr` is the 75th minus the 25th percentile (0 for a single run); the job ran in `<k>` of the `<n>` recent runs. |
| `step: <job> <step> median=` | The critical job's steps in run order; steps sharing a name stay separate lines. |
| `shards: <group> jobs= spread_median= spread_max=` | Jobs named `<group> (<i>/<n>)`; spread is the longest minus the shortest shard in one run. |
| `trend: ...` | The critical job's median over the recent 20 runs against the previous 20 runs; `growing=yes` when the recent median exceeds the previous 75th percentile. `skipped (...)` when there are fewer than 40 runs. |
| `per-pr: median=<x>` | How many times CI runs per pull request branch; multiplies the value of every second saved. |
| `recent: ...` | The newest 5 runs. |
| `pytest: <run> <time> tests= seconds=` | With `--pytest-summary <job>`: the pytest summary of that job per run, newest first. |

All seconds are whole seconds. Two numbers on the critical job's `job:` line
show how much its time varies without any change:

- `max - min` is the largest difference between two single runs; one slow run
  is enough to raise it. Use it for the near timeout signal.
- `iqr` is the usual variation; one slow run hardly moves it. Use it for the
  minimum saving of [triage.md](triage.md).

A job with `runs=<k>/<n>` where `k < n / 2` is an **occasional job**: it
ran in fewer than half of the recent runs (e.g. a trial on one branch, or a
job behind a path filter). Never read an occasional job as a shard, a
trial of a remedy, or the next job; leave it out of every signal and every
estimate, and report it with its run count.

## 1. Growing

Present when the `trend:` line says `growing=yes`. A skipped trend is not
a signal; the other two signals are still judged.

## 2. Structural imbalance

Present when the shape of the critical path wastes time, whatever the
trend. Look for:

- **Uneven shards:** a `shards:` line whose `spread_median` is large
  against the median of that group's `job:` lines (e.g. a third of it or
  more): the slowest shard decides the time while others idle.
- **Non-test work on the critical job:** a `step:` line of the critical job
  that is not the tests (a build, a JS test, a dependency install) and
  takes a sizable share of the job.
- **Serial test steps:** the critical job runs several test steps one after
  another (e.g. unit then e2e) that could run as separate jobs.
- **Long critical job alone:** the critical job runs far longer than every
  job outside its group. The critical group is the critical job, or its
  whole shard group when it is a `<group> (<i>/<n>)` shard. The next job is
  the job with the longest `job:` median outside the critical group,
  occasional jobs left out (median 0 when there is none). Present when
  `critical median - next median >= critical median / 3`: the whole CI time
  can shrink by up to that difference, which sharding (`shard` in
  [remedies.md](remedies.md)) goes after. For example, a critical `e2e` of
  483 s against a next job of 190 s (difference 293 s, at least 161 s) is
  present; a critical `Test` of 387 s against a next job `E2E (4/6)` of
  386 s (difference 1 s) is not.

## 3. Near timeout

Read the critical job's `timeout-minutes` from the workflow file yourself
(the job's key, or `jobs.<id>.timeout-minutes`; 360 minutes when absent).
Present when `timeout-minutes * 60 - max` of the critical job's `job:` line
is smaller than that line's `max - min`: one more noisy run could hit the
timeout.
