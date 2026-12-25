# Worker mode: Implementation

Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

Execute steps 1–7, then wait for CI on the PR's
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
