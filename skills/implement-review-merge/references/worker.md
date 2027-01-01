# Worker mode: rules for both phases

Read this file, and the one for your phase, before your first step. The
worker rules in `SKILL.md`'s **Execution modes** apply too.
Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

- In both phases, report as a blocker, with the reason, a local test
  failure you believe is not caused by the diff but cannot run on
  `main` (**Local test failures** in
  [Verification](verification.md)); never judge it unrelated.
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
  [Verification](verification.md).
- In both phases, also include `declined must findings:` in `worker_done`,
  as **Declined must findings** defines it.
- **Sync lines:** a rebase onto `main` (step 8) that had conflicts resolves
  them in one of two ways:
  - **mechanical**: the resolution only keeps both sides' changes as they
    are, or only moves lines; no re-review.
  - **newly written**: it writes text or logic no cross-review has seen,
    e.g. re-applying this PR's change to a file or section `main` added or
    rewrote.

  In both phases, report each **mechanical** one in `worker_done` as
  `sync: <before-sha>..<after-sha> mechanical files=<path>,<path>`: the heads
  right before and right after that rebase, as full SHAs. First copy every
  `sync:` line of the handoff you got, unchanged, then add those of this phase,
  oldest first. Write no `sync:` line for any other sync: `review_status.sh`
  recognizes a sync without conflicts by itself.
- Judge criteria and how to verify them as
  [Verification](verification.md) says:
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
- Preserve the `pr-cross-review` per-PR review limit (`MAX_REVIEWS`)
  across all phases and dispatches.
- Report completion or failure using the ORCA Orchestration protocol.
- **Resumed phase:** when the worktree already holds work that neither
  this conversation nor the brief accounts for (commits not on
  `origin/main`, uncommitted changes, or a pull request; an
  Implementation phase retried after a stop), the brief is the earlier
  attempt's and lacks the Coordinator's handoff. Before any other step,
  ask the Coordinator for the handoff with the ORCA Orchestration `ask`
  command and end the turn; continue only after the answer wakes you. Then
  rebuild the state, as Merge preparation does:
  `gh api --method GET "repos/{owner}/{repo}/pulls/<pr-number>" --jq '{title, body, state, merged, base: .base.sha, head: .head.sha}'`,
  `bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>`,
  the latest review comment only, and `git status` for changes left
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
