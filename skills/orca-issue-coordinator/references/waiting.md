# Waiting, receiving, and timed wake-ups

Use this for both Claude Code and Codex Coordinators, in a terminal or a
chat. `<orca>`, `<surface>`, `<coordinator-id>`, `<run-id>`, `<agent>`, and
`<quota-check>` mean the same as in `SKILL.md`; `<orca>` is always the
absolute path printed as `orca-executable:`, and `<surface>` and
`<coordinator-id>` are always the checkpoint's `coordinator-surface:` and
`coordinator-id:` values.

## Wait by ending the turn

After starting every worker the Run can start within `MAX_IMPL_WORKERS` and
`MAX_MERGE_WORKERS`, save the
checkpoint (below) and **end the turn**. Orca wakes this Coordinator (its
terminal or chat) when a worker reports. Never wait in a tool call:

- No waiter, watcher, or polling script, in the foreground or the background,
  and no `check --wait` or repeated `check`: a plain `check` takes the mail,
  so Orca has nothing left to wake you with.
- No timed wake-up whose only purpose is to see whether workers are alive or
  to wait for a worker message or a user answer. Only the times in
  **Timed wake-ups** get one.
- No `gh pr checks --watch` (foreground or background) and no sleep loop.

## Receive messages

- A notification that carries the whole message: act on it as it is.
- A notification that names a `check` command: run exactly that command (its
  terminal and Run), once. A consuming `check` marks the batch it returns as
  read; there is no `--ack` step. Process every row of that batch before the
  next `check`.
- `worker_done`: record its handoff fields; verify the report before acting on
  it. A failed `worker_done` settles the Task as failed: never treat it as
  succeeded or mark the Task completed. Apply `SKILL.md` **Unmet or unverified
  acceptance criteria** before any merge decision.
- `Subject: question-answer <id>`: the user's answer, one `<number>: <answer>`
  line per question, but only when the checkpoint's `question:` line for `<id>`
  has `answer=pending` and its `chat=` is the sender
  (`orca_session_id:<session-id>`). Then record it and follow **After asking**
  in [Asking the user](asking-the-user.md). Otherwise (e.g. a second answer)
  change nothing and do not reply.
- A reply the user writes here to a question whose `question:` line has
  `answer=pending`: follow **After asking** in
  [Asking the user](asking-the-user.md) before you act on it.
- `question`: answer it with `<orca> orchestration reply --id <message-id> --body "<answer>"`
  following `SKILL.md` **Answering worker questions**.
- `escalation` whose payload has `failureKind=usageLimitReached`: the
  worker's agent hit its usage limit. Do not steer it with `send`; follow
  **Worker stopped by the usage limit** in
  `~/.agents/skills/orca-issue-coordinator/references/quota-pause.md`
  (stop the old dispatch, then retry the Task with a fresh worker).
- Any other `escalation` with `stopReason`: the worker stopped without
  `worker_done`. Load Orca's `references/recovery-and-cleanup.md` and steer
  it with `send`, retry it, or tell the user.
- A `question` from a worker retried with `--retry-of` asking for its
  handoff: reply with the handoff recorded in the checkpoint
  (**Handoff to a retried worker** in `quota-pause.md`).
- Heartbeats or other notifications carry no work by themselves. Do not assume
  how often they arrive or what their text says.
- A lost `check` response: rerun it with the `--retry-request <id>` it printed.
- After losing context (compaction, a new conversation), recover mail that was
  already read with `<orca> orchestration inbox --terminal run:<run-id> --limit 50`;
  add `--full` only when a preview cuts off a body you need. Mail being read
  does not mean it was processed: compare it with the checkpoint.

## Checkpoint

Save `tmp/<run-id>/coordinator.md` under the Coordinator's working repository
root (git-ignored, not the installed skill checkout) and use its absolute path
everywhere. Write it as `SKILL.md` **Starting workers** says. Update it before
ending every turn and right after every
`worker-start`, merge, or reservation change. It holds:

- Run ID, agent, absolute `<orca>` path, and the resolved worker settings,
  including `QUOTA_CHECK` and `AUTO_START_OVER_ON_REVIEW_LIMIT`. On a resume, use these recorded values; do not
  run `resolve_config.py` or read the config files again.
- `coordinator-surface: <surface>` and `coordinator-id: <coordinator-id>`,
  first the values `check_preconditions.py` printed (`SKILL.md` step 0).
  The surface never changes during a Run. Only **Re-bind to this
  Coordinator** (**On every resume**) rewrites a terminal's
  `coordinator-id:`; a chat's never changes.
- `issues: #<n> #<n> ...`: the Issue set fixed in step 2. Update this line
  only for Issues the user explicitly adds to the Run (before their
  dispatch) and Issues the user answers to remove from the Run (step 3).
- `pre-dispatch-check: running <dispatch-id> | done | skipped (<reason>) | disabled`
  (step 3), followed by the pre-dispatch check worker's report lines,
  unchanged: copy them as reported, never summarized. On resume, use them
  and do not run the check again; only the user adding Issues
  ([Added Issues](added-issues.md)) starts a new one. If it is still
  `running`, find that dispatch with `list_workers.py` instead of starting a second worker.
- `held: #<n> ... (<reason>)`: one line per hold, naming the held Tasks'
  Issues and the reason: a question to the user that holds Tasks until the
  reply (e.g. a **Dependency outside the Run** or a **User decision in the
  Issue**, `SKILL.md` step 3), with
  what was asked, or a wait for a PR to be merged after the user added
  Issues ([Added Issues](added-issues.md)), with that PR. Remove the line once the
  reply or the merge releases them.
- Per question to the user (`SKILL.md` **Asking the user**):
  `question: <id> about=<#n>[,<#n>...] chat=<session-id|none> reopen=<yes|no> answer=<pending|summary>`.
- `question-chats: <session-id>[,<session-id>...] | none`: every question chat
  this Run opened. Never remove one, also when its `question:` line changes to
  `chat=none`.
- `skill-checkout-frozen: <sha|no>` as `local_main.py freeze` printed it
  (needed by `local_main.py finish` at the end of the Run).
- Per Task: phase, dispatch ID, worktree ID (`<repoId>::<absolute path>`,
  from `start_worker.py`'s `worktree:` line), branch, PR URL, review count, open
  findings, blockers, `unmet/unverified acceptance criteria:` with reasons,
  `restated acceptance criteria:`,
  `latest-handoff: <implementation|merge-preparation> ci-head=<full SHA|none>`
  (the phase whose worker sent the latest handoff, and the CI-verified head it
  reported) followed by any `sync:` lines of that handoff, unchanged and in
  order, any draft comment for remaining criteria (comment URL, criteria,
  reasons, value, and merge-target head as a full SHA), any head approved with **Merge as is**,
  `declined must findings:` and `follow-up candidates:` from each handoff,
  unchanged, any problem outside the PR's scope that a handoff describes only
  outside that field, `ci-reruns: <test ID> x<count> ...`
  (step 14's reruns of unrelated CI failures, or `ci-reruns: none`),
  `unreleased: <dispatch_id> <absolute worktree path> (terminal not found)`
  for each unfound-terminal release
  ([Unfound terminal](unfound-terminal.md)), and the IDs
  of the messages already processed.
- Per PR that reached the review limit ([Review limit reached](review-limit.md)):
  `review-limit: #<pr> head=<full SHA> diagnosis=<running <dispatch-id>|path> recommend=<value> answer=<pending|auto-restart|restart|merge|extra-review|stop> closed-pr=<n|none> new-task=<task-id|none>`,
  and the `follow-up candidates:` of each of its diagnoses, unchanged.
- Pending CI: PR, head SHA, and absolute deadline.
- Every pending time as its own line
  `wake-at: <ISO-8601 time with offset> <reason>` (e.g.
  `wake-at: 2026-10-16T14:05:00+09:00 ci #84`), and the current reservation
  as `reservation: <id> <time>` or `reservation: none`.

## Timed wake-ups

Only these times get a reservation: the next pending-CI inspection
(**Pending CI**), a reviewer quota retry (`review-quota-retry.md`), and the
Coordinator's own quota resumption (`quota-pause.md`). Keep **at most one**
future reservation per Run, at the earliest `wake-at:` time:

- While the quota is paused, `quota-guard:<run-id>` (from `quota-pause.md`) is
  the only reservation: remove `coordinator-wait:<run-id>` first and keep its
  `wake-at:` lines in the checkpoint.
- Otherwise use one reservation named `coordinator-wait:<run-id>`. When the
  earliest `wake-at:` time changes or none remains, remove the old reservation,
  confirm it is gone, then create the new one (or record `reservation: none`).
  If removal fails, resolve that before creating another. Never touch another
  Run's reservations.

Wake text (the same for both agents):
`Resume the existing Run <run-id> from <absolute-checkpoint-path>. Follow ~/.agents/skills/orca-issue-coordinator/references/waiting.md: check quota first, reconcile once, then end the turn if still waiting.`

"Check quota first" means **On every resume** step 4: with the checkpoint's
`QUOTA_CHECK: false`, go on without checking quota (a paused Run still
follows `quota-pause.md`, step 2).

The scheduler depends on the agent and `<surface>`:

- **Claude Code in a terminal:** Cron. Do not use an Orca automation.
- **Codex, and either agent in a chat:** an Orca automation. Do not use
  `CronCreate` / `CronList`, even when a chat offers them.

**Cron:** run `CronList` and look for `coordinator-wait:<run-id>`; remove
an obsolete one with `CronDelete`. Create one one-shot (`recurring: false`)
`CronCreate` at the time, in the scheduler's local timezone, whose prompt
contains the marker `coordinator-wait:<run-id>` and the wake text. A fired
one-shot is gone.

**Orca automation:**
Check `<orca> automations list --json` first and remove an obsolete
`coordinator-wait:<run-id>` with `<orca> automations remove <id>`. Do not load
`orca-cli` or read `automations create --help`; this command is complete
(POSIX quoting shown; use literal quoting for the invoking shell, doubling
embedded single quotes in PowerShell):

```sh
<orca> automations create --name 'coordinator-wait:<run-id>' \
  --trigger '<minute> <hour> <day> <month> *' --timezone '<local-IANA-timezone>' \
  --provider <agent> --prompt 'Unused: precheck always exits nonzero' \
  --precheck '<wake precheck>' \
  --precheck-timeout 120 --workspace 'path:<absolute-repo-path>' \
  --missed-run-grace-minutes 60 --enabled
```

`<wake precheck>` is, for a terminal:
`uv run --no-project "<absolute-quota-guard-dir>/scripts/quota_guard.py" wake --orca "<orca>" --terminal "<coordinator-id>" --text "<wake text>"`;
for a chat:
`uv run --no-project "<absolute-quota-guard-dir>/scripts/quota_guard.py" wake-chat --orca "<orca>" --session "<coordinator-id>" --text "<wake text>"`.
Never pass a chat's ID to `wake --terminal`, even for a chat worker that has
`ORCA_TERMINAL_HANDLE`.

`quota-guard`'s `wake` / `wake-chat` sends the text to this Coordinator's
terminal or chat and always exits non-zero, so no separate automation agent
starts. It does not read the inbox or worker state. Record the returned ID and
verify it with `automations list`. The five-field cron recurs every year, so
the first thing a Coordinator woken by it does is remove that automation
(**On every resume**).
If the automation cannot be created, report that resumption at that time must
be manual.

## On every resume

A notification, a user message, a timed wake-up, or the user's answer all
resume the Run the same way; after an answer, act on it only after these steps. If
one arrives during an active turn, finish the current operation first.

1. **Re-bind to this Coordinator.** Run
   `uv run --no-project <skill-dir>/scripts/check_preconditions.py --orca <orca> --identity`.
   It prints only `coordinator-surface:` and `coordinator-id:` for this
   conversation (exit `1` with `STOP:` lines when it cannot tell; report
   them and do not advance the Run).
   - **Chat:** if the printed surface is `chat` and the ID equals the
     checkpoint's `coordinator-id:`, do nothing. Otherwise do not run
     `run-use`, do not create another chat or terminal, and do not guess
     that another session continues this one: report the checkpoint's and
     the printed surface and ID to the user (`SKILL.md` **Asking the user**)
     and do not advance the Run.
   - **Terminal:** a printed surface other than `terminal` stops the same
     way. If the ID equals the checkpoint's `coordinator-id:`, do nothing.
     Otherwise:
     1. Run `<orca> orchestration run-use --id <run-id> --json` once.
     2. On success, rewrite the checkpoint's `coordinator-id:` to the printed
        ID; `<coordinator-id>` is this value from now on. While the quota is
        paused, also rewrite the Coordinator ID in the quota checkpoint
        (`<run-id>.md` under `checkpoint_dir`, **On PAUSED_QUOTA or
        UNKNOWN** in `quota-pause.md`).
     3. Re-target the reservation: if the checkpoint's `reservation:` is not
        `none` and its time has not come yet (one whose time has come is
        removed by the steps below), re-create it to wake this terminal.
        While the quota is paused, this is the `quota-guard:<run-id>`
        wake-up.
        - **Orca automation:** remove the automation with
          `<orca> automations remove <id>` and confirm with
          `<orca> automations list --json` that it is gone, then create it
          again with the same name and time, passing the new
          `<coordinator-id>` to `--terminal` (**Timed wake-ups** above, or
          `quota-pause.md` for `quota-guard:<run-id>`). Record the new ID.
        - **Cron:** run `CronList` and look for the reservation's marker; if
          it is missing, `CronCreate` it again at the same time with the
          same marker.
     4. State in one line of the turn's final message that the Run was
        re-bound to this terminal.

     If `run-use` fails, do not repeat it: report its `error:` line to the
     user (`SKILL.md` **Asking the user**) and do not advance the Run. When
     `check` or another orchestration command fails with `consumer_fenced`
     (the Run is bound to another terminal), do sub-steps 1-4 as above, then
     retry the failed command once. A chat Coordinator that gets
     `consumer_fenced` stops and reports it instead.
2. If the quota is paused, follow `quota-pause.md` first.
3. If a `coordinator-wait:<run-id>` time has come: with an Orca automation
   remove it now (resolve a failure before creating another); a fired Cron
   one-shot is already gone. Record `reservation: none`.
4. With the checkpoint's `QUOTA_CHECK: true`, first read
   [Quota check](quota-check.md) unless it is still in this conversation, then
   run `<quota-check>`; continue only on exit `0`. With `false`, skip this check
   and go on.
5. Process the messages as in **Receive messages**.
6. Reconcile once: compare the checkpoint with live state (`list_workers.py`
   from `SKILL.md`, `task-list`, PRs). Use the checkpoint's `issues:` line
   as the Run's Issue set; never list Issues again to expand that set.
   Never repeat a dispatch, phase, or
   merge the checkpoint or live state shows as done or in progress; a second
   wake for the same event is not a new event. For each `question:` line
   with `answer=pending`, `chat=none`, and `reopen=yes`, run `ask_user.py`
   once more ([Asking the user](asking-the-user.md)) and set `reopen=no`, whether or
   not it succeeds.
7. Handle due `wake-at:` times (pending CI, a reviewer retry per
   **On wake-up** in `review-quota-retry.md`), then start ready work within
   quota (with `QUOTA_CHECK: true`), `MAX_IMPL_WORKERS`, and
   `MAX_MERGE_WORKERS`.
8. Set the reservation to the earliest remaining `wake-at:` time (none if
   nothing remains), save the checkpoint, and end the turn. If a question to
   the user is pending, end with the reminder line from `SKILL.md`
   **Asking the user**.

A missing notification, silence, a timeout, or `unverifiable` liveness alone
is never a reason to stop, retry, abandon, or release a worker.

## Pending CI

Run `gh pr checks <pr>` once. Exit `8` or an empty check set on the current
head means pending; do not ask the user. In either case record the PR, its head
SHA, and an absolute deadline 30 minutes after the first pending observation,
add `wake-at:` for the inspection time below, update the reservation, and end
the turn. On that wake-up inspect the PR once more the same way; never reset
the deadline on a later wake or after a context restart. Empty and pending
observations share this deadline; a transition between them never resets it.
If the deadline passes with an empty check set, report
`monitor-error: no checks reported` and block the PR.
If the deadline passes while CI is still pending, report
`monitor-error: CI deadline exceeded` and block the PR. Other errors and failed
or cancelled checks also block it; an empty check set is not success. Recheck
the current head and all checks immediately before merging; a new head needs
fresh review, test, and sync verification.

**Inspection time:** estimate the first one from how long CI usually takes:

1. List the head's unfinished runs: run this once for each `<status>` of
   `queued`, `in_progress`, `waiting`, `pending`, and `requested`, in one
   tool call:

   ```bash
   gh run list --commit <head> --status <status> --limit 1000 --json workflowName,startedAt
   ```

2. For the workflow of each such run, get the longest duration in seconds of
   its last 3 successful runs (empty output: no successful run):

   ```bash
   gh run list --workflow "<workflowName>" --status success --limit 3 --json startedAt,updatedAt --jq '[.[] | (.updatedAt | fromdate) - (.startedAt | fromdate)] | max'
   ```

3. Take the latest of the runs' `startedAt` + those seconds + 1 minute, and
   round it up to the minute.
4. Move a time earlier than 2 minutes from now to 2 minutes from now, and one
   later than 15 minutes from now to 15 minutes from now.

Use 5 minutes from now instead when step 1 lists no run (e.g. an empty check
set), a workflow in step 2 has no successful run, or a command fails. When an
inspection finds CI still pending, the next one is also 5 minutes from now,
without a new estimate. In every case, a time later than the deadline becomes
the deadline.

## Run completion

Remove the Run's reservation (Orca automation: `<orca> automations remove <id>`;
Cron: `CronDelete`) and confirm it is gone before
[Run completion](run-completion.md) deletes the Run's files. Report a removal
that keeps failing instead of leaving it.
