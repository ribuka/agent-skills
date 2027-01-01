# Wait for CI

After every push, wait for CI on the pushed full SHA:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/wait_ci.py --pr <pr-number> --head <full-sha>
```

It checks every 10 seconds, through the REST API only. The head and its first
check have `CI_REGISTRATION_TIMEOUT_SECONDS` to appear; the whole run,
including that, ends after `CI_TIMEOUT_SECONDS` (see **Settings** in
`SKILL.md`). It waits for every check to finish, also after one failed.

With `--once`, it judges the checks as they are now and never waits.

Apply the same procedure in Standalone mode. In Orchestration worker /
Merge preparation, confirm CI completion (success or failure) on the synced
head before `worker_done`; never hand off with `CI pending`. In
Orchestration worker / Implementation, confirm CI completion (success or
failure) on the PR's final head before `worker_done`, after step 8 synced
it with `main`, and report that head (full SHA) with its CI result. A monitor-error
is a blocker in both phases.

## Own the process until it exits

1. Run it in the background and wait for it as `SKILL.md`'s **Background
   waits** says, with a tool timeout a few minutes longer than
   `CI_TIMEOUT_SECONDS`: the script ends by itself at its deadline, and the
   tool's timeout stops it only when a `gh` call hangs. Keep the returned
   session/task ID. A short tool yield that returns a session ID only
   backgrounds the command; it does not enforce the deadline. Do not start a
   detached process whose result or termination cannot be collected.
2. Do not start it twice for the same head. Report completion or failure as
   soon as it is collected, within a minute of the process ending. Do not end
   the workflow or proceed to merge while it is running; ending the turn to
   wait for the notification does not end the workflow.

## Exit codes

| Exit | Output | What to do |
|---|---|---|
| `0` | `ci: passed <sha> (<n> checks)` | Every check succeeded. Skipped checks count as succeeded, but are not evidence that an expected test ran. |
| `1` | `error: <reason>` | Invalid arguments or settings, or `gh` is missing or failed (three times in a row; with `--once`, once). Report `monitor-error: <reason>`. |
| `2` | `ci: timeout after <seconds>s: ...` | Report `monitor-error:` with that line. Not with `--once`. |
| `3` | `ci: failed <sha> (<k> of <n> checks)`, then one line `failed: <name> (<result>) <url>` for each failed check | Blocks merging. Read only the relevant failed output with `gh run view <run-id> --log-failed`; `<run-id>` is the number after `/runs/` in the URL. |
| `4` | `ci: head changed: expected <sha>, now <sha>` | The pull request is at another head. Repeat the verification for that head. |
| `8` | `ci: pending <sha> (...)` | Only with `--once`: checks are not finished, or none is registered. Run the script without `--once`. |

- Report a `monitor-error` to the Coordinator as a blocker in worker mode; in
  Standalone mode stop and ask how to proceed as **Asking the user** in
  [standalone.md](standalone.md) says. Do not silently run the script again,
  and do not take an error or a timeout for pending CI.
- Never merge on an empty check set, an error, a timeout, or an unverified
  result.
- The check immediately before merging is the merge command in step 10 of
  [standalone.md](standalone.md); do not add a separate one here.
