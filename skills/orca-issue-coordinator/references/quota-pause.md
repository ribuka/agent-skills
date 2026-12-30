# Quota pause and resume

Read this when `<quota-check>` returns PAUSED_QUOTA or UNKNOWN, when a
worker reports `worker-quota-paused:`, when a worker's `escalation` carries
`failureKind=usageLimitReached`, or when the Coordinator is woken while
a Run is paused. `<quota-check>`, `<run-id>`, `<orca>`, `<surface>`,
`<coordinator-id>`, and `<skill-dir>` mean the same as in `SKILL.md`. While paused, no new work starts:
no dispatch, merge preparation, merge, or re-dispatch, and the normal rule to
continue other independent Tasks does not apply.

Before the first `<quota-check>` below, read [Quota check](quota-check.md)
unless it is still in this conversation. With `QUOTA_CHECK: false`, nothing
read it earlier: read it when a worker's report leads here, and do its
**Setup** if that has not run in this Run.

For either agent, UNKNOWN immediately after setup or wake-up permits one local
retry after the returned `local_retry_seconds`, without another model request.
If it remains UNKNOWN, use the provider's scheduled retry below.

## Checkpoint lifecycle

The quota checkpoint lives for the whole Run: create it on the first pause,
update it on later pauses and wake-ups, and keep it after resuming on READY.
Delete it only when the Run completes, with `quota-guard`'s `clear-checkpoint`
command in [Run completion](run-completion.md); never delete it by path.

## Worker stopped by the quota pause

A worker whose tool calls were denied at the quota pause sends
`worker_done --outcome failed` with a `worker-quota-paused: <quota JSON>` line
and a `context-tokens: <n|unknown>` line. It is a quota pause, not a failed
Task:

1. Choose how to resume it, by its conversation size and
   `FRESH_WORKER_CONTEXT_TOKENS` (`fresh-worker-context-tokens:` from
   `SKILL.md` step 0):
   - **Same conversation:** `context-tokens` is a number below the
     threshold. Its context is still worth reusing, so keep its terminal:
     run `<orca> orchestration worker-keep-open --dispatch <dispatch_id>`
     and do not release it.
   - **Fresh worker:** `context-tokens` is at or above the threshold, or
     `unknown`. While the quota waits, the prompt cache expires, so the
     same conversation would be written to the cache again in full and then
     resent on every call. Release the worker as `SKILL.md` step 11 says.
2. Record in the checkpoint the Task, dispatch ID, the worker's terminal
   handle (`<worker-terminal>`), worktree, branch, PR URL, review count, unresolved must findings, `declined must findings:`, follow-up candidates, the work left,
   the `latest-handoff:` line with any `sync:` lines ([Waiting](waiting.md)),
   `context-tokens`, and the chosen resume method.
3. Run `<quota-check>`. On PAUSED_QUOTA or UNKNOWN, follow
   **On PAUSED_QUOTA or UNKNOWN** (or **While paused** when the Run is
   already paused). On READY, resume it at once as **On wake-up** says.

## Worker stopped by the usage limit

An `escalation` whose payload has `failureKind=usageLimitReached` means the
worker's agent hit its usage limit and stopped mid-turn, without
`worker_done`. It is a quota pause, not a failed Task. Never resume it in its
own conversation: a message sent to it with `send`
reaches it only after its next turn ends, and its long conversation would be
written to the expired prompt cache again in full. Always use the **fresh
worker** method:

1. Record in the checkpoint the Task, dispatch ID, the worker's terminal
   handle, worktree, branch, PR URL (if any), review count, unresolved must findings, `declined must findings:`, follow-up candidates,
   the `latest-handoff:` line with any `sync:` lines ([Waiting](waiting.md)),
   and the resume method `fresh worker`. The work left is unknown until the branch
   and PR are checked (**Handoff to a retried worker**).
2. Stop the old dispatch, so that it cannot continue beside its successor:
   `<orca> orchestration worker-stop --dispatch <dispatch_id>`, following
   Orca's `references/recovery-and-cleanup.md`. The escalation is positive
   proof that the worker stopped its work; silence or `unverifiable`
   liveness alone still never authorizes a stop ([Waiting](waiting.md)).
   Respect its identity, custody, and Keep open refusals: never stop a
   worker the user kept open or took over; ask the user instead. Treat the
   dispatch as stopped only on a confirmed stopped result. On `stop_unknown`,
   inspect `<orca> orchestration worker-show --dispatch <dispatch_id>`, then
   report the blocker to the user; do not repeat the stop or start another
   worker for the Task.
3. Run `<quota-check>` and continue as step 3 of **Worker stopped by the
   quota pause** says.

## Handoff to a retried worker

A worker started with `--retry-of` gets the Task's original brief only, so
a retried Implementation worker asks for the handoff (`question`) before it
does anything else, whether the earlier attempt left a PR, commits, or only
uncommitted changes. A stopped Merge preparation worker is not retried with
`--retry-of`: its original brief may grant what the earlier attempt already
used (e.g. one extra review). Before starting either, confirm the state from the branch and PR, not from the
checkpoint alone: the PR (`gh pr list --head <branch> --state all`), its
review count and latest review (`review_status.sh` from `pr-cross-review`,
then that comment only), and the worktree (`git -C <worktree> status
--short` and `git -C <worktree> log --oneline origin/main..HEAD`). Record
that handoff in the checkpoint. It holds:

- Issue number, PR URL, branch, and worktree.
- The review count (the larger of the recorded and printed counts) and the
  unresolved must findings from the latest review, plus
  `declined must findings:` and `follow-up candidates:`.
- Any `sync:` lines of the latest handoff, unchanged and in order.
- The work left in the phase, any blockers, and any user approvals (an
  extra review, merging a head as is, with that head and the `review-latest:`
  URL recorded with it).

For an Implementation worker, when its `question` arrives, reply with the
recorded handoff
(`<orca> orchestration reply --id <message-id> --body "<handoff>"`). Do not
send the handoff with `send` instead: it is not read before the worker's
first turn ends.

## On PAUSED_QUOTA or UNKNOWN

1. Write the checkpoint to `<run-id>.md` under the result's
   `checkpoint_dir`: Run ID, the Coordinator's `<surface>` and
   `<coordinator-id>`,
   each Task's phase, dispatch ID, worktree, branch, PR URL, review count,
   blockers, the `latest-handoff:` line with any `sync:` lines ([Waiting](waiting.md)),
   and pending actions, plus the quota helper path and state directory.
   For each worker asked to stop, record the work left in that phase.
2. Ask every active worker, through ORCA Orchestration messages sent to its
   Dispatch (`send --to dispatch:<dispatch_id>`, see `SKILL.md`
   **Messaging workers**), to stop at a safe boundary (after a commit/push
   or a finished review, never mid-rebase) and report its state. Verify the
   reported states with `list_workers.py` (`SKILL.md` step 10). Never kill
   worker processes or claim that all work has stopped.
3. For either agent, first remove the Run's `coordinator-wait:<run-id>`
   reservation, if any, and confirm it is gone; keep its `wake-at:` lines in
   the Run checkpoint ([Waiting](waiting.md)). The quota wake-up is then the
   Run's only reservation.
   **Either agent, result without `cron`** (UNKNOWN from an unusable
   `quota-guard` config file): create no wake-up or automation; keep the
   checkpoint and tell the user the result's `reason` and that the Run needs
   manual resumption after the file is fixed. Skip the rest of this step.
   The scheduler is the one **Timed wake-ups** in [Waiting](waiting.md)
   picks for the agent and `<surface>`.
   **Orca automation** (Codex, or either agent in a chat): follow the
   `quota-guard` skill's Orca automation procedure: deduplicate the
   `quota-guard:<run-id>` name, use its `wake --terminal` precheck (terminal)
   or `wake-chat --session` precheck (chat) with the saved
   `<coordinator-id>` and the absolute `<orca>` from the checkpoint, record the automation ID,
   and verify it.
   Include this reference's installed path and the checkpoint in the wake text.
   On wake-up remove that automation before checking quota. Do not use
   `CronCreate` / `CronList`.
   **Cron** (Claude Code in a terminal): ensure exactly one wake-up (see **While paused**): if none exists,
   create one one-shot (`recurring: false`) wake-up at the result's
   `cron`, containing the marker `quota-guard:<run-id>`, the checkpoint
   path, the path of this file
   (`~/.agents/skills/orca-issue-coordinator/references/quota-pause.md`),
   and the instruction to follow **On wake-up** in it: run `<quota-check>`,
   reconcile the checkpoint with live `task-list` / `list_workers.py` / PR
   state, and resume this Run only on READY. For UNKNOWN right after setup
   or a wake-up, first wait the result's `local_retry_seconds` and re-run
   `<quota-check>` once (no model request); only if it is still UNKNOWN,
   use its `cron`.
4. End the turn.

If the scheduler or the Coordinator's terminal or chat is unavailable, keep the checkpoint and tell
the user that manual resumption is required.

## While paused

Whatever wakes the Coordinator (a worker message, a user message, or any
other notification):

1. Before anything else, do **Re-bind to this Coordinator** (**On every
   resume** in [Waiting](waiting.md)).
2. With an Orca automation, reconcile the recorded automation with
   `<orca> automations list --json` and keep exactly one quota wake-up per
   Run, following `quota-guard`. With Cron, run `CronList` and look for
   `quota-guard:<run-id>`. If it exists, do not
   create another; never create a second wake-up for one Run. If it is
   missing, create it as in **On PAUSED_QUOTA or UNKNOWN** step 3.
3. Receive the messages as in **Receive messages** in [Waiting](waiting.md)
   and record every delivered worker state in the checkpoint. Answer
   questions, but start no new work. Do not create a `coordinator-wait`
   reservation while paused.
4. Reply with one short line and end the turn.

## On wake-up

Before anything else, do **Re-bind to this Coordinator** (**On every resume**
in [Waiting](waiting.md)). Then, with an Orca automation, remove the recorded
quota automation first (its cron recurs); resolve removal failures before
creating another. A fired Cron one-shot is gone. Run `<quota-check>`. If it is not READY, create
exactly one new provider-specific wake-up as in **On PAUSED_QUOTA or UNKNOWN** and end
the turn. On READY, reconcile the checkpoint with live `task-list`,
`list_workers.py`, branches, and PRs, then resume without repeating completed
phases or duplicating dispatches:

- A worker still running its Dispatch (stopped on the Coordinator's
  request, without `worker_done` and without a `usageLimitReached`
  escalation) whose terminal is still available: send it
  an ORCA message (`send --to dispatch:<dispatch_id>`) to continue the
  remaining work of its phase and report `worker_done` as before.
- A worker that reported `worker-quota-paused:` with the **same
  conversation** method and whose kept-open terminal is still available:
  start it again in its own conversation with `start_worker.py`
  (`SKILL.md` **Starting workers**) and
  `--task <task_id> --retry-of <dispatch_id> --worktree id:<worktree-id> --terminal <worker-terminal>`,
  where `<worktree-id>` is the Task's worktree ID, found as `SKILL.md` step 13
  says, and `<worker-terminal>` is the worker's terminal handle you recorded (no
  `--model` / `--effort`; they cannot combine with `--terminal`). After
  verifying its next `worker_done`, release the terminal you kept open as
  `SKILL.md` step 11 says.
- Any other stopped worker (the **fresh worker** method, including every
  `usageLimitReached` worker, or a terminal that is no longer available):
  start it only after its old dispatch has settled (`worker_done`, or a
  confirmed `worker-stop`), and prepare the handoff as **Handoff to a
  retried worker** says.
  - **Merge preparation:** start a new merge-preparation worker as
    `SKILL.md` step 13 says (within `MAX_MERGE_WORKERS`), with that handoff
    as its `--spec-file`. No Task
    depends on a merge-preparation Task, so its failed Task blocks nothing.
  - **Implementation:** retry the same failed Task with one fresh worker in
    the existing worktree (within `MAX_IMPL_WORKERS`), with `start_worker.py` and
    `--task <task_id> --retry-of <dispatch_id> --worktree id:<worktree-id> --agent <agent> --model <model> --effort <effort>`
    (the phase's model and effort from `SKILL.md` step 0; `<worktree-id>` as
    `SKILL.md` step 13 says). Do not create a
    new Task with `--spec-file`: the failed Task would stay failed and block the
    Tasks that depend on it. The retried Task keeps its brief; the new
    worker asks for the handoff, then rebuilds the state (PR, review count,
    latest review, uncommitted changes) from its branch and PR, as
    `implement-review-merge` says for a resumed phase.
  - **Diagnosis or reset** ([Review limit reached](review-limit.md)): start
    a new worker with the same arguments and `--spec-file` as that reference
    says (within `MAX_IMPL_WORKERS`). Before restarting a reset worker, check
    the PR's state and the Issue's last line, and add to its handoff what is
    already done.
  - Never run two workers on one Task or PR.
- Then continue dispatching ready Tasks, reserve the earliest remaining
  `wake-at:` time again, and wait as in [Waiting](waiting.md).
