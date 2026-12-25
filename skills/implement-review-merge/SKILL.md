---
name: implement-review-merge
description: Take a task from implementation to merge - implement, commit, push, open (or update) a pull request, get it cross-reviewed with the pr-cross-review skill, iterate on findings, sync with the latest main, confirm tests and CI pass, then merge. Use when asked to implement a task and see it through to merge, or to continue the work on the current branch until it is merged.
disable-model-invocation: false
---

# Implement, review, merge

- Carry a task through the full pull-request cycle. Stop and ask the user
whenever a step below says so, as **Asking the user** says; never merge on a
guess.
- Respond in Japanese.
- Follow **Token budget** (at the end) throughout, in every mode.

## Execution modes

- **Standalone (default):** Always use Standalone mode unless
  Orchestration worker mode is explicitly requested.
  Execute steps 1–10, including merge.
- **Orchestration worker:** Only when explicitly instructed by an ORCA
  Coordinator, execute the assigned phase:
  - **Implementation:** Execute steps 1–7, then wait for CI on the PR's
    final head with step 9's CI procedure (`wait_ci_registration.py`, then
    `gh pr checks --watch`). Confirm CI completion
    (success or failure) on the final head before `worker_done`; never hand
    off with `CI pending`. Report monitor-error as a blocker. On a failed
    check, read only the failed part (`gh run view <run-id> --log-failed`,
    tail) and judge whether it relates to the PR's diff:
    - **Related to the diff:** fix it yourself (steps 2–4), get the fix
      cross-reviewed (steps 6–7) within `MAX_REVIEWS`, and wait for CI again
      on the new head. If the review limit is reached, push the fix, wait
      for its CI, and report the unreviewed fix commits as a blocker.
    - **Unrelated to the diff** (e.g. a timeout or network error in a test
      the PR does not touch): do not fix or rerun it; the Coordinator decides
      on a rerun. Report the failed test names and why you judged them
      unrelated.

    **Sync before each CI wait:** every time you are about to start
    waiting for CI on the final head (the first wait after step 7, and
    each wait after a CI fix), run step 8 first, then wait on the synced
    head. Sync at no other time: never rebase mid-implementation, and do
    not recheck `main` after CI completes; a later move of `main` is left
    to merge preparation.
    - Local tests follow steps 8–9: none after a rebase without
      conflicts; the full suites once, before the force push, after
      resolving conflicts.
    - Classify a resolution as **mechanical** (only keeps both sides'
      changes as they are, or only moves lines; no re-review) or **newly
      written** (writes text or logic no cross-review has seen, e.g.
      re-applying this PR's change to a file or section `main` added or
      rewrote): run steps 6–7 on it within `MAX_REVIEWS` before waiting
      for CI. If the limit is reached, push the synced head, wait for its
      CI, and report the unreviewed resolution as a blocker.
    - If a conflict cannot be resolved safely, run `git rebase --abort`,
      wait for CI on the unsynced head, and report it with a
      `sync: aborted` line (not a blocker; merge preparation syncs it).
    - Report every sync of this phase, oldest first, one line each (full
      SHAs): `sync: none` (already contains `origin/main`),
      `sync: <before-sha> -> <after-sha> resolution=<none|mechanical|newly written> re-reviewed=<yes|no>`
      (append ` files=<path>,<path>` for `mechanical` and
      `newly written`), or `sync: aborted <before-sha> conflicts=<path>,<path>`.

    Then report the PR URL, branch, review status, review count (the latest
    `review-count: <count>/<max>` from `pr-cross-review`), latest reviewed
    SHA, findings counts, unresolved must findings, blockers, the
    `sync:` lines, the CI-verified head (full SHA) with its CI result
    (`success` or `failure`, naming failed checks; the synced head when
    you synced), and `follow-up candidates:` (**Follow-up candidates**),
    so a fresh worker can take over. Do not merge.
  - **Merge preparation:** Execute steps 8–9 only after the Coordinator
    requests it. This usually starts in a new conversation: rebuild the
    state from the Coordinator's handoff, `gh pr view <pr-number>` (without
    `--comments`), and the `pr-cross-review` status script
    (`bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>`,
    which prints `review-count: <count>/<max>`,
    `review-latest: <comment-url>`, `review-latest-commit: <sha>`, and
    `review-latest-findings: must=<n> optional=<n>`)
    before step 8. Read only the latest review comment, and use the larger
    of the handed-off review count and the printed count. If
    `review-latest-commit` differs from the PR's `headRefOid`, commits were
    pushed after the latest review: before step 8, run steps 6–7 on them
    within the review limit, or report a blocker if the limit is reached.
    Skip this re-review only when the handoff states that the user
    approved merging that head without a further review.
    After the rebase, run local tests only when you resolved conflicts or
    changed code; otherwise leave the synced head to CI.
    Report the head before and after the sync (full SHAs), test/CI results
    (when local tests were not re-run, why: no rebase, or a rebase without
    conflicts), review status, total review count, unresolved must findings, any
    blockers, and `follow-up candidates:` (**Follow-up candidates**). Confirm CI
    completion (success or failure) on the synced head before `worker_done`;
    never hand off with `CI pending`. Report monitor-error as a blocker.
    Do not merge.
- In worker mode:
  - In both phases, report as a blocker, with the reason, a local test
    failure you believe is not caused by the diff but cannot run on
    `main` (**Local test failures** in
    [Verification](references/verification.md)); never judge it unrelated.
  - In both Implementation and Merge preparation, include
    `unmet/unverified acceptance criteria:` in `worker_done`: list every
    criterion not met or not verified, with the reason for each (for example,
    real hardware is unavailable); write `none` only when all criteria are
    met and verified. Keep this separate from review findings and blockers.
  - In both phases, also include `restated acceptance criteria:` in
    `worker_done`: every restatement applied to the PR so far, not only this
    phase's (carry over those in the handoff and the PR body's
    `Restated acceptance criteria` section, then add new ones). For each,
    the original check, the new check, and why its `Intent:` is preserved;
    `none` only when the PR has none. Restate a check yourself only while it keeps the intent,
    scale, threshold, and user-visible behavior; never change an `[auto]`
    decision yourself, ask the Coordinator. See
    [Verification](references/verification.md).
  - In both phases, also include `declined must findings:` in `worker_done`,
    as **Declined must findings** defines it.
  - Judge criteria and how to verify them as
    [Verification](references/verification.md) says:
    - Verify with the method the repository's docs (`AGENTS.md`,
      `CLAUDE.md`, and the docs they reference) set for that kind of
      change; without one, use the repository's tests and a check you
      actually ran locally.
    - Never add, as a criterion, verification in an environment or with
      data the Issue does not require (production, an executable, real
      hardware, real data, and so on).
    - An environment that appears only in the Issue's background, current
      state, or measurement notes is not a criterion; only the Issue's
      tasks and acceptance criteria are.
    - Still report a missing behavior the Issue's goal clearly requires,
      even if the Issue does not state it; a missing behavior is not an
      added criterion.
    - State what you verified with in the PR body's test section.
  - The Coordinator alone decides when and in what order to merge PRs.
  - Report blockers to the Coordinator instead of asking the user directly.
  - Preserve the `pr-cross-review` per-PR review limit (`MAX_REVIEWS`)
    across all phases and dispatches.
  - Report completion or failure using the ORCA Orchestration protocol.
  - Stop after the assigned phase; never proceed to the next phase
    without an explicit dispatch.
  - **Resumed phase:** when the worktree already holds work that neither
    this conversation nor the brief accounts for (commits not on
    `origin/main`, uncommitted changes, or a pull request; an
    Implementation phase retried after a stop), the brief is the earlier
    attempt's and lacks the Coordinator's handoff. Before any other step,
    ask the Coordinator for the handoff with the ORCA Orchestration `ask`
    command and end the turn; continue only after the answer wakes you. Then
    rebuild the state, as Merge preparation does:
    `gh pr view <pr-number>` (without `--comments`), `review_status.sh`, the
    latest review comment only, and `git status` for changes left
    uncommitted. Use the larger of the handed-off and printed review
    counts. Continue with the work left in the handoff; do not redo
    finished steps.
  - **Quota pause:** when a tool call is denied with a reason that the
    5-hour quota is `PAUSED_QUOTA`, stop the phase at the nearest safe
    boundary (commit and push finished changes, or let a running review
    finish; leave uncommitted changes in the worktree). Never stop
    mid-rebase: if a rebase, merge, or cherry-pick is in progress, run its
    `--abort` (e.g. `git rebase --abort`) and list it in the work left. Only
    the commands the denial allows still run. Then run
    `uv run --no-project ~/.agents/skills/implement-review-merge/scripts/context_tokens.py --provider <claude|codex>`
    (prints `context-tokens: <n>`, or `context-tokens: unknown`) and send
    `worker_done --outcome failed` whose body has the handoff fields, the
    work left in the phase, and these two lines, each on its own line:
    `worker-quota-paused: <the quota JSON from the denial, unchanged>` and
    `context-tokens: <n|unknown>` as printed. Do not wait for the reset,
    retry, or schedule a wake-up; the Coordinator resumes the work.
- Running inside ORCA does not implicitly enable worker mode.
  If the execution mode or assigned phase is unspecified, use
  Standalone mode.

## Workflow

### 1. Confirm the task

- If the task is not stated explicitly, infer it from the branch name.
- If you are not confident what the task is, ask before making changes, as
  **Asking the user** says.
- Before making any change, confirm that the GitHub `origin` steps 4–10
  need is usable by running both in the working repository:

  ```bash
  git remote get-url origin
  gh repo view --json nameWithOwner --jq .nameWithOwner
  ```

  - Both exit 0: continue.
  - Either exits non-zero (no `origin`, `gh` missing, expired
    authentication, GitHub unreachable, and so on): stop here and do not go
    to step 2. Do not change files, create a branch, or commit. Report
    that this skill needs a GitHub `origin`, with the failed command and
    its error, to the user (in worker mode, as a blocker to the
    Coordinator, as **Execution modes** says), and ask how to proceed as
    **Asking the user** says. Never add a remote or create a GitHub repository on
    your own.

### 2. Implement

Implement the task, or address the review findings from step 6.

Run the relevant tests as **Token budget** below says.

Never judge a local test failure unrelated to the diff without checking
the test alone on the branch and on `origin/main`; follow **Local test
failures** in [Verification](references/verification.md), in every mode.

When the Issue fixes a bug and states its reproduction conditions (data
shape and scale, steps, environment), confirm the fix under those
conditions once on the PR's final code; synthesize data the Issue describes,
and report only an environment you cannot prepare, with the reason, as
unverified. Follow **Bug fixes: reproduction conditions** in
[Verification](references/verification.md) for when to start it, what to do
when the code changes meanwhile, and when to wait for it.

In every mode, when a criterion's `Check:` cannot hold as written but
another check verifies its `Intent:`, restate it as
[Verification](references/verification.md) says and record it in the PR
body's `Restated acceptance criteria` section.

### 3. Commit

Commit the changes with a message that describes them.

### 4. Push

Push the branch to `origin`.

### 5. Open or update the pull request

- First pass: create the pull request.
  - Never include session URLs (e.g. `https://claude.ai/code/session_...`)
    in the description; omit a trailing session link. A "Generated with
    Claude Code" line is fine.
  - Always end the description with these three lines, placed after all
    other content and just before any attribution line (e.g. "Generated
    with Claude Code"):
    `Implementation agent: <agent>`,
    `Implementation model: <exact model>`, and
    `Reasoning effort: <effort>`.
  - Never guess the model or the effort. In every mode, before writing the
    description, run the `show-model` script for your agent once:

    | You are | Run |
    |---|---|
    | Claude Code | `powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME/.agents/skills/show-model/scripts/show_model.ps1" -Agent claude -Model <your exact model ID>` |
    | Codex | `powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME/.agents/skills/show-model/scripts/show_model.ps1" -Agent codex` |

    - Copy the values after `model:` and `effort:` from its output line
      unchanged, whatever they are. For example,
      `🧠 model: claude-opus-5-6 / effort: high` gives
      `Implementation model: claude-opus-5-6` and `Reasoning effort: high`.
    - If the command fails or prints no such line, do not stop: write
      `Reasoning effort: unknown`, and as `Implementation model:` your exact
      model ID if you know it, otherwise `unknown`.
    - The output line does not need to appear in your reply to the user.
  - When you update an existing pull request, leave these three lines as they
    are.
- After a review: reply to the review comment, stating how each finding was
  addressed (or why it was not). For each optional suggestion not adopted,
  explain why in the PR reply; do not create Issues automatically.

### 6. Cross-review

Run the `pr-cross-review` skill for the pull request.

- Run the script in the background and wait for it to finish as
  **Background waits** says; do not continue while it is running.
- On success it prints `review-posted: <comment-url>` and
  `review-count: <count>/<max>`, followed by
  `review-findings: must=<n> optional=<n>`. Keep the counts, and read only that
  comment: `gh api repos/{owner}/{repo}/issues/comments/<id> --jq .body`,
  where `<id>` is the number after `#issuecomment-` in the URL. Do not read
  all PR comments with `gh pr view --comments`.
- If the reviewer's quota is exhausted, the script exits 75 and prints
  `reviewer-quota-exhausted: <agent>`, `reviewer-quota-detected-at: <time>`,
  and `reviewer-quota-reset: <reset-time>`.
  No review was posted. Do not wait for the reset or retry on your own.
  In Standalone mode, ask the user as **Asking the user** says, stating the
  reset time. In worker mode,
  stop the phase and send `worker_done` with `--outcome failed`, the handoff
  fields, and the three lines exactly as printed.
- Two failures are not a reason to stop, in Standalone and worker mode alike.
  The exit code alone does not tell them apart; read the `error:` line too.
  Neither posted a review or counts toward `MAX_REVIEWS`. When the new run ends
  in another way, follow the rules for that result.
  - **Your own mistake, rejected before the reviewer started:** a wrong option
    or PR number; `no commits after the previous review` while you have
    commits of your own that you did not push; or `--extra-review` left out
    for an approved extra review. Correct it (push the commits) and run the
    script again, without asking or reporting. If the same rejection comes
    back, handle it as step 7's script error. Raising the limit in the
    settings, or adding `--extra-review` without an approval, is never a
    correction.
  - **Review not posted:** exit 1 with `exited successfully, but no new review
    comment was found`. Without asking or reporting first, run the script
    again on the same head with the same arguments, at most once per head.
    This includes `--extra-review`: a run that posted nothing does not use up
    the approval.
    - If the review is not posted again, handle it as step 7's script error.
    - Never take the unposted body as the review's result: do not change code
      because of it, and do not post it by hand.
    - Write one line with the number of runs that posted nothing and the
      reason, in the final report (Standalone) or with the review status in
      `worker_done`.

### 7. Iterate on findings

Use `review-findings` to decide whether to go back to step 2:

- **must >= 1:** return to step 2 and fix every must finding, except those
  you decline as **Declined must findings** says. Adopt only
  worthwhile optional suggestions alongside those fixes; fixing all
  optional suggestions is not required. When you declined all of them and
  changed no code, reply as step 5 requires and go on as for must = 0.
  - **Third review:** when it has must findings and the review count is
    below `<max>`, first do **Midway diagnosis** below, once per pull
    request.
- **must = 0:** do not change code and do not request a re-review. Reply
  as step 5 requires, explaining why each optional suggestion is not
  adopted, then proceed to the next step (in Implementation, sync with
  `main` as step 8 says, wait for CI on the final head, and hand off).
- Record valuable optional suggestions you did not adopt as
  **Follow-up candidates** says.
- If status reports `review-latest-findings: unknown`, read only the latest
  review body and determine whether unresolved must findings remain.
  `review-latest-findings: none` means no review; do not merge.

- `pr-cross-review` allows at most `MAX_REVIEWS` reviews per pull request;
  the script rejects further runs.
- If the limit is reached and must findings remain unresolved, or commits
  follow the latest review that no review has seen, do **not** merge. Still
  fix, commit, and push the latest review's must findings as above; then
  follow **Review limit reached** in Standalone mode, or report the blocker
  in worker mode.
- If the script exits with any other error, except while step 6 has you run it
  again (your own mistake, or a review not posted), do **not** merge and do not
  run it again. Report the situation and ask the user how to proceed, as
  **Asking the user** says (in worker mode, report it as a blocker).
- Run a review beyond the limit only when the user (in worker mode, the
  Coordinator's handoff) approved one extra review: add `--extra-review` to
  the review script, once per approval. Never edit `pr-cross-review`'s
  config file to raise the limit.

#### Midway diagnosis

Before fixing anything, run the `review-reset` skill in its `midway <pr>`
mode, in Standalone and worker mode alike, and write its report out. Never
diagnose on your own without running it, however well you know the reviews. Do
not ask the user or the Coordinator, except where `decide` says so. Act on its
`recommend=`:

- `continue`: fix the findings as usual.
- `decide`: settle every undecided point the report lists in the Issue before
  you change any code.
  1. Choose the method and the boundary that need the fewest mechanisms the
     Issue does not ask for, even when that means changing something the Issue
     already decided.
  2. If the choice changes nothing the Issue already decided (its
     specification, scope, acceptance criteria, or a line of `## Decisions`,
     `[auto]` or not), do not ask. Add one line with the decision to
     `## Specification`, or to `## Out of scope` when the point is not to be
     supported, and one `- [auto] ` line to `## Decisions`, changing nothing
     else.
  3. If it changes something already decided, ask before editing the Issue, all
     such points in one question: the user, as **Asking the user** says; in
     worker mode, the Coordinator with the ORCA Orchestration `ask` command.
     Write the answer into the lines it changes and into `## Decisions`,
     without `[auto]`.
  4. Then fix the findings to match the decisions, and remove every added
     mechanism that they do not need.

  Never put a point about security or data loss in `## Out of scope`. Edit with
  `gh issue edit <n> --body-file <file>`, in the Issue the point belongs to,
  adding a section that is missing. When the pull request closes no Issue,
  write the decisions in the same sections of its description instead. If one
  mechanism also came up in two or more reviews, treat it as `simplify` says.
- `simplify`: do not stack another fix on the same mechanism. Do one of:
  - Replace it with a smaller design that still meets the Issue's
    specification and acceptance criteria.
  - Only when the finding is classified `added-mechanism` or `unlikely-case`
    and nothing in the Issue's specification or acceptance criteria asks for
    the behavior: remove the mechanism, add one line to the Issue's
    `## Out of scope` and one `- [auto] ` line to its `## Decisions`
    (`gh issue edit <n> --body-file <file>`, changing nothing else), and
    decline the finding by quoting the added line. Never do this for a finding
    about security or data loss.

Record the diagnosis, whatever it recommends:

- Start the reply to that review (step 5) with the report's
  `review-diagnosis:` line, unchanged, then one line for each source that came
  up in two or more reviews. For `decide`, also quote the lines you added to or
  changed in the Issue.
- List those lines in the final report (Standalone) or with the review status
  in `worker_done`.

### 8. Sync with the latest `main`

```bash
git fetch --prune origin
```

- If the branch is behind `origin/main`, run `git rebase origin/main`.
- If conflicts occur, read both sides and resolve them correctly.
- If a conflict cannot be resolved safely, do **not** merge; ask the user as
  **Asking the user** says.
- If the rebase finished without conflicts and you have not changed code
  since, do not run local tests: force-push and go to step 9's CI
  procedure; CI tests the synced head. Run the full suites before the push
  only after resolving conflicts or changing code after the rebase.
- If the rebase rewrote history, push with `git push --force-with-lease`.
  Never use `git push --force`. If you resolved conflicts, first run the
  full suites once on the synced branch (step 9), then push.

### 9. Re-verify on the synced branch

Confirm that CI passes on the synced head. Re-run local tests only when
step 8 resolved conflicts:

| Step 8 result | Local tests | CI |
|---|---|---|
| No rebase (already on `origin/main`) | Do not re-run; the code is what the pre-push run tested. | No new push: confirm the current head's completed checks with `gh pr checks <pr>` (no registration wait). |
| Rebase without conflicts | Do not re-run; leave it to CI. | Run the CI procedure below on the force-pushed head. |
| Rebase with resolved conflicts | Run the full suites once on the synced branch, before the force push. | Run the CI procedure below on the force-pushed head. |

- If a local test fails and you believe the diff is not the cause, follow
  **Local test failures** in [Verification](references/verification.md).
- If the rebase or conflict resolution changed the implementation in
  substance, re-run `pr-cross-review` as needed.
- Re-reviews count toward the `MAX_REVIEWS` limit.

Keep test and CI output small (see **Token budget**); never read full logs:

- After every push, before starting the watcher, run:
  `uv run --no-project ~/.agents/skills/implement-review-merge/scripts/wait_ci_registration.py --pr <pr-number> --head <full-sha>`.
  It checks the expected head and a nonempty check set every 5 seconds.
  `CI_REGISTRATION_TIMEOUT_SECONDS` (see **Settings**) is a positive
  integer.
  Exit `0` prints `ci-registration: registered <sha>`: start the watcher.
  Exit `2` prints `ci-registration: timeout after <seconds>s (head <sha>)`:
  report `monitor-error: no checks reported on <sha> after <seconds>s`.
  Exit `1` prints `error: <reason>` (invalid arguments or settings, or gh
  failure/missing): report `monitor-error: <reason>`. In worker mode report
  these blockers to the Coordinator; in Standalone mode, stop and ask how to
  proceed as **Asking the user** says. Use this registration script in Standalone mode too.
  Registration polling is allowed only inside this script.
- Wait for CI with `gh pr checks <pr> --watch --interval 10` using only
  GitHub CLI's built-in features; never pipe to an external `jq` or write
  a custom CI polling loop.
- Set a finite overall timeout before starting, then run the watcher and
  wait for it as **Background waits** says. Stop and report
  `monitor-error: <reason>` on a monitoring error or timeout; in Standalone
  mode, ask how to proceed as **Asking the user** says. A tool yielding
  a session ID is not a timeout. Follow [CI waiting](references/ci-waiting.md)
  for process ownership, exit codes, and verification before merging.
- Only when a check fails, run `gh run view <run-id> --log-failed` and read only
  the part you need (e.g. the tail), not the whole log.

### 10. Merge

Merge only when all of the following hold:

- The latest review has no unresolved must findings; optional suggestions
  do not block merging. A must finding declined with a quoted line
  (**Declined must findings**) counts as resolved; no other unfixed one does.
- The branch is in sync with the latest `main`.
- CI passes on that synced head, and so do the local tests when step 9
  required them.
- The PR head is still the commit (full SHA) whose CI step 9 confirmed, and
  nothing except step 8's sync was pushed after the latest review (the one
  that confirmed no must findings remain).

The user's **Merge as is** (**Review limit reached**) stands in for the
review conditions, only for the head it approved and a sync of it by step 8
without conflicts or with a **mechanical** resolution (it only keeps both
sides' changes as they are, or only moves lines). When the sync wrote new text
or logic, the approval no longer holds: that head needs a review, or
**Review limit reached** again.

Otherwise, do not merge; report what is blocking and ask the user, as
**Asking the user** says. In
Standalone mode, that report also includes **起票候補**
(**Follow-up candidates**) and `declined must findings:`.

Merge only with this one command, where `<sha>` is the full SHA of the head
whose CI step 9 confirmed:

```bash
gh pr checks <pr> && gh pr merge <pr> --merge --match-head-commit <sha>
```

- Always use `--merge`; never `--squash`, `--rebase`, `--auto`, or `--admin`.
- If `gh pr checks <pr>` exits non-zero (including `8`, pending), nothing is
  merged: go back to [CI waiting](references/ci-waiting.md).
- If `gh pr merge` fails, re-read the head with
  `gh pr view <pr> --json headRefOid --jq .headRefOid`. Never retry without
  `--match-head-commit`.
  - The head differs from `<sha>`: bring that head into the local branch and
    repeat steps 6–9 on it. Never just replace `<sha>` with the new head.
  - The head is still `<sha>`: do not retry; stop and ask the user as
    **Asking the user** says (e.g. the repository does not allow merge
    commits).

### Standalone post-merge completion

Only in Standalone mode, after step 10 confirms the target PR's state is
`MERGED` with `gh pr view <pr> --json state --jq .state`, and immediately before
the final report, run:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/post_merge.py --repo <working-repository-path> --mode standalone --pr-state MERGED
```

Do not run this completion in any worker phase, or when the merge failed or
is unconfirmed. `SYNC_LOCAL_MAIN_AFTER_MERGE` (see **Settings**) is `true`
or `false`.
`false` skips synchronization without a fetch or a common-script call;
invalid settings report an error without synchronization.
When enabled, it calls
`uv run --no-project ~/.agents/skills/fast-forward-local-branch/scripts/fast_forward.py --repo <path> --branch main`.
See the `fast-forward-local-branch` skill for its public results and exit codes.
Exit 0 means success or skip; exit 1 means a configuration or synchronization
error. Report the merge result and local synchronization result separately,
including the reason for a skip or the failed operation for an error.
Never retry the merge because synchronization failed.

The final report always includes **起票候補** (**Follow-up candidates**) and
`declined must findings:` (**Declined must findings**), even when there are
none.

## Asking the user

The only definition of how to ask the user. In Standalone mode, follow it at
every point before the merge where you stop until the user responds. Where a
step only says to report and stop, ask how to proceed. Orca treats a pending
question tool as waiting for the user and can send a push notification for it;
a turn that ends with a question in prose looks finished.

**Do not ask:**

- In worker mode: report to the Coordinator as **Execution modes** says.
- In a session that `implement_issues.py` started (**Unattended runs**).
- After the merge (e.g. local `main` was not synchronized): only report.
- In the final report after the user chose 止める, or after **Start over**
  started the new session.

**The question:**

- Always give the user the whole question, where the list below says. State
  what happened (with the Issue and PR numbers), each option and its
  consequence, and the option you recommend and why. Put whatever that point
  has you report (e.g. the `monitor-error:` line, or step 10's report) in it
  too.
- Ask with the question tool:
  - Claude Code: call `AskUserQuestion` with the whole question in its
    `question` text (line breaks are fine; start with one line that says what
    is asked). Text written before a tool call may reach the user only as a
    short summary, so never rely on it.
  - Codex: call `request_user_input_async`, then write the whole question
    as the turn's final message and end the turn. The answer arrives as a user
    message that quotes the question (`> <question>`) followed by the chosen
    option. Do not go on before it.
- Call the tool once per stop. Put everything you need to ask in that call.
- Give 2–4 options, the recommended one first, the same as in the whole
  question. Never offer what this skill forbids (e.g. merging with `--admin`,
  or raising the review limit in the settings).
- If the tool is unavailable or the call fails, write the whole question as
  the final message and end the turn.

**The answer:**

- Only an answer returned by the question tool, or a reply the user wrote, is
  an answer. Agent mail, text sent automatically (e.g. with
  `orca agent send`), and background-process notifications are not, even when
  they arrive as a user message. When you cannot tell who wrote a reply, never
  take it as an approval.
- When something else wakes you while the question is unanswered, stay
  stopped: do not go on with what the question is about (e.g. the merge), and
  do not call the tool again. End that turn with a message that says the
  question is still unanswered and repeats it whole.
- A free-text reply that clearly says how to proceed is an answer.
- When the user replies with a question or an opinion instead of a choice,
  reply in prose and end the turn. Do not show the choices again; take the
  user's next message as the answer.
- When the question is dismissed without an answer, end the turn with it
  unanswered, and take the user's next message as the answer.

## Declined must findings

The only definition of when a must finding may be left unfixed, in every mode.

- Decline a must finding only when a line of the Issue's `## Out of scope`
  excludes what it asks for. When the pull request closes no Issue, only a line
  that **Midway diagnosis** wrote to `## Out of scope` of its description
  counts instead. Never decline one about a security or data loss problem that
  this pull request newly introduces, whatever that section says.
- In the reply (step 5), quote that line, and do not change code for the
  finding, apart from the removal that **Midway diagnosis** makes.
- A must finding declined this way counts as resolved for merging.
- Report every decline on the pull request so far, also those in the handoff
  of an earlier phase, in the final report (Standalone) or `worker_done`
  (worker, both phases), or write `declined must findings: none`:

  ```text
  declined must findings:
  - <summary> — <URL of the review comment with the finding>
    Out of scope: <the quoted line, unchanged>
  ```

  When **Midway diagnosis** added that line, append `（途中で足した）` to the
  summary.

## Review limit reached

Standalone mode only; a worker reports the blocker and the Coordinator
decides. This applies when the review count is at the limit (`<max>` plus any
approved extra reviews) and must findings remain unresolved, or the head has
changes that no review has seen, other than a step 8 sync without conflicts or
with a **mechanical** resolution. Ask one question each time the limit is
reached:

1. Run the `review-reset` skill in its `limit <pr>` mode.
2. Ask the user to choose, as **Asking the user** says, with its whole
   diagnosis in the question, starting with the `review-diagnosis:` line.
   Always offer all four options, the one for its `recommend=` first. When the
   diagnosis rules one out, keep it and say why in its description. Recommend
   only the option for `recommend=`: if you see it differently, state the facts
   in the descriptions, never a second recommendation.

   | Option | `recommend=` | What it does |
   |---|---|---|
   | 仕切り直す | `restart` | **Start over** below. Choosing it approves rewriting the Issue, closing the pull request, implementing it again, and merging that under the usual merge conditions. |
   | そのままマージ (**Merge as is**) | `merge` | Continue with steps 8–10. The approval covers only the current head, and a sync of it as step 10 says. |
   | 1 回だけ追加レビュー | `extra-review` | Step 6 with `--extra-review`, once, then step 7. |
   | 止める | `stop` | Leave the pull request open and end with the report of step 10. |

**Start over:**

1. In this session, run the `review-reset` skill in its `prepare <pr>` mode.
   On `review-reset: failed <reason>`, report it, stop, and ask how to proceed
   as **Asking the user** says.
2. On `review-reset: ready issue=<n>[,<n>...] closed-pr=<pr>`, start a new
   session of the same kind of agent as yourself. Give it no part of the
   diagnosis: it must work from the rewritten Issue alone.
   - Inside Orca, as the `orca-cli` skill says:
     `worktree create --name issue-<n>-v2 --no-parent --agent <claude|codex> --prompt "<request>" --json`,
     where `<request>` is
     `implement-review-merge を Standalone で使い、Issue #<n> をマージまで進める`.
     If the name is taken, use `-v3`, `-v4`, and so on. With several Issues,
     name the worktree after the first and list all of them in the request.
   - Outside Orca:
     `uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py --agent <claude|codex> --base <default-branch> --branch-prefix restart-<closed-pr> --detach --issues <n> [<n> ...]`.
3. Report where the new session runs (the worktree name, or the `summary:`
   path) with the final report, and end. Do not wait for that session.

## Follow-up candidates

The only definition of what to propose for filing as Issues later, and how to
report it, in every mode. Never create the Issues yourself.

- **What to collect**, only these two kinds:
  - Valuable optional suggestions from cross-reviews that you did not adopt.
  - Local test failures not caused by the diff (**Local test failures** in
    [Verification](references/verification.md)).
- **Format** of each candidate, two lines:

  ```text
  - <summary> — <review comment URL>
    起票の価値: <高|中|低>（<one-line reason>）
  ```

  For a local test failure, the first line is instead the
  `local test failure: <test ID> — ...` line that
  [Verification](references/verification.md) defines, with no review comment
  URL.
  - Choose `高`, `中`, or `低` from the impact on users, the effort, and any
    urgency.
  - When candidates would be done by the same work, add a line saying they can
    be filed as one Issue (e.g. 「1 と 3 は 1 件にまとめられます」).
- **Where to report**; only the place differs by mode:
  - Standalone: **起票候補** in the final report, whether the run ended with a
    merge or stopped without one (including to ask the user). With no
    candidates, write `**起票候補**: なし`.
  - Worker, in both phases: `follow-up candidates:` in `worker_done`. With no
    candidates, write `follow-up candidates: none`.

## Unattended runs

To implement several GitHub issues through to merge with nobody watching,
run this skill in Standalone mode once per issue with:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py \
  --agent <claude|codex> --base <default-branch> --branch-prefix <prefix> \
  [--repo <path>] [--detach] --issues <number> <number> ...
```

It implements the issues one at a time in the given order, each in a new
unattended session of `--agent` (`claude -p` or `codex exec`) that runs this
skill in Standalone mode, on a new branch `<prefix>/issue-<number>` from the
latest `origin/<default-branch>`, in its own git worktree (the caller's
checkout is not touched). It stops at the first issue that is not merged
and comments the reason on that issue; the rest stay not started.

- `--detach`: starts itself in the background, prints `started: <pid>` and
  `summary: <path>` (the run summary, written when the run ends), and exits 0.
- Without `--detach`: prints one line per issue,
  `#<number>: <merged|stopped|timeout|failed|not-started> <detail>`, then
  `summary: <path>`. Exit 0 when every issue is merged, 2 when some issue is
  not.
- Exit 1 in both: nothing was started (e.g. invalid settings, a missing
  `git`, `gh`, or agent executable, not a git repository), with `error:` on
  stderr.

A session this script started never asks the user anything and never calls a
question tool: wherever this skill says to ask, it stops with
`implement-result: stopped <reason>`. At **Review limit reached**, it runs
only the `limit <pr>` diagnosis, writes it whole in the final message, and
stops with
`implement-result: stopped review limit reached, recommend=<value>`.

`UNATTENDED_TIMEOUT_SECONDS`, `UNATTENDED_CLAUDE_PERMISSION_MODE`, and
`UNATTENDED_CODEX_SANDBOX` (see **Settings**) set each session's time limit,
`claude -p` permission mode, and `codex exec` sandbox.

## Settings

This skill's `config.conf` holds every setting's default and is the only
place defaults are defined; a missing key is an error. The user's git-ignored
`config.local.conf` beside it overrides single keys. Both files use `KEY=value`
lines (blank lines and `#` lines skipped, key and value trimmed, the value
taken literally); an unknown key, a duplicate key, or an empty value is an
error naming the file and line.

## Background waits

The only definition of how to wait for a long-running process, in every mode:

- **Targets:** the `pr-cross-review` review script (step 6), every full-suite
  run (**Token budget**, Tests), the CI watcher
  `gh pr checks <pr> --watch` (step 9), and the confirmation under a bug's
  reproduction conditions (step 2).
- **Start:** start a target with the shell tool's background execution from
  the beginning, and pass its overall deadline as the tool's timeout. The
  deadline is the one **Token budget** (full-suite runs) or
  [CI waiting](references/ci-waiting.md) (CI) sets; for the review script,
  which stops its reviewer itself, set one longer than the time limit the
  `pr-cross-review` skill states; for the confirmation, set twice the
  duration you estimate from the small-data runs. Run in the foreground only
  what surely ends well within the tool's foreground limit (e.g.
  `wait_ci_registration.py`, related tests alone).
- **When to wait:** wait for a target right after starting it, except the
  confirmation: after starting it, go on with the next steps (cross-review,
  CI) and wait for it only at the point
  [Verification](references/verification.md) sets. While another target is
  being waited for, the confirmation just keeps running; if it ends first,
  read its result and return to that wait.
- **With notifications:** when the background execution reports the end of
  the process by itself and kills the process at the timeout (e.g. Claude
  Code's Bash with `run_in_background`), that is the guarantee of a
  completion notification and a hard timeout. Then, when it is time to wait,
  end the turn; the notification resumes you. On it, read that process's
  output and exit status.
  - Never check on the output before that: no `sleep` (not even a single
    one), no `until`/`for`/`while` wait loop, and no other monitor (e.g. a
    Monitor tool).
- **Without notifications** (e.g. Codex's `codex exec`): while waiting, check the
  same process's output and exit status at least once per minute until it
  exits. Never write a `sleep`/`tail` loop here either.
- Never start a second watcher for the same process. When the deadline
  expires, stop the process and report it: a full-suite run or the
  confirmation as unverified, CI as `monitor-error`, the review script as a
  script error (step 7).

## Token budget

These rules apply in every mode. Each tool call re-sends the whole
conversation, so a large context multiplies the cost of every later step.
Where skipping a step would lower quality, do it only when needed and keep
its scope narrow.

- **Broad investigation:** delegate it to a subagent and take back only a
  summary. Before changing code, read the lines you change yourself.
- **Files:** read only the lines you need. Do not re-read a file whose
  content is still in the conversation.
- **Tests:** while developing, run only the related tests (one file or
  `-k`). Before pushing, run the full unit test suites (e.g. pytest) once.
  For an E2E suite, check the CI definitions (e.g. `.github/workflows/`)
  and the repository's docs:
  - If CI runs the same E2E suite on the pull request, run only the E2E
    tests related to the diff (none when the diff touches no behavior the
    suite covers) and leave the full suite to CI. When CI's OS or runtime
    differs from yours and the diff touches behavior that depends on it
    (paths, shells, process launch, line endings), always run the E2E
    tests that exercise that behavior locally.
  - Otherwise, run the full E2E suite once, before pushing.
  - The Issue's acceptance criteria and the repository's docs override
    this: when they require a local E2E run (full, or at a given scale),
    run it.

  Use options that narrow the output (e.g. pytest `-q --tb=short`) and read
  only the information about failed tests.

  Run every full-suite run (the full unit suites before pushing, a full E2E
  run, and step 9's run after resolved conflicts) in the background from
  the start, with an overall deadline, so the shell tool's foreground limit
  never kills it and forces a rerun. Commands chained into one call
  (`&&`, `;`: lint, type check, unit, E2E) count as a full-suite run.
  Related tests (one file or `-k`) may stay in the foreground.
  - Deadline: twice the same suite's last duration when known, otherwise
    30 minutes. When it expires, report the suite's result as unverified;
    do not silently extend the deadline and rerun.
  - Collect the result as **Background waits** says.
- **Benchmarks:** while developing, run on small data with few repetitions.
  Run once at the scale the acceptance criteria or a bug's reproduction
  conditions require, at the end; for a bug's reproduction conditions,
  **Bug fixes: reproduction conditions** in
  [Verification](references/verification.md) defines when that is.
- **Images** (screenshots, E2E captures): do not load them into the
  conversation by default. Only when the acceptance criteria require a
  visual check, load downscaled images one at a time.
- **Command output:** keep it short (`tail`, `head`, `-q`, filters). Do not
  repeat the same short command in a tight loop; wait as
  **Background waits** says.
