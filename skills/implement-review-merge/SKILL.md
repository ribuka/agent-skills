---
name: implement-review-merge
description: Take a task from implementation to merge - implement, commit, push, open (or update) a pull request, get it cross-reviewed with the pr-cross-review skill, iterate on findings, sync with the latest main, confirm tests and CI pass, then merge. Use when the user asks to implement something, even with only "実装して" and no mention of a review or merge, or to continue the work on the current branch until it is merged. Do not use when the user says they want no pull request or no review.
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
  Coordinator, execute the assigned phase, **Implementation** or
  **Merge preparation**. These rules hold even when you could not read the
  files below:
  - Never merge a pull request.
  - Report blockers to the Coordinator instead of asking the user directly.
  - Stop after the assigned phase; never proceed to the next phase
    without an explicit dispatch.
- Running inside ORCA does not implicitly enable worker mode.
  If the execution mode or assigned phase is unspecified, use
  Standalone mode.

Of the files below, read only those for your mode and situation. A bold name
that is not a section of this file is defined in the file listed with it:

| When | Read | Defines |
|---|---|---|
| Standalone: before step 1 | [standalone.md](references/standalone.md) | step 10, **Standalone post-merge completion**, **Asking the user**, **Review limit reached** (**Merge as is**, **Start over**) |
| Worker, both phases: before your first step | [worker.md](references/worker.md) | the rules for both phases, **Sync lines**, **Resumed phase**, **Quota pause** |
| Worker, Implementation: together with `worker.md` | [worker-implementation.md](references/worker-implementation.md) | **Implementation** |
| Worker, Merge preparation: together with `worker.md` | [worker-merge-preparation.md](references/worker-merge-preparation.md) | **Merge preparation** |
| Step 7's **Third review** applies: before fixing anything | [midway-diagnosis.md](references/midway-diagnosis.md) | **Midway diagnosis** |
| You start unattended runs with `implement_issues.py` | [unattended-runs.md](references/unattended-runs.md) | **Unattended runs** |

- Do not go on to the first step until you have read every file for your mode.
- When you are assigned another phase in the same conversation, read that
  phase's file then.
- When a file's content is no longer in the conversation (e.g. after
  compaction), read it again.
- When a file cannot be read, do not start the work: stop and report the
  error, to the user in Standalone mode, or to the Coordinator as a blocker in
  worker mode.
- When reading a worker file is denied with a reason that the 5-hour quota is
  `PAUSED_QUOTA`, do only this instead: send `worker_done --outcome failed`
  with these two lines in its body, each on its own line, and end:
  `worker-quota-paused: <the quota JSON from the denial, unchanged>` and
  `context-tokens: unknown`. When this happens on reading a file again after
  the work started, never stop mid-rebase: first run the `--abort` of a rebase,
  merge, or cherry-pick in progress (e.g. `git rebase --abort`), and add the
  handoff fields you know and the work left, including what you aborted, to
  the body.

## Workflow

### 1. Confirm the task

- If the task is not stated explicitly, infer it from the branch name.
- If you are not confident what the task is, ask before making changes, as
  **Asking the user** says.
- Before making any change, confirm that the GitHub `origin` steps 4–10
  need is usable by running both in the working repository:

  ```bash
  git remote get-url origin
  gh api --method GET "repos/{owner}/{repo}" --jq .full_name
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

- Write every description and comment to a temporary file that git ignores
  (e.g. under `tmp/`) with your file-writing tool, and delete it after use.
- First pass: create the pull request. If the command fails, you may run it
  again: GitHub never opens a second pull request for the same head and base.

  ```bash
  gh api --method POST "repos/{owner}/{repo}/pulls" -f title="<title>" -f head=<branch> -f base=main -F body=@<file> --jq .html_url
  ```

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
    are. To replace its description:
    `gh api --method PATCH "repos/{owner}/{repo}/pulls/<pr>" -F body=@<file> --jq .html_url`.
- After a review: reply to the review comment with
  `gh api --method POST "repos/{owner}/{repo}/issues/<pr>/comments" -F body=@<file> --jq .html_url`,
  stating how each finding was addressed (or why it was not). For each optional suggestion not adopted,
  explain why in the PR reply; do not create Issues automatically.

### 6. Cross-review

Run the `pr-cross-review` skill for the pull request.

- Run the script in the background and wait for it to finish as
  **Background waits** says; do not continue while it is running.
- On success it prints `review-posted: <comment-url>` and
  `review-count: <count>/<max>`, followed by
  `review-findings: must=<n> optional=<n>`. Keep the counts, and read only that
  comment: `gh api --method GET "repos/{owner}/{repo}/issues/comments/<id>" --jq .body`,
  where `<id>` is the number after `#issuecomment-` in the URL. Do not read
  all PR comments.
- If the reviewer's quota is exhausted, the script exits 75 and prints
  `reviewer-quota-exhausted: <agent>`, `reviewer-quota-detected-at: <time>`,
  and `reviewer-quota-reset: <reset-time>`.
  No review was posted. Do not wait for the reset or retry on your own.
  In Standalone mode, ask the user as **Asking the user** says, stating the
  reset time. In worker mode,
  stop the phase and send `worker_done` with `--outcome failed`, the handoff
  fields, and the three lines exactly as printed.
- On any other failure, its last two lines on stdout are
  `review-failure: <kind>` and `review-next: <instruction>`. Do what
  `review-next:` says, in Standalone and worker mode alike, without asking or
  reporting first when it has you run the script again. When it says to report
  the failure and not to run the script again, handle it as step 7's script
  error. When the new run ends in another way, follow the rules for that
  result.
  - When runs ended with `review-failure: not-posted`, write one line with
    their number and the reason, in the final report (Standalone) or with the
    review status in `worker_done`.

### 7. Iterate on findings

Use `review-findings` to decide whether to go back to step 2:

- **must >= 1:** return to step 2 and fix every must finding, except those
  you decline as **Declined must findings** says. Adopt only
  worthwhile optional suggestions alongside those fixes; fixing all
  optional suggestions is not required. When you declined all of them and
  changed no code, reply as step 5 requires and go on as for must = 0.
  - **Nothing to commit:** when you fixed must findings only in the pull
    request's description or the Issue, skip steps 3–4, reply as step 5
    requires, and run step 6 again on the same head. Never add an empty
    commit, and do not ask the user for approval instead of this re-review.
  - **Third review:** when it has must findings and the review count is
    below `<max>`, first read
    [midway-diagnosis.md](references/midway-diagnosis.md) and do
    **Midway diagnosis**, once per pull request.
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
- If the script exits with any other error, except while `review-next:` has you
  run it again (step 6), do **not** merge and do not run it again. Report the
  situation and ask the user how to proceed, as **Asking the user** says (in
  worker mode, report it as a blocker).
- Run a review beyond the limit only when the user asked for one in their own
  words (in worker mode, when the Coordinator's handoff says so): add
  `--extra-review` to the review script, once per request. Never offer or
  suggest one, and never edit `pr-cross-review`'s config file to raise the
  limit.

### 8. Sync with the latest `main`

```bash
git fetch --prune origin
```

- If the branch is behind `origin/main`, note the full SHA you last pushed
  (`git rev-parse HEAD` while every commit is pushed), then run
  `git rebase origin/main`.
  - Never take that SHA from the remote (`origin/<branch>`, `git ls-remote`,
    the pull request's head): it may include someone else's push.
  - If you rebase again before the push below succeeded, keep the SHA you
    noted first.
- If conflicts occur, read both sides and resolve them correctly.
- If a conflict cannot be resolved safely, do **not** merge; ask the user as
  **Asking the user** says.
- If the rebase finished without conflicts and you have not changed code
  since, do not run local tests: force-push and go to step 9's CI
  procedure; CI tests the synced head. Run the full suites before the push
  only after resolving conflicts or changing code after the rebase.
- If the rebase rewrote history, push with
  `git push --force-with-lease=<branch>:<noted SHA> origin <branch>`. Never
  use `git push --force`, or `--force-with-lease` without the SHA: after the
  fetch above, it overwrites someone else's push. If you resolved conflicts,
  first run the full suites once on the synced branch (step 9), then push.
- If that push is rejected as `stale info`, someone else changed the branch on
  the remote. Never push again with only the SHA replaced. Run
  `git fetch origin <branch>` and read the new commits
  (`git log <noted SHA>..FETCH_HEAD`):
  - `git merge-base --is-ancestor <noted SHA> FETCH_HEAD` exits `0` (commits
    were added): drop your unpushed rebase with
    `git switch -C <branch> FETCH_HEAD`, and repeat steps 6–9 on that head,
    noting its SHA anew.
  - Otherwise (history was rewritten), or the fetch failed (e.g. the branch
    was deleted): do **not** push or merge; ask the user as **Asking the
    user** says (in worker mode, report it as a blocker).

### 9. Re-verify on the synced branch

Confirm that CI passes on the synced head. Re-run local tests only when
step 8 resolved conflicts:

| Step 8 result | Local tests | CI |
|---|---|---|
| No rebase (already on `origin/main`) | Do not re-run; the code is what the pre-push run tested. | No new push: confirm the current head's completed checks by running the script below with `--once`. On exit `8`, run it without `--once`. |
| Rebase without conflicts | Do not re-run; leave it to CI. | Run the CI procedure below on the force-pushed head. |
| Rebase with resolved conflicts | Run the full suites once on the synced branch, before the force push. | Run the CI procedure below on the force-pushed head. |

- If a local test fails and you believe the diff is not the cause, follow
  **Local test failures** in [Verification](references/verification.md).
- If the rebase or conflict resolution changed the implementation in
  substance, re-run `pr-cross-review` as needed.
- Re-reviews count toward the `MAX_REVIEWS` limit.

Keep test and CI output small (see **Token budget**); never read full logs:

- After every push, run this script once, as **Background waits** says:
  `uv run --no-project ~/.agents/skills/implement-review-merge/scripts/wait_ci.py --pr <pr-number> --head <full-sha>`.
  It waits until the pull request is at that head, its checks are registered,
  and all of them finished. Follow [CI waiting](references/ci-waiting.md) for
  its exit codes and what to do after each.
- Only this script may poll CI, in every mode: never write a CI polling loop,
  and never pipe to an external `jq`.
- On exit `1` or `2`, stop and report `monitor-error: <the line it printed>`;
  in worker mode to the Coordinator as a blocker, in Standalone mode ask how
  to proceed as **Asking the user** says. A tool yielding a session ID is not
  a timeout.
- Only when a check fails, run `gh run view <run-id> --log-failed` and read only
  the part you need (e.g. the tail), not the whole log.

### 10. Merge

Only Standalone mode does this step: follow
[standalone.md](references/standalone.md).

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

## Follow-up candidates

The only definition of what to propose for filing as Issues later, and how to
report it, in every mode. Never create the Issues yourself.

- **What to collect:**
  - Valuable optional suggestions from cross-reviews that you did not adopt.
  - Local test failures not caused by the diff (**Local test failures** in
    [Verification](references/verification.md)).
  - Concrete problems you found while implementing, verifying, answering a
    review, or diagnosing, that this pull request does not fix. A problem you
    actually found counts even when the Issue's `## Out of scope` excludes
    fixing it; an item that is only written there does not.
  - Never leave such a problem only in a free-text note, the pull request's
    description, or a reply to a review: it also gets a row here.
  - Unmet or unverified acceptance criteria and declined must findings are not
    candidates: report them in their own fields.
- **Format**: one table, one row per candidate:

  ```text
  | # | 候補 | 価値 | 理由 | main での確認 | 出どころ |
  |---|---|---|---|---|---|
  | 1 | <what goes wrong, or what to change> | <高|中|低|不要> | <one-line reason> | <実行して確認|コードで確認|未確認> | <review comment URL, Issue or PR number, ...> |
  ```

  - Never leave a cell empty or write only `-`. Write `\|` for a `|` inside a
    cell, and no line breaks.
  - **価値**: you rate every candidate you report. Choose `高`, `中`, or `低`
    from the impact on users, the effort, and any urgency. Use `不要` only when
    you confirmed that nothing is left to file (already fixed, already filed,
    or the finding was wrong), with the evidence (`<path>:<line>`, an Issue
    number) in 理由.
  - **main での確認**: how you checked whether the candidate applies to the
    latest `origin/main` (before the merge, to the pull request's head for code
    that only this pull request adds): `実行して確認` when you ran it,
    `コードで確認` when you read the code or document concerned, `未確認` when
    you did neither.
  - For a local test failure, [Verification](references/verification.md)
    defines 候補 and 出どころ.
  - When candidates would be done by the same work, add a line below the table
    saying they can be filed as one Issue (e.g. 「1 と 3 は 1 件にまとめられます」).
- **Where to report**; only the place differs by mode:
  - Standalone: **起票候補** in the final report, whether the run ended with a
    merge or stopped without one (including to ask the user). With no
    candidates, write `**起票候補**: なし`.
  - Worker, in both phases: `follow-up candidates:` in `worker_done`, with
    the table from the next line on. With no candidates, write
    `follow-up candidates: none`.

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
  run (**Token budget**, Tests), the CI wait
  `wait_ci.py` without `--once` (step 9), and the confirmation under a bug's
  reproduction conditions (step 2).
- **Start:** start a target with the shell tool's background execution from
  the beginning, and pass its overall deadline as the tool's timeout. The
  deadline is the one **Token budget** (full-suite runs) or
  [CI waiting](references/ci-waiting.md) (CI) sets; for the review script,
  which stops its reviewer itself, set one longer than the time limit the
  `pr-cross-review` skill states; for the confirmation, set twice the
  duration you estimate from the small-data runs. Run in the foreground only
  what surely ends well within the tool's foreground limit (e.g.
  `wait_ci.py --once`, related tests alone).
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
- **In a Claude Code cloud session** (`CLAUDE_CODE_REMOTE=true`): no
  notification resumes a turn that ended, so never end the turn to wait for a
  target. Before starting one, read [cloud-waits.md](references/cloud-waits.md)
  and wait as it says instead of **With notifications**.
- **Without notifications** (e.g. Codex's `codex exec`): while waiting, check the
  same process's output and exit status at least once per minute until it
  exits. Never write a `sleep`/`tail` loop here either.
- Never start a second process for the same wait. When the deadline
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
