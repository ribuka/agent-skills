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
