# Pull request

## Agent review

- Follow the `implement-review-merge` skill for the review cycle (review, fix, sync with `main`, merge) and the `pr-cross-review` skill for running a review. Those skills and the review scripts are the source of truth; this section only adds repository rules.
- NEVER invoke `codex`/`claude` or `gh pr comment` directly for a review.
- Only the agent that created the pull request may request cross-reviews.
- Do not request a cross-review for a version bump (`bump-version` skill).
- Request a re-review only after pushing a commit that fixes review findings, after fixing must findings in the pull request description or the Issue without a commit, or when a sync with `main` changed the implementation in substance. Otherwise do not request one (e.g. when the previous review had no findings, or when you only explained or disputed a finding without fixing anything).
- Reply on the pull request to every finding, stating what changed or why it was deferred.
- A review run uses the `pr-cross-review` skill in the main checkout (the skill is symlinked from there), so changes to `skills/pr-cross-review/` made in another worktree are not used for the review of their own pull request. If a change to the skill breaks a review run, report it instead of working around it.

## Merge conditions

- The branch is in sync with the latest `main`, and all CI checks have succeeded on that state.
- No unresolved must findings remain. The only exception is a must finding declined by quoting a line of the Issue's `## Out of scope` (or, without an Issue, of the pull request description's) that excludes it, as `implement-review-merge` defines and reports in `declined must findings:`; it counts as resolved. Any other deferred or disputed must finding, or reaching the `pr-cross-review` per-PR review limit (`MAX_REVIEWS`) with must findings left, requires user confirmation before merge. Optional suggestions do not block merging; reply with the reason for not adopting each one and report valuable suggestions as follow-up candidates per `implement-review-merge`.

## Model labeling

- **ALWAYS** add exactly one model-family label:
  - `model:gpt`
  - `model:claude`
- Create the required label if it does not exist.
- **NEVER** create any other `model:*` label.

## Implementation information

- **ALWAYS** end the pull request description with the following lines, after all other content and just before any attribution line:
  - `Implementation agent: <agent>`
  - `Implementation model: <exact model>`
  - `Reasoning effort: <reasoning effort>`
- NEVER guess the values of `Implementation model:` and `Reasoning effort:`; write the values looked up with the `show-model` skill.

Example:

```text
Implementation agent: Claude Code
Implementation model: claude-opus-5-5
Reasoning effort: high
```

## Attribution

- NEVER include session URLs (e.g. `https://claude.ai/code/session_...`) in pull request descriptions.
  - Omit the trailing session link.
- The "Generated with Claude Code" line is allowed.
