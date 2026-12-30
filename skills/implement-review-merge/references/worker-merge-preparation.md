# Worker mode: Merge preparation

Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

Execute steps 8–9 only after the Coordinator
requests it. This usually starts in a new conversation: rebuild the
state from the Coordinator's handoff, `gh pr view <pr-number>` (without
`--comments`), and the `pr-cross-review` status script
(`bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>`)
before step 8. Read only the latest review comment, and use the larger
of the handed-off review count and the printed `review-count: <count>/<max>`.

Run that script with these options when the handoff has what they need:

- `--mechanical <before-sha>..<after-sha>` for each `sync:` line (**Sync
  lines** in [worker.md](worker.md)), in the same order.
- `--from <sha>` for a head the user approved merging without a further
  review, only while `review-latest:` is still the URL the handoff gives with
  that approval: a newer review ends the approval.

Its `review-head-content:` line decides, before step 8, whether the head needs
a re-review:

| Value | What to do |
|---|---|
| `same`, `clean-sync` | No re-review: go on to step 8, and do not report the head as unreviewed. |
| `changed`, `none` | The content changed after the review. Run steps 6–7 on it within the review limit, or report the unreviewed commits as a blocker if the limit is reached. |
| `unknown (<reason>)` | Run the script once more. If the value is still `unknown`, report it with the reason as a blocker. |

After the rebase, run local tests only when you resolved conflicts or
changed code; otherwise leave the synced head to CI.
Report any `sync:` lines, the CI-verified head (full SHA) with its CI result
(`success` or `failure`, naming failed checks), local test results
(when local tests were not re-run, why: no rebase, or a rebase without
conflicts), review status, total review count, unresolved must findings, any
blockers, and `follow-up candidates:` (**Follow-up candidates**). Confirm CI
completion (success or failure) on the synced head before `worker_done`;
never hand off with `CI pending`. Report monitor-error as a blocker.
Do not merge.
