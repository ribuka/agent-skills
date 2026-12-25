# Start failures

Read this when `start_worker.py` prints `guide:` or exits with a code other
than `0` and `3`, or when a worker's output shows a provider rejection after
it started.

## Exit codes

- `1` failed (`failed`, or `outcome_unknown` otherwise): do not rerun. Read its
  `failed-stage:`, `error:`, and `next:` lines and load Orca's
  `references/recovery-and-cleanup.md`.
- `2` invalid (no detailed receipt, or a field the decision needs is missing):
  treat it as a failed start and do not rerun; reconcile with
  `list_workers.py` (`SKILL.md` step 10) before anything else. When Orca
  returned an error, its code and next steps follow as `error: <code>[:
  <message>]` and `next: <step>` lines. When a `next:` line says how to fix
  the arguments (such as a more exact selector) and the reconciliation shows
  no worker started, start once more with the arguments fixed as it says;
  never repeat the same arguments.
- `4` launch mismatch: the worker runs with other launch preferences than
  requested. Handle it like a provider rejection (below).

## Provider rejection

A positive provider rejection blocks that attempt: load Orca's
`references/recovery-and-cleanup.md`, stop the failed attempt with
`worker-stop --dispatch <dispatch-id>` following its authority rules, report
the blocker and ask the user for a supported model. Do not retry the rejected
model or automatically fall back to another model.

## Three failed starts

After three failed starts of one Task, Orca circuit-breaks it: stop automatic
retries and report the failure. Never route around the breaker with a new Task
or Run, and reopen the Task only when the user explicitly asks.

## Update prompt

If a `worker-start` fails with `Agent startup blocked: agent-update-prompt`,
the agent CLI showed its update prompt in the worker terminal. Most likely
Orca's default arguments for Codex lack `-c check_for_update_on_startup=false`;
the precondition check does not look at them. Never answer the prompt by
sending keys to the worker terminal (`<orca> terminal send`); its menu options
change between versions. Stop dispatching, release the failed dispatch, and
ask the user to add that argument to Codex's default arguments in Orca (or to
update the agent CLI or dismiss the prompt). Retry the Task with `--retry-of`
only after the user confirms.
