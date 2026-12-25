# Wait for CI

After every push, first wait for check registration on the pushed full SHA:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/wait_ci_registration.py --pr <pr-number> --head <full-sha>
```

The script checks every 5 seconds, bounded by this skill's
`CI_REGISTRATION_TIMEOUT_SECONDS` setting.
Exit `0` (`ci-registration: registered <sha>`) allows the watcher below.
Exit `2` (`ci-registration: timeout after <seconds>s (head <sha>)`) means
report `monitor-error: no checks reported on <sha> after <seconds>s`.
Exit `1` (`error: <reason>`: invalid arguments or settings, or a `gh`
failure) means report `monitor-error: <reason>`.
In worker mode report the blocker to the Coordinator; in Standalone mode stop
and ask how to proceed as **Asking the user** in
[standalone.md](standalone.md) says. Only this script may poll registration;
never build an agent-side polling loop.
Apply the same procedure in Standalone mode. In Orchestration worker /
Merge preparation, confirm CI completion (success or failure) on the synced
head before `worker_done`; never hand off with `CI pending`. In
Orchestration worker / Implementation, confirm CI completion (success or
failure) on the PR's final head before `worker_done`, after step 8 synced
it with `main`, and report that head (full SHA) with its CI result. A monitor-error
is a blocker in both phases.

After registration, use GitHub CLI's built-in watcher:

```bash
gh pr checks <pr> --watch --interval 10
```

Add `--required` only when the task requires checking required checks alone.
Add `--fail-fast` when a failed check should end the wait immediately.
Never pipe to an external `jq` or build a custom CI polling loop. If JSON
inspection is needed, use `gh ... --json ... --jq ...`; `--jq` is built into
`gh` and does not require the standalone executable.

## Own the watcher until it exits

1. Before starting, set an overall deadline (default: 30 minutes) with the
   execution tool's hard timeout. If the tool cannot enforce a hard timeout,
   record the deadline and terminate its process/session when it expires.
   Do not start a detached process whose result or termination cannot be
   collected. A short tool yield that returns a session ID only backgrounds
   the command; it does not enforce the overall deadline.
2. Run the watcher in the background and wait for it as `SKILL.md`'s
   **Background waits** says. Keep the returned session/task ID.
   Do not start duplicate watchers. Report completion or failure as soon as
   it is collected, within a minute of the process ending. Do not end the
   workflow or proceed to merge while the watcher is running; ending the
   turn to wait for the notification does not end the workflow.
3. On timeout, terminate the watcher and report
   `monitor-error: CI watch timed out after <duration>`. On a GitHub/API,
   authentication, missing executable, or other monitoring error, stop and
   report `monitor-error: <reason>` with the exit status and short stderr.
   Do not silently restart or interpret these failures as pending CI.
   In worker mode, report the blocker to the Coordinator; in Standalone mode,
   ask how to proceed as **Asking the user** in
   [standalone.md](standalone.md) says.

## Interpret the result and verify the current head

- Exit `0`: the selected checks completed successfully. Inspect the check
  summary; skipped checks are not evidence that an expected test ran.
- A failed/cancelled check blocks merging. Read only the relevant failed
  output with `gh run view <run-id> --log-failed`.
- Exit `8` from a one-shot `gh pr checks <pr>` means checks are pending,
  not that monitoring failed. Start the bounded watcher above. An unexpected
  watcher exit leaves CI unverified; report it instead of merging.
- Other non-zero exits require inspecting the short output to distinguish
  failed checks from a monitoring error. No checks reported is not proof
  of success; verify expected workflows have started on the pushed head.
- If checks are pending, wait again with a new explicit deadline. If the
  head changed, repeat verification for that head. Never merge on an empty
  check set, an error, a timeout, or an unverified result.
- The check immediately before merging is the merge command in step 10 of
  [standalone.md](standalone.md); do not add a separate one here.

GitHub CLI documents watch options and pending exit code `8` in the
[official command reference](https://cli.github.com/manual/gh_pr_checks).
