# Remedies

Remedies that have shortened CI before. Start step 6 from this list; a
remedy outside it is fine when the evidence supports it. Each entry gives
when it works, what to watch, and how to confirm it on CI. The `kind` is
the fingerprint kind of [candidate.md](candidate.md).

## Parallel tests with pytest-xdist (`parallelize`)

- **Works when:** the critical job spends most of its time in one pytest
  step and the tests are independent.
- **Watch:** `-n <k>` should not exceed the runner's vCPUs (2 on standard
  Linux runners for private repositories, 4 for public ones); tests that
  share files, ports, or global state need isolation first; worker startup
  adds seconds.
- **Confirm:** the pytest step's time and the test count before and after
  on CI (`--pytest-summary`).

## Split the job: unit and e2e (`split-job`)

- **Works when:** the critical job runs unit and e2e tests one after the
  other, and each part is long enough to pay for a second job's setup.
- **Watch:** the new critical time is the longer half plus setup; billed
  minutes can rise (each job rounds up to a minute).
- **Confirm:** `wall` median and the new `critical:` line before and after.

## Move non-test work off the critical shard (`move-step`)

- **Works when:** a `step:` of the critical job or shard is not the tests
  (a JS test, a build, an asset check) and could run in its own job.
- **Watch:** artifacts the step produces for later steps; a job that needs
  them must wait (`needs`), which can make it critical again.
- **Confirm:** the critical shard's time and `shards:` spread before and
  after.

## Rebalance shards by duration (`rebalance`)

- **Works when:** a `shards:` line shows a large `spread_median`: one shard
  carries slow files while others finish early.
- **Watch:** balancing by test count does not balance time; use recorded
  durations (e.g. pytest-split with a durations file) and keep the file
  current.
- **Confirm:** `spread_median` and the slowest shard's median before and
  after.

## Fewer heavy subprocesses in tests (`test-cost`)

- **Works when:** `pytest_durations.py` shows a few files or fixtures
  dominating, and they start git, a worker, or another interpreter per test.
- **Watch:** the test must still verify the same behavior; replacing a real
  process with a fake changes what is verified (see the never-filed rule in
  [triage.md](triage.md)). Share one setup per module or session instead.
- **Confirm:** those files' seconds from `pytest_durations.py` locally (as a
  share) and the pytest step's time on CI.

## Smaller fixture data (`test-cost`)

- **Works when:** setup time (`setup=` in `pytest_durations.py`) is a large
  share, from fixtures that build more data than the tests read.
- **Watch:** the same as above; keep the data that the assertions need.
- **Confirm:** the setup share locally and the pytest step's time on CI.

## Print the slowest tests on CI (`measure`)

- **Works when:** the cause cannot be found from CI logs and local
  profiling is off or unrepresentative.
- **Watch:** it saves no time by itself; its benefit is the next run's
  evidence. Add `--durations=20` to the CI pytest command.
- **Confirm:** the next CI logs show the slowest tests.

## Cache dependencies (`cache`)

- **Works when:** a dependency install step (`pip install`, `npm ci`,
  `uv sync`) is a sizable `step:` of the critical job.
- **Watch:** cache restore also takes seconds, and a cache key that never
  changes serves stale dependencies; key it on the lock file.
- **Confirm:** that step's median before and after.
