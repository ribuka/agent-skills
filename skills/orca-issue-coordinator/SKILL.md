---
name: orca-issue-coordinator
description: Coordinate multiple GitHub Issues through ORCA Orchestration. Delegate implementation and cross-review to parallel workers using the implement-review-merge skill, then verify and merge pull requests sequentially. Use when explicitly asked to orchestrate multiple issues or coordinate parallel development.
disable-model-invocation: false
---

# Coordinate GitHub Issues

- Act as the Coordinator. Delegate implementation to workers and retain
  exclusive responsibility for merging pull requests.
- Use ORCA Orchestration to manage tasks, dependencies, workers, and results.
- Respond in Japanese.
- Keep the Coordinator's context small: every turn re-reads it. Follow
  **Token budget** below throughout the run.
- Gate new work on the current agent's 5-hour quota when `QUOTA_CHECK` is
  `true`, and pause on any reported limit either way. Follow **Quota control**
  below throughout the run.

`<skill-dir>` below is the directory containing this file.

Procedures that only some Runs need are in `references/`. Read such a file
when a step below or a script's `guide` output (an absolute path) sends you
there, and again when you need it after losing context. If you cannot read a file that a script names, do not repeat the
operation; report it to the user with the error.

## 0. Check preconditions and resolve worker settings

First identify this Coordinator's runtime as `<agent>` (`claude` or `codex`).
Workers always use that same agent; do not offer an independent worker-agent
override.

Then select the Orca executable once, as the installed `orchestration`
skill's `SKILL.md` says: the value of `ORCA_CLI_COMMAND` if set, otherwise
`orca-dev` in a dev checkout that exposes `ORCA_DEV_REPO_ROOT`, otherwise
`orca-ide` on Linux outside an Orca terminal, otherwise `orca`. Never run bare
`orca` when that procedure selects another executable. Before anything else,
run:

```bash
uv run --no-project <skill-dir>/scripts/check_preconditions.py --orca <selected-executable>
```

It verifies that this conversation runs inside a local Orca chat (Claude Chat
or Codex Chat, including a chat worker) whose `<orca> agent send` exists, or
an Orca terminal, that the selected executable resolves and its runtime is reachable and advertises
`orchestration.worker-auto-release.v1`, that `gh auth status` succeeds, and
that the git checkout the skills are installed from is on branch `main` and is
neither behind `origin/main` nor carrying commits or uncommitted skill changes
not on it (so no one runs stale skills).
When `<agent>` is `codex`, the user must have added
`-c check_for_update_on_startup=false` to Codex's default arguments in Orca's
settings, so a worker's Codex never shows its update prompt. The script does
not verify this; do not read Orca's internal files to check it.
If it exits `1`, the sender is unknown, or `run-create` later fails with
`no_active_sender_terminal`, **stop immediately** and report the `STOP:` lines
to the user. Never work around a failed precondition: do not try another Orca
executable, do not create a substitute Coordinator terminal or chat
(`terminal create`), do not pass another terminal's handle or session to
`--from` or `--terminal`, do not turn a chat session ID into a terminal
handle, and do
not unset, replace, or switch `gh` credentials (e.g. clearing `GH_TOKEN`). If
a sandbox denies access (e.g. `runtime_access_denied`), rerun the same command
outside the sandbox; that is not a failed precondition.

On success it prints `skill-checkout: <path>`, `orca-executable: <path>`,
`coordinator-surface: <chat|terminal>`, and `coordinator-id: <id>`; keep all
four. `<orca>` below is that
absolute executable path: use it for every Orca command, in the checkpoint,
and in every reservation, and never select the executable again (e.g. with
`Get-Command`). `<surface>` below is the `coordinator-surface:` value: `chat`
when this conversation is a local Orca chat (a chat worker is a chat too,
even though it has `ORCA_TERMINAL_HANDLE`), otherwise `terminal`.
`<coordinator-id>` below is how Orca reaches this Coordinator: the chat's
`orca_session_id:<id>`, or the terminal handle. It is the
`coordinator-id:` value, and after a terminal Run is re-bound to a new
terminal (**Re-bind to this Coordinator** in [Waiting](references/waiting.md)),
the checkpoint's `coordinator-id:` value. Workers start on whatever surface
the user's Orca settings choose; a chat Coordinator does not change that.

Then, once, from the Coordinator's working repository, pin the skill checkout:

```bash
uv run --no-project <skill-dir>/scripts/local_main.py freeze
```

It prints `skill-checkout-frozen: <sha|no>` (`no` when the working repository
is not the skill checkout's repository); record that value in the checkpoint.
If it exits `1`, stop and report the `error:` line like any other failed
precondition. Never update (pull, rebase, or check out) the skill checkout
during the Run, even when merged PRs change skills: every worker must run the
same skill version. Only `local_main.py freeze` and `finish` (step 17) may
touch it, because Orca fast-forwards the local `main` each time it creates a
worktree, which would otherwise swap the skills mid-Run.

Then read Orca's version-matched compact guide and its DAG reference, once
each: `<orca> skills get orchestration` and
`<orca> skills get orchestration --reference references/coordinator-loop.md`.
Do **not** use `--full`. Load another bundled reference (recovery, placement,
messaging) only when its action gate applies, with the same `--reference`
form.

Then resolve the worker settings for `<agent>`.

Run once at the start, passing through any `--impl-model`, `--impl-effort`,
`--merge-model`, `--merge-effort`, `--pre-dispatch-check`,
`--pre-dispatch-check-model`, `--pre-dispatch-check-effort`,
`--max-impl-workers`, `--max-merge-workers`,
`--fresh-worker-context-tokens`, or `--quota-check` flags the user gave.
If the user explicitly asks to run the Issues serially (one at a time), pass
`--serial`:

```bash
uv run --no-project <skill-dir>/scripts/resolve_config.py --agent <agent> [user flags]
```

It prints the agent, the `--model` / `--effort` pair for each phase, the
`pre-dispatch-check: <true|false> --model <m> --effort <e>` line (whether the
pre-dispatch check of step 3 runs, `PRE_DISPATCH_CHECK`, and the
`<pre-dispatch-check-model>` / `<pre-dispatch-check-effort>` its worker uses), the
`max-impl-workers: <n>` limit of implementation workers running at once
(`MAX_IMPL_WORKERS`), the `max-merge-workers: <n>` limit of merge-preparation
workers running at once (`MAX_MERGE_WORKERS`), `serial: true|false` (the
serial mode, set only by `--serial`), the
`fresh-worker-context-tokens: <n>` resume threshold
(`FRESH_WORKER_CONTEXT_TOKENS`, see **Quota control**), the
`quota-check: <true|false>` switch of the Coordinator's own quota checks
(`QUOTA_CHECK`, see **Quota control**), followed only when it is `true` by
`quota-check-guide: <path>`, the file to read now, and each value's source
(argument > `<skill-dir>/config.local.conf` > `<skill-dir>/config.conf`).
The tracked `config.conf` holds every default; the user's git-ignored
`config.local.conf` beside it overrides single keys. Both use `KEY=value`
lines; an unknown key, a duplicate key, or an empty value stops the script
with the file and line. Configuration keys are
`CLAUDE_IMPL_MODEL`, `CLAUDE_IMPL_EFFORT`, `CLAUDE_MERGE_MODEL`,
`CLAUDE_MERGE_EFFORT`, `CLAUDE_PRE_DISPATCH_CHECK_MODEL`,
`CLAUDE_PRE_DISPATCH_CHECK_EFFORT`, their `CODEX_` equivalents, and shared
`MAX_IMPL_WORKERS`, `MAX_MERGE_WORKERS`, `FRESH_WORKER_CONTEXT_TOKENS`,
`PRE_DISPATCH_CHECK`, and `QUOTA_CHECK` (both `true` or `false`).
Always pass `--agent <agent>` and the resolved model/effort on every
`worker-start`. The two limits are independent: start an implementation worker
(including a retry or fresh worker of that phase) only while fewer than
`MAX_IMPL_WORKERS` implementation workers run, and a merge-preparation worker
(including a retry or fresh worker of that phase) only while fewer than
`MAX_MERGE_WORKERS` merge-preparation workers run; the other phase's workers
do not count. A diagnosis or reset worker
([Review limit reached](references/review-limit.md)) counts as an
implementation worker. With `serial: true`, run at most one worker at a time.
Claude effort values: `low`, `medium`, `high`, `xhigh`, `max`;
Codex: `minimal`, `low`, `medium`, `high`, `xhigh` (no `max`).

### Starting workers

Write the files a Run needs this way:

- Write each implementation brief, each merge-preparation, review-retry,
  diagnosis, or reset handoff, and a new Run checkpoint (`coordinator.md`)
  with your file-writing tool under `tmp/<run-id>/`, never with a shell
  heredoc. Write a new quota checkpoint with that tool too, but where
  [Quota pause](references/quota-pause.md) says, not under `tmp/<run-id>/`.
- Change part of an existing checkpoint by any means except a Python that
  reads its script from standard input (`python -`): with an empty script it
  hangs in Git Bash on Windows until the tool times out.
- Name a brief `brief-<issue>.md` and a handoff `handoff-<issue>-<n>.md`
  (`<n>` counts up from 1 for each Issue).

Pass a brief or handoff as `--spec-file <path>`, where `<path>` is the file's
absolute path. Only the pre-dispatch check worker (step 3) takes its short
brief as `--spec`.

Start every worker through the bundled script, never with a bare
`worker-start`:

```bash
uv run --no-project <skill-dir>/scripts/start_worker.py --orca <orca> -- <worker-start arguments>
```

It runs `worker-start ... --json --full` once and judges the detailed receipt
by its `state` / `stage` fields, not by `worker-start`'s exit code. It prints
`start: <class>` and the `dispatch:`, `worktree:`, `task:`, `run:`, and
`effective:` lines; record the dispatch ID, and the worktree ID from a
`worktree: <id>` line when one is printed, in the checkpoint at once. Exit
codes:

- `0` ready: the receipt's `launch.effective` matches the requested agent,
  model, and effort.
- `3` unobserved: the task was typed in but the worker was not yet seen
  starting. Do not resend or abandon it; save the checkpoint and end the turn.
  Orca wakes you when it reports.
- Any other code (`failed`, `invalid`, or `mismatch`): do not rerun the start
  until you have read [Start failures](references/start-failures.md), which
  the last line `guide: <path>` names; then do what it says.

A ready receipt confirms launch preferences, not successful model execution.
When resuming or inspecting a worker that has produced no assistant result,
inspect bounded worker output for provider errors even if the worker list says
live/working. When it shows a provider rejection, follow
[Start failures](references/start-failures.md) too. Silence alone is not
evidence of failure and does not authorize stopping.

## 1. Plan and dispatch

1. Run every Orca command as `<orca> orchestration <command>` (shortened to
   `<command>` below), using the guide and DAG reference loaded in step 0.
2. Inspect only what planning needs: Issue number, title, labels, and stated
   dependencies (e.g. `gh issue list --json number,title,labels` or
   `gh issue view <n> --json number,title,labels`), plus existing PRs and
   branches. Do not read full Issue bodies or investigate code; workers do
   that. Only three exceptions exist: step 3 with
   `PRE_DISPATCH_CHECK: false`, the check of a declined must finding's quoted
   line (**Common verification conditions**), and step 17's check of
   follow-up candidates on the final `origin/main`. Avoid duplicating or
   overwriting existing changes.
   Fix the Run's Issue set at this step: resolve even "all open Issues" to
   the Issues open now. Record it as `issues: #<n> #<n> ...` when saving the
   Run checkpoint in step 3; do not expand it by listing Issues again after
   resuming.
3. Create one Orchestration Run; its ID is `<run-id>`. Then, before any
   dispatch, do the quota setup that the **Quota gate** (**Quota control**)
   needs, if any, and save the Run
   checkpoint described in [Waiting](references/waiting.md). Then identify
   dependencies, overlapping areas, and potential conflicts:
   - **`PRE_DISPATCH_CHECK: true`:** before the first dispatch, start one
     pre-dispatch check worker. It reads every Issue body and the related
     code and reports only a summary; do not open Issue bodies or
     investigate code yourself (step 17's check of follow-up candidates at
     the end of the Run is the only exception).
     - Start it with `start_worker.py` (**Starting workers**) through the
       **Quota gate**.
       Use exactly these arguments:
       `--spec "<brief>" --task-title "pre-dispatch check" --worktree current --agent <agent> --model <pre-dispatch-check-model> --effort <pre-dispatch-check-effort>`.
       The `<brief>` holds only the repository, the Issue numbers (split
       into two lists after the user adds Issues, **Rules**), and the
       instruction to read and follow
       `~/.agents/skills/orca-issue-coordinator/references/pre-dispatch-check.md`.
     - This worker does not count toward `MAX_IMPL_WORKERS` or
       `MAX_MERGE_WORKERS`. Record `pre-dispatch-check: running <dispatch-id>`
       in the checkpoint and end the turn (**Waiting**).
     - Its `worker_done` is not an Implementation or Merge preparation
       handoff: it opens no PR, so do not ask it for handoff fields such as
       `unmet/unverified acceptance criteria:` or
       `restated acceptance criteria:`. Orca closes a `--worktree current`
       worker after `worker_done`; do not release it.
     - Classify from its report alone. Each line maps to a relation below:
       `functional-dependency` → **Functional dependency**, `ordering` →
       **Ordering**, `last` → **Last**, `distant-same-file` → **Distant
       parts of the same file only**, `brief-note` → a change added to
       that Issue's brief (steps 6 and 7), and `user-decision` → **User
       decision in the Issue** (below). A `functional-dependency` whose
       earlier Issue is not in the checkpoint's `issues:` line is a
       **Dependency outside the Run**. `none` means no relation and no
       change. Treat a relation the report does not settle as an
       **Ordering**. Record `pre-dispatch-check: done` and the report lines
       in the checkpoint, copied as reported, never summarized.
     - A `brief-note` alone never stops the Run or waits for approval.
     - **If it fails:** a failed start follows the exit codes in **Starting
       workers**, and a worker that reports `worker-quota-paused:` follows
       the quota pause reference (**Quota control**). When its `worker_done`
       is `failed` for another reason, or its report breaks the line format
       or the 60-line limit, start one new pre-dispatch check worker (a new
       Task with `--spec` and the same arguments) once. If that one fails
       too, or a start fails with exit `1`, `2`, or `4`, ask the user before
       the first dispatch (**Asking the user**) with two options: proceed
       without the pre-dispatch check (the `PRE_DISPATCH_CHECK: false`
       procedure, recorded as `pre-dispatch-check: skipped (<reason>)`), or
       stop the Run. Dispatch nothing until the user replies.
   - **`PRE_DISPATCH_CHECK: false`:** record `pre-dispatch-check: disabled`
     and work from the step 2 summary. Open an Issue body only when a
     dependency or an overlap involving that Issue cannot be decided
     otherwise, and only for the Issues involved
     (`gh issue view <n> --json body`), once each.

   Classify each relation between two Tasks as one of:
   - **Functional dependency:** the Issue states it (e.g. "after #12",
     "depends on", "blocked by"), or the later Task relies on code, an API,
     a configuration, or data that the earlier PR adds or changes. Record it
     in the task DAG (step 5); dispatch the later Task only after the
     earlier PR is **merged**.
   - **Dependency outside the Run:** a Task functionally depends on an open
     Issue `#m` that is not in the Run (only the pre-dispatch check reports
     it). Hold the dependent Issue's Task, the Tasks that functionally
     depend on it, directly or through other Tasks, and every **Last**
     Task: create and dispatch none of them until the user replies, and
     record them in the checkpoint's `held:` line. Create and dispatch the
     other Tasks by the plan without waiting. Ask with the plan (step 6),
     in the **Asking the user** format with options you choose. A reply
     that adds Issues to the Run by number is the user's explicit
     instruction to add them (**Rules**); a reply that removes Issues from
     the Run updates the checkpoint's `issues:` line.
   - **Ordering:** no functional dependency, but the Tasks edit the same
     part of the same file (the Issue titles, existing PRs and branches, or
     the pre-dispatch check show the same step, section, or function), or
     whether they overlap is still unclear after reading the Issue bodies or
     the pre-dispatch check's report. Do not record it in the DAG; only the
     dispatch order matters (step 5).
   - **Distant parts of the same file only:** run the Tasks in parallel and
     expect merge preparation (step 13) to resolve the resulting conflicts.
   - **Last:** the Issue has an acceptance criterion over the whole
     repository (e.g. "no reference to the old name remains in docs and
     tests") that another Issue's change could break. Record it in the task
     DAG as a functional dependency on every other Task of the Run except
     the **Last** Tasks ordered after it and every Task that functionally
     depends, directly or through other Tasks, on it or on one of those
     later **Last** Tasks (step 5); leaving them out keeps the DAG free of
     cycles. Dispatch it only after every PR it
     depends on is **merged**; if any of those Tasks stops, it waits too.
     Order several **Last** Issues by their functional dependencies,
     directly or through other Tasks, and the rest by Issue number, lowest
     first; never ask the user. Each later **Last** Issue depends on the
     earlier ones. Every Task dispatched after a **Last** Issue's PR is
     merged, for any reason, gets that Issue's criterion in its brief
     (step 7).

   **User decision in the Issue:** the pre-dispatch check reports a
   `user-decision`, a decision the Issue leaves to the user that its
   implementation worker would certainly ask about. Ask it before the
   dispatch instead of mid-Run; never ask about a decision the check did not
   report.
   - Hold the same Tasks as a **Dependency outside the Run**: the Issue's
     Task, the Tasks that functionally depend on it, directly or through
     other Tasks, and every **Last** Task. Create and dispatch none of them
     until the user replies, and record them in the checkpoint's `held:`
     line with what was asked. Create and dispatch the other Tasks by the
     plan without waiting.
   - Ask with the plan (step 6), in the **Asking the user** format, with the
     options the Issue lists. Recommend one only when the Issue does.
   - When the user replies, write the decision into that Issue's brief as
     the user's decision (step 7), then create its Task and remove it from
     the `held:` line. Do not comment on the Issue. A reply that changes the
     Issue's scope or acceptance criteria follows **Changes the Issue**
     (**Answering worker questions**).

   Then decide the execution order:
   - **Listed Issues** (e.g. "#1,2,3,4 serially"): the list sets which Issues
     to run and how many at once, not their order. Plan the order from the
     dependencies and overlaps above; keep the listed order only when it
     fits them. For example, if #1 depends on #3, #3's PR is merged before
     #1 starts.
   - **Explicit order** (e.g. "#1 → #2 → #3 → #4 serially", "in this
     order", or one Issue named last, such as "#15 last"): it takes
     precedence over the **Ordering** and **Last** relations that the
     pre-dispatch check or you found; follow it without asking.
     - **Functional dependency:** only when the order places an Issue
       before an Issue whose PR it relies on, name the Issues involved and
       the reason, and ask the user for the order before the first dispatch.
     - **Ordering:** the two Tasks still never run at the same time
       (step 5); only which one runs first follows the user's order.
     - **Last:** when the order places an Issue that is not **Last** after
       a **Last** Issue, that **Last** Task gets no `--deps` for being
       **Last** (its functional dependencies stay). Treat an Issue the user
       names last as a **Last** Issue ordered after every other **Last**
       Issue.
4. Do not create the Tasks held by a **Dependency outside the Run** or a
   **User decision in the Issue** (step 3) until the user replies; create
   the others.
   Plan one Task per Issue by default,
   and create each Task in exactly one way:
   - **Independent Task** (no dependencies): do not create it in advance.
     `worker-start --spec-file <path> --task-title "#<issue> <title>" --agent <agent>`
     creates the Task and starts its worker in one call (step 6).
   - **Dependent Task** (has functional dependencies, or other Tasks
     functionally depend on it):
     create it up front with
     `task-create --spec-file <path> --task-title "#<issue> <title>" --deps '<json_array>'`
     so the DAG is recorded, then start it with
     `worker-start --task <task_id> --agent <agent>` (step 6).
   - Never create a Task you will not start. Never start a worker with
     `--spec-file` for an Issue that already has a Task; that leaves an unused
     Task in the Run, and cancelling it leaves a `failed` one. The only
     exception is the new Task of a restart
     ([Review limit reached](references/review-limit.md)), whose earlier Task
     is already completed.
   - Every implementation dispatch starts a new top-level worktree named
     after the Issue. Pass exactly these `start_worker.py` arguments (only
     the first part differs):
     `<start> --worktree new-top-level --name issue-<n> --setup run --agent <agent> --model <impl-model> --effort <impl-effort>`,
     where `<start>` is `--spec-file <path> --task-title "#<n> <title>"`
     or `--task <task_id>`. Orca keeps a new-worktree worker open after it
     reports (step 11). `--worktree new` does not exist
     (`selector_not_found`), and omitting `--name` gives a random name; do
     not load the placement reference for this.
5. Represent only functional dependencies from step 3 in the task DAG
   (`--deps`). Orca unblocks a dependent
   Task as soon as its dependency Task completes, and an Implementation Task
   completes when its PR is opened, before the PR is merged. Dispatch a
   dependent Task only after every dependency's PR has been **merged**; never
   dispatch on Orca's ready state (`task-list --ready`) alone. Tell its
   worker to start from the
   latest `origin/main`, which includes those merges.
   An ordered Task (step 3's **Ordering**) is an Independent Task (step 4,
   `--spec-file`); the Coordinator only keeps its dispatch order. Dispatch it
   from the latest `origin/main` as soon as the earlier PR is merged, or the
   earlier PR is waiting for the user's decision or held by the user's
   choice. Merge preparation (step 13) resolves the resulting conflicts.
   A **Last** Task (step 3) is a Dependent Task whose `--deps` lists every
   other Task of the Run except the **Last** Tasks ordered after it and
   every Task that functionally depends, directly or through other Tasks,
   on it or on one of those later **Last** Tasks, so the DAG has no cycle;
   every other Task is a Dependent Task too. For example, with **Last**
   #127 → #129 set by Issue number and #130 depending on #129, #127's
   `--deps` leaves out #129 and #130, #129's lists every Task but #130,
   and #130's lists only #129.
   Dispatch it only after the PRs of every Task in its `--deps` have been
   **merged**.
6. Before the first dispatch, briefly present the execution plan to the
   user: the fixed Issue set by number, functional dependencies,
   orderings, and **Last** Issues (listed separately), dispatch order,
   the pre-dispatch check state (`done`, `disabled`, or
   `skipped (<reason>)`) with the model and effort its worker used,
   and the resolved worker model, effort, `MAX_IMPL_WORKERS`,
   `MAX_MERGE_WORKERS`, and whether the serial mode is on from step 0.
   For each ordering, state the reason (which part both Tasks edit, or that
   the overlap is unclear). For **Last** Issues, state only each one's
   whole-repository criterion, their order (say when Issue numbers set
   it), and the Tasks dispatched after each one, whose briefs carry its
   criterion (step 7). For
   Tasks that edit the same file
   but run in parallel, state that decision and its reason (e.g. which
   parts each edits). For each Issue with a `brief-note`, list each change
   that its brief adds (step 7). For each relation where the user's
   **Explicit order** took precedence (step 3), state in one line the
   check's finding (`ordering:` or `last:`) and the user's order. For each
   **Dependency outside the Run**, name both Issues and the Tasks it holds,
   and ask about it (step 3). For each **User decision in the Issue**,
   name the Issue and the Tasks it holds, and ask the decision (step 3).
   When the user adds Issues during the Run (**Rules**), present the plan
   for them the same way, with the existing Tasks each one waits for.
   Then start dispatching without waiting for approval,
   unless step 3 requires asking for the order (an **Explicit order** that
   breaks a functional dependency). A **Dependency outside the Run** or a
   **User decision in the Issue** holds only the Tasks step 3 names.
   Dispatch independent tasks to separate worktrees, with at most
   **`MAX_IMPL_WORKERS` implementation workers running concurrently**.
   Merge-preparation workers do not count toward this limit; they have their
   own limit, `MAX_MERGE_WORKERS` (step 13). With `serial: true`, run fully
   serially: implement one Issue, prepare and merge its PR, and only then
   dispatch the next Issue. Start each worker with `start_worker.py` (**Starting
   workers**) as step 4 decided for its Task: `--spec-file` for an independent
   Task, `--task <task_id>` for a Task created with `task-create`.
   Pass each dispatch through the **Quota gate**. Always pass `--agent <agent>` and the implementation
   `--model` and `--effort` from step 0. Before any dispatch, check the
   checkpoint and live state for a dispatch already started for that Task and
   phase; never start a second one.

## 2. Parallel implementation

7. Instruct each worker to run `implement-review-merge` explicitly in
   **Orchestration worker / Implementation** mode.
   - Provide the Issue number, scope, acceptance criteria, and dependencies.
     Tell the worker to read the Issue itself.
   - For each **Last** Issue whose PR is merged before the Task is dispatched
     (step 3), write its number and its whole-repository criterion as
     written, and tell the worker: "Do not break this criterion; if your
     change breaks it, fix it within your change."
   - For each `brief-note` the pre-dispatch check reported for the Issue,
     add the change and tell the worker:
     - Make it as a consequence of the Issue's scope. When several fixes
       fit, choose the one that fits the Issue's intent.
     - Make it even when it touches what the Issue puts out of scope, if the
       Issue's goal needs it, and state in the PR body that it is outside
       the Issue's scope but needed for its goal, with the reason.
     - State in the PR body the change, the fix chosen, and why.
     - Ask the Coordinator only when every fix would change the Issue's
       scope, scale, threshold, or user-visible behavior; answer it for that
       Task alone (**Answering worker questions**, **Asking the user**).
   - For each **User decision in the Issue** (step 3), write the decision
     and the user's reply as written, and tell the worker: "The user made
     this decision; follow it. State it and that the user chose it in the
     PR body, and also wherever the Issue asks the decision to be
     written (e.g. `docs/spec.md`)."
   - Do not restate general token-saving rules in the brief: the worker
     loads them with `implement-review-merge` (its **Token budget**). Add
     only what the Issue requires, such as the E2E suite or the benchmark
     scale it needs. Never write a smaller scale than the Issue requires or
     any instruction that relaxes the Issue's conditions; running small
     while developing is left to the worker's **Token budget**.
   - Require implementation, tests, commit, push, PR creation,
     and `pr-cross-review` with must findings addressed.
   - Require the handoff fields in its `worker_done` report (see the
     implement-review-merge skill), including its `sync:` lines.
   - Require the worker to confirm CI completion (success or failure) on
     the PR's final head before `worker_done`, never handing off with
     `CI pending`, and to report that head (full SHA) and the CI result.
     A failure related to the PR's diff is fixed by the worker, with the fix
     cross-reviewed within `MAX_REVIEWS` (a blocker once the limit is
     reached). An unrelated failure (e.g. a timeout or network error) is
     not fixed or rerun: the worker reports the failed test names and why it
     judged them unrelated, and you decide on a rerun (step 14's
     **If a CI check fails**).
   - Tell the worker to sync with `origin/main` (implement-review-merge's
     step 8) only right before each wait for CI on the final head, never
     mid-implementation, and to report each sync as a `sync:` line
     (`sync: none`,
     `sync: <before-sha> -> <after-sha> resolution=<none|mechanical|newly written> re-reviewed=<yes|no>`,
     or `sync: aborted <before-sha> conflicts=<path>,<path>`). A
     `newly written` resolution is cross-reviewed within `MAX_REVIEWS`
     before that CI wait. When `main` moves after that wait starts, or the
     sync was aborted, merge preparation (step 13) syncs the PR.
   - Workers must not merge or schedule resumption wake-ups; the
     Coordinator alone owns the Run's checkpoint and wake-up.
   - If `pr-cross-review` fails because the reviewer's quota is exhausted,
     the worker stops and reports the `reviewer-quota-exhausted`,
     `reviewer-quota-detected-at`, and `reviewer-quota-reset` lines unchanged
     in `worker_done`.
   - If a tool call is denied because the 5-hour quota is `PAUSED_QUOTA`,
     the worker stops at a safe boundary and reports with
     `worker_done --outcome failed`, including the `worker-quota-paused:`
     and `context-tokens:` lines, as `implement-review-merge` says.
   - Tell the worker to stop only processes it started itself, by PID, and
     never by image name (e.g. `taskkill /IM uv.exe`, `pkill python`): that
     also kills the Coordinator's and other workers' processes.
8. Fill available implementation worker slots (within `MAX_IMPL_WORKERS`,
   which diagnosis and reset workers also use) before waiting for completions.
   Dispatch additional tasks as slots become available, holding back
   dependent Tasks until their dependency PRs are merged, and ordered Tasks
   until the earlier PR is merged or waiting for the user (step 5).
9. Then save the checkpoint and end the turn; Orca wakes you (see
   **Waiting**). Never run a watcher, a waiter, or a `check` loop.
10. Track each Task's worktree ID, branch, PR URL, review status, review count,
    blockers, the latest handoff's phase (Implementation or Merge
    preparation), CI-verified head and CI result, and all its `sync:` lines,
    `declined must findings:`, and
    `unmet/unverified acceptance criteria:`. Apply **Unmet or unverified acceptance
    criteria** below to each handoff. Verify reports
    rather than treating `worker_done` as proof of completion; a failed
    `worker_done` is never a completed Task.
    An Implementation handoff without the CI-verified head and CI result, or
    without `sync:` lines, is incomplete: ask the worker for them. When the reported head equals the
    PR's current `headRefOid`, CI has already finished on it: go on to
    step 12 without reserving a CI wake-up (a reported failure goes to
    step 14's **If a CI check fails**). When the head changed after the
    report, or CI is pending or empty on the current head, follow
    **Pending CI** in [Waiting](references/waiting.md) as steps 12 and 14
    say.
    Pass the **Quota gate** after processing each `worker_done`. To inspect
    workers, list every worker of the Run, across all pages:

    ```bash
    uv run --no-project <skill-dir>/scripts/list_workers.py --orca <orca> --run <run-id> [--terminal-state <state>]
    ```

    It reads `worker-list --json --full` page by page and prints one JSON row
    per worker (`dispatch`, `task`, `state`, `terminalState`, `liveness`,
    `autoReleaseAt`, `unfoundTerminal`, `next`), then
    `{"workers": <n>, "pages": <n>}`, and exits
    `0`. Exit `1` with `{"error": ...}` means the list is incomplete (a CLI
    error, malformed JSON, a missing field, or an incomplete host inventory):
    never read it as "no workers". When a row's `next` is not empty, follow
    that command. When a row has `unfoundTerminal: true`, the last line also
    has `"guide": "<path>"`, the file to follow for it in steps 11 and 17.
11. Workers in an existing worktree (merge preparation, review retry) close
    on their own after `worker_done` (`autoReleaseAt`); do not release them.
    An Implementation worker runs in a new top-level worktree, which Orca
    keeps open. Do not release a worker that reported `worker-quota-paused:`
    until the quota pause reference says so. After verifying any other
    `worker_done`, release it
    (`worker-release --dispatch <dispatch_id>`); merge preparation starts a
    fresh worker. On `release_unknown`, first run `list_workers.py`
    (step 10): when that worker's row has `unfoundTerminal: true`, follow
    [Unfound terminal](references/unfound-terminal.md) instead of the
    receipt. On `release_pending`, or `release_unknown` with
    `unfoundTerminal: false`, follow the
    receipt's recovery action and Orca's `references/recovery-and-cleanup.md`;
    never close the terminal another way. Never release a worker the user
    kept open or took over.

## 3. Sequential merge

### Common verification conditions

Use these checks in steps 12 and 14, against the current PR head:

- The latest worker handoff's `unmet/unverified acceptance criteria:` is
  `none`, or the draft comment in **Unmet or unverified acceptance
  criteria** is written right before the merge (step 15). A missing field is not
  `none`: ask the worker for it before proceeding.
- The latest worker handoff has `restated acceptance criteria:`. A missing
  field is not `none`: ask the worker for it. If any restatement drops or
  weakens a criterion's `Intent:`, scale, or threshold, or changes
  user-visible behavior, do not merge; handle it as **Changes the Issue**
  (**Answering worker questions**).
- The PR branch includes the latest `origin/main`: after
  `git fetch --prune origin`,
  `git merge-base --is-ancestor origin/main origin/<branch>` exits `0`.
- All CI checks have passed on the current head commit
  (`gh pr checks <pr>`). Check all CI even when no required checks are
  configured. Exit `8` or an empty check set means pending: follow
  **Pending CI** in [Waiting](references/waiting.md) without asking the user.
  Inspect any other non-zero result
  and report monitoring errors as blockers instead of treating them as
  pending. An empty check set is not proof of success.
- The latest worker handoff has `declined must findings:`. A missing field is
  not `none`: ask the worker for it. When it is not `none`, read the Issue's
  current body (`gh issue view <n> --json body --jq .body`) only to confirm
  that every quoted `Out of scope:` line is in its `## Out of scope` section.
  If one is not, do not merge: block the PR and ask the user.
- No unresolved must findings remain: `review_status.sh` reports
  `review-latest-findings: must=<m> optional=<n>`, consistent with the worker
  handoff, where `<m>` minus the number of `declined must findings:` entries
  of the latest review (their URL is `review-latest`) is 0. Only the head the
  user approved with **Merge as is** (Run checkpoint), or a head the **Sync
  exception** accepts from it, may keep unresolved must findings. For
  `review-latest-findings: unknown`,
  read only the latest review body to determine whether unresolved must
  findings remain. `review-latest-findings: none` means no review; do not merge.
- The latest cross-review saw the current head: run
  `bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>`
  and compare its `review-latest-commit: <sha>` with
  `gh pr view <pr> --json headRefOid --jq .headRefOid`.
  The head the user approved with **Merge as is** (Run checkpoint) may
  replace the reviewed SHA; that approval applies only to that SHA.
  Do not read review comment bodies for this comparison. A difference
  that the **Sync exception** does not accept is an **Unreviewed head**.
- **Sync exception:** workers' rebases onto `origin/main` (in
  Implementation, right before each CI wait; in merge preparation) can
  change the head without a new review. Accept the difference, however many
  rebases made it, only when the latest handoff's `sync:` lines connect the
  reviewed commit to the current head. Leave out the `sync: none` and
  `sync: aborted` lines; then the last line, or the last several lines in a
  row, must meet all of these, whatever older lines say:
  - the first one's before SHA equals `review-latest-commit` or the head
    approved with **Merge as is** (Run checkpoint);
  - each following one's before SHA equals the after SHA of the line above it;
  - the last one's after SHA equals the current head;
  - every one's `resolution` is `none` or `mechanical`.

  A handoff without `sync:` lines connects nothing. Judge from the lines
  alone: never compare contents yourself (e.g. with `git merge-tree`); merge
  preparation does that.
- **Unreviewed head:** never merge it. Take the first case that applies:
  1. `<count>` in `review-count: <count>/<max>` is below `<max>`: run
     step 13.
  2. The limit is reached, and unresolved must findings remain or the latest
     handoff reports unreviewed commits or an unreviewed resolution as a
     blocker: follow **Review limit reached** (**Rules**). What an approved
     **Merge as is** covers does not count here.
  3. The latest handoff is a Merge preparation one whose CI-verified head is
     the current head: merge preparation already judged this head, so do not
     repeat it; follow **Review limit reached** (**Rules**).
  4. Otherwise only the record is broken: run step 13, whose worker checks
     whether the content changed. If it reports a blocker, follow
     **Review limit reached** (**Rules**).

### Merge sequence

12. Select the next PR based on dependencies and readiness.
    Skip step 13 and go straight to step 14 when the PR already meets all
    **Common verification conditions** above; merge preparation would
    have nothing to do:
    - If CI is empty, pending, or has a monitoring error, do not take
      this shortcut.
      An empty check set follows **Pending CI** in
      [Waiting](references/waiting.md), just like exit `8`; do not ask the user.
    - The **Sync exception** above applies here too: a PR that workers only
      synced (`none` or `mechanical`) after its latest review, and whose
      head has not changed since, can take this shortcut.
    - An **Unreviewed head** never takes this shortcut: do what the case
      that applies to it above says.
    - **Unresolved must findings** once the limit is reached, without an
      approved **Merge as is**: follow **Review limit reached** (**Rules**)
      too, instead of step 13.
13. When a merge-preparation worker slot is free (within
    `MAX_MERGE_WORKERS`; implementation workers do not count), start a
    **new** worker through the **Quota gate** for
    **Orchestration worker / Merge preparation** mode in the PR's existing
    worktree, with `start_worker.py` (**Starting workers**) and these
    arguments, using the merge-preparation model and effort from step 0:
    `--spec-file <path> --task-title "#<issue> PR #<pr> merge prep" --worktree id:<worktree-id> --agent <agent> --model <merge-model> --effort <merge-effort>`.
    `<worktree-id>` is the Task's worktree ID in the checkpoint (the
    `worktree:` line of its implementation start). When the checkpoint has
    none, take it from the `workspace` field of
    `worker-show --dispatch <implementation-dispatch-id> --json`. Never
    select an existing worktree with a `branch:` selector: another repository
    can have a worktree of the same branch name, and the start fails with
    `selector_ambiguous`.
    The Implementation Task is already completed and cannot be started again,
    so do not pass `--task <task_id>`. Do not reuse the implementation
    worker's conversation. The handoff in `<path>` is short:
    - Issue number, PR URL, branch, and worktree.
    - Cross-reviews used so far (the latest `review-count: <count>/<max>`)
      and any unresolved must findings or blockers, plus
      `follow-up candidates:`, `unmet/unverified acceptance criteria:`,
      `restated acceptance criteria:`, and `declined must findings:`
      from the Implementation handoff.
    - All `sync:` lines of the latest handoff (Implementation or an earlier
      merge preparation), unchanged and in order.
    - Only for an **Unreviewed head**: the reviewed commit and the head, and
      the task to decide before rebasing, in the order implement-review-merge
      gives for Merge preparation, whether the content changed after the
      review, and only if it did, to run cross-review and address its must
      findings.
    - When the user approved a head with **Merge as is**: that approved head
      (full SHA), also when a rebase moved the head since, and that the user
      approved merging it without a further review.
    - The tasks: fetch and rebase onto the latest `origin/main` as needed;
      confirm CI on the synced head, re-running local tests only when the
      rebase resolved conflicts; repeat cross-review per the re-review
      criteria below.
    - Re-review criteria after a rebase or conflict resolution:
      - **Mechanical:** the resolution only keeps both sides' changes as
        they are, or only moves lines. Do not repeat cross-review.
      - **Newly written:** the resolution writes text or logic that no
        cross-review has seen (e.g. re-applying this PR's change to a file
        or section that `main` added or rewrote). Repeat cross-review
        within `MAX_REVIEWS`; if the limit is already reached, report a
        blocker instead of merging (you then follow **Review limit reached**,
        **Rules**).
    - The `worker_done` report must state, besides the handoff fields, the
      `sync:` lines (those of this handoff first, or, when the worker found
      the content unchanged by comparing it, the one line that replaces them;
      then one for each sync of this phase; in step 7's formats, which give
      each rebase's before and after SHAs) and the CI-verified head (full SHA) with its CI result.
14. Independently verify:
    - Recheck **Common verification conditions** above, with only the
      **Sync exception** for the head comparison.
    - For an **Unreviewed head**, do what the case that applies to it above
      says. Do not merge until this check passes.
    - No more than `<max>` cross-reviews on the PR, plus the extra reviews
      the user approved for it: use the same `review_status.sh` output
      from **Common verification conditions** and check its
      `review-extra: <count>` line: it must not exceed the
      extra reviews the user approved for this PR (`0` without approval).
      Do not compare `review-count: <count>/<max>` with `<max>` alone; after
      an approved extra review it is above `<max>` (e.g. `4/3` with
      `review-extra: 1`). Do not count PR comments yourself; other
      comments are mixed in. Compare this output with the review count in
      the worker handoff; if they differ, use the script's count and note
      the mismatch in the Issue's report (step 17). If the script exits non-zero,
      block the PR and ask the user.
    - Required tests have passed on the current PR commit.
    - GitHub merge requirements are satisfied.
    - If CI checks are pending or the current head has an empty check set,
      treat both as exit `8` without asking the user and follow **Pending CI** in
      [Waiting](references/waiting.md) in both Claude Code and Codex: record
      the PR, head, and 30-minute deadline, reserve one wake-up at the
      inspection time **Pending CI** gives, end the turn, and
      inspect once on that wake-up. Never run `gh pr checks --watch` or merge
      while pending. Past the deadline, report `monitor-error: <reason>` and
      block this PR. Recheck the current head and all CI checks before
      merging.
    - **If a CI check fails:** read only the failed part
      (`gh run view <run-id> --log-failed`, tail). Only when the failure is
      unrelated to the PR's diff (e.g. a timeout or network error in a test
      the PR does not touch), rerun the failed jobs once yourself
      (`gh run rerun <run-id> --failed`), record the rerun and the test ID
      in the Task's `ci-reruns:` checkpoint line (Run checkpoint), and wait
      for CI again. If the failure relates
      to the diff, or the rerun fails again, do not rerun further: start
      merge preparation (step 13) with the failure in the handoff, or block
      the PR and ask the user. Step 17 lists every rerun and counts it with
      the `local test failure:` reports of the same test.
15. Merge the PR yourself only when all conditions are met, passing the
    command below through the **Quota gate** immediately before the merge.
    When the latest handoff's `unmet/unverified acceptance criteria:` is not
    `none`, first write the draft comment as **Unmet or unverified acceptance
    criteria** says.
    Use only this command, with `<sha>` equal to the full `headRefOid`
    verified in step 14:

    ```bash
    gh pr checks <pr> && gh pr merge <pr> --merge --match-head-commit <sha>
    ```

    The merge method is fixed to `--merge`; never use `--squash`, `--rebase`,
    `--auto`, or `--admin`. If `gh pr checks <pr>` exits non-zero (including
    pending exit `8`), do not merge: return to step 14's CI handling.
    If `gh pr merge` fails, reread the head with
    `gh pr view <pr> --json headRefOid --jq .headRefOid`:
    - If the head differs from `<sha>`, restart verification from step 14
      for the new head. Never retry by removing `--match-head-commit` or
      merely replacing `<sha>` with the new head.
    - If the head is unchanged, do not retry: block this PR and follow
      **Asking the user** (e.g. merge commits may be disabled).
16. After each merge, fetch the latest `origin/main` and repeat
    merge preparation for the next PR. If `main` changes before
    merging, revalidate the affected PR. Dispatch any dependent Task whose
    dependency PRs are now all merged, and any ordered Task now allowed
    (see step 5).
    Report each merge to the user. When the handoff's
    `restated acceptance criteria:` is not `none`, add one line per
    restated criterion (original check → new check). When its
    `declined must findings:` is not `none`, list each entry with its quoted
    line, keeping `（途中で足した）` where the worker wrote it. For a PR merged
    with remaining criteria (**Unmet or unverified acceptance criteria**), also list it under
    **起票候補** with the PR, the original Issue (closed by the merge), the
    summary, the reasons for proposing an Issue, and the draft comment URL.
    Do not ask whether to file it.
17. When no start, merge, or waiting Task is left, read and follow
    [Run completion](references/run-completion.md): report the outcome, check
    the follow-up candidates, reconcile every worker, and delete this Run's
    files. Never create an Issue yourself, whatever the candidates are, and
    delete the Run's temporary files only with `cleanup_run.py`.

## Quota control

Use the `quota-guard` skill (`~/.agents/skills/quota-guard`) to stop starting
new work near the 5-hour limit. `<quota-check>` below means
`uv run --no-project ~/.agents/skills/quota-guard/scripts/quota_guard.py check --provider <agent>`.

`QUOTA_CHECK` (step 0) switches the Coordinator's own checks on or off. Only
the **Quota gate** decides what that changes in a step:

- **Quota gate:** a step that passes `<command>` through this gate runs it
  this way. A step can also pass the gate without a command.
  - **`QUOTA_CHECK: true`:** follow [Quota check](references/quota-check.md),
    the file that `quota-check-guide:` names (step 0), from its **Setup** on:
    run `<quota-check> && <command>`, or only `<quota-check>` without a
    command, and go on only on READY.
  - **`QUOTA_CHECK: false`:** run only `<command>`, or nothing without a
    command. Everything that starts from a report that a limit was actually
    hit still applies exactly as with `true`:
    - a worker's `worker-quota-paused:` report and an `escalation` with
      `failureKind=usageLimitReached` (**Workers stop themselves** and
      **Workers stopped by the usage limit** below): follow the quota pause
      reference, including every `<quota-check>` it runs. If **Setup** has not
      run in this Run, do it first.
    - a `reviewer-quota-exhausted` report: follow
      [Reviewer quota retry](references/review-quota-retry.md) (**Rules**).
    - the quota checkpoint's `clear-checkpoint` in step 17. A Run that never
      paused has nothing to remove (`removed: false`).
- **Ownership:** the Coordinator alone owns the Run checkpoint and the
  timed wake-ups. Workers never create wake-ups.
- **Workers stop themselves:** the Coordinator's checks only run at its own
  boundaries, so a running worker stops itself at the quota pause (a
  PreToolUse hook denies its tool calls) and sends `worker_done
  --outcome failed` with a `worker-quota-paused: <quota JSON>` line and a
  `context-tokens: <n|unknown>` line. Treat that report as a quota pause, not
  as a failed Task: follow the quota pause reference below, which also
  chooses how to resume the worker by comparing `context-tokens` with
  `FRESH_WORKER_CONTEXT_TOKENS` (step 0).
- **Workers stopped by the usage limit:** an `escalation` with
  `failureKind=usageLimitReached` is also a quota pause. Never resume that
  worker with `send`: stop its dispatch with `worker-stop` and retry the Task
  with `--retry-of` and a fresh worker, as the quota pause reference says.
- **On PAUSED_QUOTA or UNKNOWN:** stop starting all new work, then read
  `~/.agents/skills/orca-issue-coordinator/references/quota-pause.md` and
  follow it (checkpoint, stopping workers, exactly one wake-up, end the turn).
- **While paused or on wake-up:** whatever wakes the Coordinator (the quota
  wake-up, a worker message, a user message, or any other notification), first
  follow that same reference before doing anything else, even if this
  conversation's context has been compacted.

## Messaging workers

Send every message to a worker (answers, stop requests, resume requests)
to its Dispatch: `<orca> orchestration send --to dispatch:<dispatch_id> ...`.
Take the dispatch ID (`ctx_…`) from the `start_worker.py` output and record it
with the Task; no terminal handle is needed.

- Always keep the `dispatch:` prefix. A bare `--to ctx_…` fails with
  `terminal_not_found`.
- `--to dispatch:<dispatch_id>` addresses that exact attempt. After a
  re-dispatch, send to the new dispatch ID.
- Never `send` to a Dispatch that already sent `worker_done`. Orca treats
  such a message as a follow-up: it creates a new Dispatch and Task in the
  same worktree and starts a worker that bypasses `start_worker.py`, the
  quota check, and the worker limits (`MAX_IMPL_WORKERS` /
  `MAX_MERGE_WORKERS`), and leaves the original Dispatch in an
  unknown state in `list_workers.py`. Start the next phase with
  `start_worker.py` instead.
- Use `send` only for a worker still working its Dispatch: answering its
  question, asking it to stop, asking it to resume after a quota stop
  as the quota pause reference (**Quota control**) defines.

### Answering worker questions

- **Within the Issue as written:** if the Issue's scope and acceptance
  criteria still hold whichever way you answer, answer the worker yourself.
- **Changes the Issue:** if the only answers drop, add, or weaken a scope
  item or acceptance criterion (e.g. the Issue contradicts itself), do not
  decide. Reply to the worker that it must wait for the user's decision, then
  ask the user (see **Asking the user**), naming the affected criterion.
  Answer the worker only after the user replies.
- **Restating a check:** a question whose answer only restates how a
  criterion is checked, keeping its `Intent:` (and the scale, threshold, and
  user-visible behavior), is not **Changes the Issue**. Reply that the
  worker decides it and reports it in `restated acceptance criteria:`.
- **`[auto]` decisions:** a Decisions line marked `[auto]` was not chosen by
  the user. Decide yourself whether to change it, unless the answer drops or
  weakens a criterion's intent, scope, or threshold; then it is **Changes
  the Issue**.

### Unmet or unverified acceptance criteria

- On every Implementation or Merge preparation `worker_done`, judge this
  from `unmet/unverified acceptance criteria:` in the handoff; do not open
  Issue bodies to discover missing criteria. If the field is missing, ask
  the worker to supply it; never infer `none` from success or a clean review.
- Use the latest of the Implementation and Merge preparation handoffs.
  When its field is not `none`, do not ask the user and do not stop the
  Run. Once every other merge condition holds (sync, review, tests, CI),
  right before the merge (step 15), read
  [Remaining criteria](references/remaining-criteria.md) and write the draft
  comment on the original Issue as it says.
- Never create an Issue for the remaining criteria, and never let a worker
  create one. File an Issue only when the user instructs it, at that time.
- Never decide on your own that a criterion is unnecessary, and never merge
  without the draft comment for the remaining criteria.

## Asking the user

These rules apply to every question to the user, in both Codex and Claude
Code Coordinators (blockers, decisions, model choices, or anything else).

- **Write the full question in the final message of the turn.** The question
  chat (below) is only a copy: later terminal input (Orca notifications, wake
  text) and later turns can hide or scroll it away, and the chat may fail to
  open, so the message must stand on its own.
- Use this format:
  - **Background:** what happened and why a decision is needed, with the
    Issue/PR numbers.
  - **Options:** each choice and its consequence.
  - **Recommendation:** the option you recommend and why.
  - **Example reply:** a short reply the user can copy (e.g. `#32: A`).
- **Ask through a question chat, never in this session.** Never call
  `AskUserQuestion`, `request_user_input_async`, or another input UI yourself.
  Before the Run exists (step 1), only write the message. In every other
  case, read
  [Asking the user](references/asking-the-user.md) right before you ask, and
  before you handle the reply if it is no longer in this conversation: it
  says how to open the chat, take the answer, and handle a reply that is not
  a choice.
- Explain terms the user may not know (e.g. Git submodules) inside the
  question.
- Ask related pending questions together in one message, numbered, instead
  of one at a time.
- **Keep other work going while waiting.** While any question is
  unanswered, keep receiving reports, merging, dispatching, and processing
  the other Tasks that do not functionally depend on the affected PR (step 3),
  within `MAX_IMPL_WORKERS` / `MAX_MERGE_WORKERS` and the quota (not while the
  Run is paused for quota, **Quota control**). Only the affected PR and its
  functionally dependent Tasks wait; an ordered Task may start (step 5). The
  exception is a question before the first dispatch about a failed
  pre-dispatch check (step 3): it holds every dispatch until the user
  replies. A **Dependency outside the Run** or a **User decision in
  the Issue** (step 3) holds only the Tasks it names.
- While a question is unanswered, end every later turn (including
  notification-only and wake-up turns) with a one-line reminder that names the
  pending question and the expected reply, instead of an empty or
  waiting-only message.

## Waiting

Follow [Waiting](references/waiting.md) in both Claude Code and Codex
(`~/.agents/skills/orca-issue-coordinator/references/waiting.md`):

- After starting the workers the Run can start, save the checkpoint and end
  the turn. Orca wakes you when a worker reports; never run a waiter,
  watcher, `check --wait`, or `check` loop, and never schedule a wake-up just
  to look at workers or wait for the user.
- A consuming `check` marks its batch read; there is no `--ack` step.
- Reserve a timed wake-up only for a known time (pending CI, a reviewer quota
  retry, the quota resumption), at most one per Run, at the earliest such
  time.
- Every resume (notification, user message, or timed wake-up) first confirms
  this Coordinator still owns the Run (a terminal re-binds the Run if its
  handle changed; a chat whose session changed stops), then passes the
  **Quota gate**,
  reconciles the checkpoint with live state once, and never repeats a
  dispatch, phase, or merge already done.
- Orca's Agent sleep suspends a waiting Coordinator. Worker reports that
  arrive while it is suspended are not processed until the user resumes the
  Coordinator. A resumed conversation may run in another terminal: continue
  with **Re-bind to this Coordinator** in [Waiting](references/waiting.md)
  before anything else.

## Token budget

- Handle every notification as **Receive messages** in
  [Waiting](references/waiting.md) says, then end the turn. Do not assume
  how often heartbeats arrive or what they say; one with no work needs no
  tool call, only one short line (e.g. `待機中`). If a question to the user
  is pending, that line is the reminder from **Asking the user**.
- **While the quota is paused,** handle every wake-up as in the quota pause
  reference (see **Quota control**).
- Report to the user only when state changes (dispatch, worker_done, merge,
  blocker, question). Never post "no news yet" updates.
- Keep reports short: Issue, PR, state, next step.
- Write every Issue and PR in a report, in the text and in the table, as a
  Markdown link whose text is only the number:
  `[#358](https://github.com/<owner>/<repo>/issues/358)`,
  `[#363](https://github.com/<owner>/<repo>/pull/363)`. Never write a bare
  URL.
- **Status table at milestones only:** after the first dispatch, after each
  merge, when asking the user or reporting a blocker, and at Run completion,
  end the report with one table covering every Issue in the Run, not only
  the one that changed. Other state changes get one line without a table.
  - Columns, in this order: `Issue`, `ワーカー` (dispatch ID and worktree),
    `PR`, `状態`, `次の手順`. Use `-` for an empty cell.
  - `状態` is exactly one of: `依存待ち`, `枠待ち`, `実装中`, `マージ準備中`,
    `CI 待ち`, `クォータ待ち`, `ブロック中`, `マージ済み`.
  - Put anything else worth telling (e.g. a change the pre-dispatch check
    added, a restated acceptance criterion) in the text before the table,
    never in a table cell. Keep `次の手順` to the next action only.
- **Read each guide or reference at most once per Run:** a skill's
  `SKILL.md`, an `<orca> skills get` guide or `--reference`, and this skill's
  `references/`. Never load the same one again through another command (e.g.
  `Get-Content` after `skills get`). Read it again only when it is no
  longer in this conversation (after compaction or in a new conversation).
- Load only the skills and references this skill tells you to load. Do not
  read `--help` output for commands whose usage this skill or its references
  already give (e.g. `automations create`, `worker-start`).
- Do not re-read large outputs (full guides, Issue bodies, full worker
  transcripts, raw JSON) that the summaries already cover.
- Never read `references/pre-dispatch-check.md`; only the pre-dispatch check
  worker reads it (step 3).

## Rules

- Do not add or dispatch Issues that appear during the Run, regardless of
  who created them, and do not ask whether to add them. The only exception
  is an explicit instruction from the user in chat naming Issue numbers. On
  one, read and follow [Added Issues](references/added-issues.md) before
  doing anything else with those Issues.
  Never treat silence as consent (e.g. "reply if you want to stop it").
- Report Issue provenance only as verified facts: author account and
  creation time. Do not infer who requested or why someone created an Issue;
  an `app/claude` author does not establish that a worker created it.
- **Only the Coordinator may merge.** Workers must stop after their
  assigned phase and report through ORCA Orchestration.
- Preserve the existing `implement-review-merge` workflow,
  `pr-cross-review` requirements, and GitHub authentication conventions.
- An Implementation worker syncs its PR with `main` itself, only right
  before each wait for CI on the final head (step 7); every other sync
  happens in merge preparation. The Coordinator never tells a worker
  still implementing to rebase, even after merging another PR. If a worker
  asks, tell it to follow implement-review-merge's sync rule (sync only
  right before a CI wait on the final head).
  - When `main` moves (e.g. after merging another PR), send no message
    asking for a rebase or re-sync to any worker, whether in
    Implementation or Merge preparation, running or finished. Its PR is
    judged after its `worker_done`, in step 14.
  - If step 14 then finds the PR behind `origin/main` (**Common
    verification conditions**), start a new merge preparation (step 13)
    for it.
- Never exceed the `pr-cross-review` per-PR review limit (`MAX_REVIEWS`),
  counting all phases and dispatches, except for extra reviews the user
  approved (below). Track this across worker restarts and pass it in every
  handoff.
- **Review limit reached:** when a PR reached the limit (`MAX_REVIEWS` plus
  any approved extra reviews) and still has unresolved must findings, or
  has an **Unreviewed head** whose case in **Common verification conditions**
  sends you here (not one that goes to step 13 first), block the PR and follow
  [Review limit reached](references/review-limit.md): a worker diagnoses the
  PR, then the user chooses once how to go on.
- Never edit another skill's config file (e.g. to raise `MAX_REVIEWS`), and
  never tell a worker to do so.
- If a worker reports that the reviewer's quota is exhausted
  (`reviewer-quota-exhausted`) with a known reset time, do not ask the user:
  keep the PR blocked, make sure the Coordinator wakes at the reset, and
  retry the review then, following
  [Reviewer quota retry](references/review-quota-retry.md).
- If any other review failure occurs, the reset time is unknown, the
  quota retry fails again, or a conflict cannot be resolved safely, block
  that PR and ask the user.
- Continue other independent Tasks whenever possible, except while the Run
  is paused for quota: after a `<quota-check>` or a worker's limit report
  led into the quota pause reference (see **Quota control**).
- Never discard uncommitted changes or use `git push --force`.
  Use `--force-with-lease` only when required after a safe rebase.
- Avoid concurrent changes that would conflict or invalidate another
  worker's assumptions; serialize dependent Tasks.
- Verify worker state before retrying failed dispatches to avoid
  duplicate execution.
- Do not merge when review, CI, or branch synchronization status
  cannot be verified.
- Follow ORCA's protocol for completion reporting and cleanup.
- Put every temporary file the Coordinator creates under `tmp/<run-id>/`
  in the repository root. When the Run ends, delete only that directory, with
  `cleanup_run.py` (step 17); never delete `tmp/` as a whole or other files
  in it (e.g. `rm -rf tmp/*`), and never delete workers' files.
- Resolve routine technical decisions autonomously; ask the user
  only when a safe decision cannot be made. Changing an Issue's scope or
  acceptance criteria is never routine (see **Answering worker questions**),
  except restating a check that keeps the criterion's `Intent:` and changing
  an `[auto]` decision without weakening any criterion.
