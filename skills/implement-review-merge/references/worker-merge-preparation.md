# Worker mode: Merge preparation

Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

Execute steps 8–9 only after the Coordinator
requests it. This usually starts in a new conversation: rebuild the
state from the Coordinator's handoff, `gh pr view <pr-number>` (without
`--comments`), and the `pr-cross-review` status script
(`bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>`,
which prints `review-count: <count>/<max>`,
`review-latest: <comment-url>`, `review-latest-commit: <sha>`, and
`review-latest-findings: must=<n> optional=<n>`)
before step 8. Read only the latest review comment, and use the larger
of the handed-off review count and the printed count.

If `review-latest-commit` differs from the PR's `headRefOid`, decide before
step 8 whether the head needs a re-review. The **starting points** are
`review-latest-commit` and, when the handoff names one, the head the user
approved merging without a further review. Take the first case that applies:

1. The approved head is the current `headRefOid`: no re-review.
2. The handoff's `sync:` lines (**Sync lines** in [worker.md](worker.md))
   connect a starting point to the current head: no re-review. Leave out the
   `sync: none` and `sync: aborted` lines; then the last line, or the last
   several lines in a row, must meet all of these, whatever older lines say:
   - The first one's before SHA is a starting point.
   - Each following one's before SHA is the after SHA of the line above it.
   - The last one's after SHA is the current `headRefOid`.
   - Every one's `resolution` is `none` or `mechanical`.
3. The head has the content of the starting point with a newer `main` taken
   in without conflicts: no re-review. Run `git fetch --prune origin`, then
   these commands, where `<new>` is `headRefOid`, `<old>` is the approved head
   if the handoff names one and otherwise `review-latest-commit`, and `<base>`
   is the output of the first command:

   ```bash
   git merge-base origin/main <new>
   git merge-tree --write-tree <base> <old>
   git rev-parse "<new>^{tree}"
   ```

   This case applies only when all three exit `0` and the last two print the
   same tree ID. Then report, in place of all the handoff's `sync:` lines, the
   one line `sync: <old> -> <new> resolution=none re-reviewed=no` (full SHAs).
4. Anything else (different tree IDs, a failed command, `<old>` not available
   locally): the content changed after the review. Run steps 6–7 on it within
   the review limit, or report the unreviewed commits as a blocker if the
   limit is reached.

In cases 1–3 go on to step 8, and do not report the head as unreviewed.

After the rebase, run local tests only when you resolved conflicts or
changed code; otherwise leave the synced head to CI.
Report the `sync:` lines, the CI-verified head (full SHA) with its CI result
(`success` or `failure`, naming failed checks), local test results
(when local tests were not re-run, why: no rebase, or a rebase without
conflicts), review status, total review count, unresolved must findings, any
blockers, and `follow-up candidates:` (**Follow-up candidates**). Confirm CI
completion (success or failure) on the synced head before `worker_done`;
never hand off with `CI pending`. Report monitor-error as a blocker.
Do not merge.
