---
name: pr-cross-review
description: Have another coding agent review a GitHub pull request and post the review as a PR comment. Use after opening or updating a pull request when a cross-review is wanted. Handles re-reviews (the commits since the previous review, or the whole PR again when the branch took in base branch changes or the previously reviewed commit is not available locally), a per-PR review limit, timeouts, and confirms that the comment was actually posted.
disable-model-invocation: false
---

# PR cross-review

Launch another coding agent as a non-interactive reviewer for a pull request
of the current repository. Run the script from the repository root (it uses `gh` in
the current checkout).

```
bash ~/.agents/skills/pr-cross-review/scripts/run_review.sh <pr-number> --author <claude|codex|copilot>
```

- `--author` (required): yourself, the agent asking for the review: `claude`
  for Claude Code, `codex` for Codex, `copilot` for GitHub Copilot.
- `--reviewer <claude|codex|copilot>`, `--model <model>`, `--effort <effort>`: who
  reviews. Each one omitted takes its configured default; `--model` and
  `--effort` come from this skill's settings for that reviewer, or from the
  `run-reviewer` skill's when those are `inherit`.
- `-- <text>` at the end adds instructions to the review prompt (for example
  what to focus on).

Other options are in [references/options.md](references/options.md). The
`run-reviewer` skill launches the reviewer and holds the other launch
defaults (reviewer, timeouts, ...). The review's own defaults live in
`~/.agents/skills/pr-cross-review/config.conf`; the user's git-ignored
`config.local.conf` beside it overrides any of its keys (format and keys in
the reference).

## Result

- Success: the script prints `review-posted: <comment-url>` and
  `review-count: <count>/<max>` (cross-reviews on the PR including this one,
  and the per-PR limit), then `review-findings: must=<n> optional=<n>` on
  the next line, and exits 0. The reviewer's own reply is not printed.
  When the reviewer posted more than once, the latest comment is reported,
  the count includes all of them, and a `warning:` line on stderr lists the
  earlier comment URLs.
  Read only that comment and address it:
  `gh api repos/{owner}/{repo}/issues/comments/<id> --jq .body`, where `<id>`
  is the number after `#issuecomment-` in the URL. Do not read all PR comments
  (`gh pr view --comments`); they include every earlier review.
- Failure: non-zero exit with an `error:` line on stderr, followed by the tail
  of the reviewer's log when the reviewer ran. The exit code (listed in
  references/options.md) alone does not tell these cases apart; read the
  `error:` line too:
  - **Your own mistake, rejected before the reviewer started:** a wrong option
    or PR number; `error: PR #<n> has no commits after the previous review
    (<sha>)` while you have commits of your own that you did not push; or
    `--extra-review` left out for an extra review the user already approved.
    Correct it (push the commits) and run the script again, without asking or
    reporting. If the same rejection comes back, treat it as any other
    failure. Raising the limit in the settings, or adding `--extra-review`
    without an approval, is never a correction.
  - **Review not posted:** exit 1 with `error: <Agent> exited successfully, but
    no new review comment was found for PR #<n>`. Run the script again on the
    same head with the same arguments, at most once per head. This includes
    `--extra-review`: a run that posted nothing does not use up the approval.
    If the review is not posted again, report it. Never take the unposted body
    as the review's result, and never post it by hand.
  - **Any other failure**, such as the review limit, the `no commits after the
    previous review` rejection with nothing to push, invalid settings, a
    missing skill or CLI, a failed GitHub lookup, a timeout, or a failure of
    the reviewer's CLI: report it, and do not run the script again.

  In the first two cases no review was posted, so the attempt does not count
  toward `MAX_REVIEWS`. When the new run ends in another way, follow what this
  section says about that result.
- Reviewer quota exhausted: exit 75 with `reviewer-quota-exhausted: <agent>`,
  `reviewer-quota-detected-at: <time>`, and `reviewer-quota-reset: <reset-time>`
  on stdout. `<time>` is when the failure was detected (ISO 8601 local time),
  shortly after the reviewer's message; a reset phrase without a date means
  its occurrence nearest to `<time>`. `<reset-time>` is the
  reset time the reviewer stated (an ISO 8601 time, or its own phrase such as
  `resets 10:10am (Asia/Tokyo)`), or `unknown`. No review was posted, so the
  attempt does not count toward `MAX_REVIEWS`. Report all three lines.

## Review status

To get the review count and the latest review without running a review (for
example when resuming work on a PR), run:

```
bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number>
```

It prints `review-count: <count>/<max>`, `review-extra: <count>` (reviews
beyond `<max>`, see below), `review-latest: <comment-url>`, and
`review-latest-commit: <sha>` (the commit the latest review saw; both are
`none` when the PR has no cross-review), then on the next line
`review-latest-findings: must=<n> optional=<n>`. Without a review the latter
is `review-latest-findings: none`; historical reviews without counts report
`review-latest-findings: unknown`. It exits 0 (other exit codes are in
references/options.md). Read the latest review the same way as above. To
check whether the latest review saw the PR's current head, compare
`review-latest-commit` with
`gh pr view <pr-number> --json headRefOid --jq .headRefOid`; there is no
need to read the review comment.

## Rules the scripts enforce

- The first review covers the whole PR. A re-review covers the commits added
  since the previous review, or the whole PR again (from the merge base) when
  the branch took in base branch changes after that review (rebase or merge) or
  the previously reviewed commit is not available locally. Re-running without
  new commits is rejected.
- At most `MAX_REVIEWS` (the effective setting) cross-reviews per PR, all
  reviewers combined; `review-count: <count>/<max>` prints it.
- Extra review beyond the limit: only when the user approved one more review
  for this PR, add `--extra-review` to the review script. It runs exactly one
  review and is rejected while the PR is still below the limit. Each further
  extra review needs a new approval. Never edit `config.conf` or
  `config.local.conf` to get past the limit on a pull request; those files
  are the user's standing settings.
- A reviewer cannot launch another review (nested runs are rejected).
- The script fetches the PR, its linked issues, the previous review, and the
  diff range for the reviewer, and tells it not to look them up again nor to
  re-run the test suite or linters. A failed lookup exits 2 before the
  reviewer starts (details in references/options.md).
- The reviewer must post through `scripts/post_pr_comment.sh`, which adds the
  footer the scripts use to count reviews. The footer also records the
  reviewer's model and reasoning effort (`Reviewer model:` and
  `Reasoning effort:` lines). Do not post review comments by hand with that
  footer.
- Each finding heading must start with `[must]` (must fix before merging) or
  `[optional]` (safe to leave unadopted), without P0-P3 severity labels.
  The body's last non-empty line must be exactly
  `review-findings: must=<n> optional=<n>` with non-negative integer counts
  (both zero without findings). Re-reviews count unresolved previous must
  findings and new findings in the diff, never repeat unadopted optional
  suggestions. The posting script records these counts beside `Reviewed commit:`
  in the footer. Missing or malformed counts prevent posting, exit 1, and print
  `error: review body must end with "review-findings: must=<n> optional=<n>"`
  to stderr.
- The reviewer writes the comment body to `<REVIEW_BODY_DIR>/pr-<number>-review-<agent>.md`
  (default `tmp/`, from the repository root). The run stops if git would not
  ignore that file, and `post_pr_comment.sh` rejects any other body file
  (both configurable).

The run can take up to about 30 minutes, so run it in the background if your
tooling supports that.

Do not redirect the script's output to a file in the working tree (for
example `> review_out.txt`). Use your tool's background-execution output
instead; if you must capture it to a file, create it with `mktemp` outside the
repository and delete it afterwards.
