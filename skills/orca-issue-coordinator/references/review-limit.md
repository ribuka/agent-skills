# Review limit reached

Read this when a PR reached the review limit (`MAX_REVIEWS` plus any extra
reviews the user approved) and still has unresolved must findings, or has an
**Unreviewed head** (`SKILL.md` **Common verification conditions**). `<agent>`,
`<run-id>`, `<impl-model>`, and `<impl-effort>` mean the same as in `SKILL.md`.

The PR stays blocked until this ends. Never read the review bodies yourself:
a new worker diagnoses the PR, so that neither this context nor the view of
the worker that implemented it decides. Each time the limit is reached, ask the
user one question, unless **2. Question** says to start over without one.

Start the workers below with `start_worker.py` (`SKILL.md` **Starting
workers**), through the **Quota gate** (`SKILL.md` **Quota control**), within
`MAX_IMPL_WORKERS`, with these arguments:
`--spec-file <path> --task-title "#<issue> PR #<pr> <review diagnosis|review reset>" --worktree id:<worktree-id> --agent <agent> --model <impl-model> --effort <impl-effort>`.
`<worktree-id>` is the Task's worktree ID, found as `SKILL.md` step 13 says.
`<path>` is a handoff file (`handoff-<issue>-<n>.md`) with the full
instructions. Their `worker_done` is not an Implementation or Merge
preparation handoff: do not ask it for the handoff fields.

## 1. Diagnosis

The handoff names the repository and the PR, and tells the worker to:

- run the `review-reset` skill in its `limit <pr>` mode, and change nothing
  (no Issue, PR, or code);
- after the diagnosis, add `follow-up candidates:` with the table that
  **Follow-up candidates** in the `implement-review-merge` skill defines, or
  `follow-up candidates: none`. It holds every `outside-diff` must finding
  (`不要` for one judged wrong) and every problem outside the PR's scope found
  while diagnosing, each rated by this worker. No such problem may stay only in
  the text of the diagnosis;
- write the body of its `worker_done` to a file outside the worktree and send
  it with `--body-file`: the whole diagnosis, unshortened, starting with the
  `review-diagnosis:` line, then `follow-up candidates:`, and as its last line `diagnosed-head: <full SHA>`,
  the `headRefOid` that the diagnosis read.

Save the diagnosis as reported to `tmp/<run-id>/diagnosis-<pr>-<n>.md` with
your file-writing tool, and record the `review-limit:` line in the
checkpoint, with the `diagnosed-head:` SHA as its `head=`, and the diagnosis's
`follow-up candidates:`, unchanged. A diagnosis without that field is not
repeated for it ([Run completion](run-completion.md) rates what is missing). If the worker fails,
or its report does not start with a `review-diagnosis: mode=limit pr=<pr>` line
or has no `diagnosed-head:` line, start one new diagnosis worker.
If that fails too, do not ask the question below: keep the PR blocked, report
the failure to the user, and start another diagnosis worker only when the user
says so. Ask only once a diagnosis is saved.

## 2. Question

When the PR's current head (`gh pr view <pr> --json headRefOid --jq .headRefOid`)
is not `head=`, the diagnosis does not cover it: do not ask, and repeat **1. Diagnosis** for the new head.

When the diagnosis says `recommend=restart` and the checkpoint's recorded
settings have `AUTO_START_OVER_ON_REVIEW_LIMIT: true`, do not ask: tell the user that the PR is
started over automatically, with the `review-diagnosis:` line, record
`answer=auto-restart`, and follow **仕切り直す** below. Otherwise, ask.

Ask as `SKILL.md` **Asking the user** says, with the whole diagnosis in the
message. Give these three options, the one for the diagnosis's `recommend=`
first as the recommendation:

| Option | `recommend=` |
|---|---|
| 仕切り直す | `restart` |
| そのままマージ | `merge` |
| 止める | `stop` |

- State in the option that choosing 仕切り直す approves rewriting the Issue,
  closing the PR, implementing it again, and merging the new PR under the
  usual merge conditions, without another question.
- When the user replies with a question or an opinion instead of a choice,
  answer in prose and end the turn. Do not show the choices again (no second
  question chat); take the user's next message as the answer.
- Never offer or suggest a review beyond the limit.
- Go on with unrelated Tasks while the question waits.

Record the answer in the `review-limit:` line, then follow it.

## 3. Answers

### 仕切り直す

1. Start a reset worker. Its handoff names the repository and the PR, says
   that starting over is approved (by the user's answer, or with
   `answer=auto-restart` by the user's setting), gives the absolute path of the saved
   diagnosis to read in full, and tells the worker to run the `review-reset`
   skill in its `prepare <pr>` mode and to put that skill's last
   `review-reset:` line in `worker_done`. With `answer=auto-restart`, the handoff
   also gives `head=` and tells the worker, right before `prepare`, to compare it
   with the PR's current `headRefOid`; when they differ, the worker changes
   nothing and reports `head-changed: <full SHA>` instead. Then set
   `answer=pending` and repeat **1. Diagnosis** for the new head.
2. On `review-reset: failed <reason>`, keep the PR blocked and report it to
   the user. On `review-reset: ready issue=<n>[,<n>...] closed-pr=<pr>`,
   confirm with `gh pr view <pr> --json state --jq .state` that the PR is
   `CLOSED`, and record it as `closed-pr=` in the checkpoint at once.
3. Start a new Implementation Task in the same Run, as `SKILL.md` steps 4, 6,
   and 7 say, with `--worktree new-top-level --name issue-<n>-v2` (`-v3` and
   so on if the name is taken). With several Issues, one Task implements them
   all, named after the first.
   - Write a new brief file (`brief-<issue>-v2.md`). Keep the earlier brief's
     user decisions, `brief-note` changes, and **Last** criteria; add nothing
     from the diagnosis, because the worker works from the rewritten Issue.
   - Record the new Task as `new-task=` in the checkpoint once it started. The
     new PR has its own review count.
4. Every Task that waits for the earlier Task's PR (its functional
   dependents, ordered Tasks, and **Last** Tasks) now waits for the new PR to
   be merged. Orca already shows the earlier Task as completed; do not
   dispatch on that.

### そのままマージ

This is **Merge as is** in `SKILL.md`. The approved head is `head=` of the
`review-limit:` line, which the user saw the diagnosis of; never the PR's head at
the time of the answer. Record it as approved in the checkpoint and continue
merging; the latest commits stay unreviewed. The
approval covers only that head and what **Reviewed head** (`SKILL.md` **Common
verification conditions**) accepts with it as `--from`. If merge preparation is needed, its handoff names that head,
also when a rebase moved the head since, and states that the user approved
merging it without a further review.

### A review beyond the limit

Only when the user asked for it in their own words. Record the request as
`answer=extra-review` and start a fresh worker in the PR's
worktree for the phase that hit the limit. Its handoff states that the user
asked for exactly one extra review and tells it to run the review script with
`--extra-review` (e.g.
`bash ~/.agents/skills/pr-cross-review/scripts/run_review.sh <pr-number> --author <claude|codex> --extra-review`).
Each further extra review needs a new request.

### 止める

Leave the PR open and unmerged, and report it.
