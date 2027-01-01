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

In a Claude Code cloud session (`CLAUDE_CODE_REMOTE=true`), no reviewer can run,
so the same command has Codex review the PR elsewhere through GitHub Actions,
waits, and reports the result as below. Only `--author claude` and
`--extra-review` are available there; any other option is an error. When the
script was stopped while it waited (e.g. by a tool timeout), run it again with
the same arguments: it goes on waiting for the same review and does not request
a second one.

## Result

- Success: the script prints `review-posted: <comment-url>` and
  `review-count: <count>/<max>` (cross-reviews on the PR including this one,
  and the per-PR limit), then `review-findings: must=<n> optional=<n>` on
  the next line, and exits 0. The reviewer's own reply is not printed.
  When the reviewer posted more than once, the latest comment is reported,
  the count includes all of them, and a `warning:` line on stderr lists the
  earlier comment URLs.
  Read only that comment and address it:
  `gh api --method GET "repos/{owner}/{repo}/issues/comments/<id>" --jq .body`,
  where `<id>` is the number after `#issuecomment-` in the URL. Do not read all
  PR comments; they include every earlier review.
- Failure: non-zero exit with an `error:` line on stderr in most cases, followed
  by the tail of the reviewer's log when the reviewer ran. The last two lines on
  stdout are `review-failure: <kind>` and `review-next: <instruction>`. Do what
  `review-next:` says; when the new run ends in another way, follow the result
  of that run.

  | `<kind>` | Meaning |
  |---|---|
  | `not-started` | The run ended before the reviewer was launched |
  | `not-posted` | The reviewer ended normally, but posted no review |
  | `other` | Any other failure after the launch |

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
bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr-number> [--from <sha>] [--mechanical <before-sha>..<after-sha>]...
```

It prints `review-count: <count>/<max>`, `review-extra: <count>` (reviews
beyond `<max>`, see below), `review-latest: <comment-url>`, and
`review-latest-commit: <sha>` (the commit the latest review saw; both are
`none` when the PR has no cross-review), then on the next line
`review-latest-findings: must=<n> optional=<n>`. Without a review the latter
is `review-latest-findings: none`; historical reviews without counts report
`review-latest-findings: unknown`. It exits 0 (other exit codes are in
references/options.md). Read the latest review the same way as above.

Two more lines tell whether the PR's current head has reviewed content; there
is no need to read the review comment or to compare commits yourself:
`review-head: <sha>` (the head that was judged) and
`review-head-content: <value>`.

| `<value>` | Meaning |
|---|---|
| `same` | The head is the reviewed commit |
| `clean-sync` | The head has the reviewed content, and only took in the base branch without conflicts (any number of rebases or merges) |
| `changed` | The head has content that no review saw |
| `unknown (<reason>)` | It cannot be judged, e.g. a commit cannot be fetched, or the base branch already contains the head |
| `none` | The PR has no cross-review, and `--from` was not given |

- `--from <sha>`: judge from this commit instead of `review-latest-commit`,
  e.g. a head the user approved without a review.
- `--mechanical <before-sha>..<after-sha>`: the heads before and after a rebase
  whose conflicts were resolved without writing anything new. The comparison
  alone calls such a head `changed`; with this option, `<after-sha>` counts as
  reviewed when `<before-sha>` does. Repeat it for several rebases, oldest
  first.
- Every SHA is a full 40-character one.

## Rules the scripts enforce

- At most `MAX_REVIEWS` (the effective setting) cross-reviews per PR, all
  reviewers combined; `review-count: <count>/<max>` prints it.
- Extra review beyond the limit: only when the user approved one more review
  for this PR, add `--extra-review` to the review script. It runs exactly one
  review and is rejected while the PR is still below the limit. Each further
  extra review needs a new approval. Never edit `config.conf` or
  `config.local.conf` to get past the limit on a pull request; those files
  are the user's standing settings.
- Without commits after the latest review, a re-review runs only while that
  review has must findings, and covers only those: the reviewer judges from
  the PR's current title and body, its linked issues, and the code whether
  each is resolved. So findings fixed only in the PR's description or the
  Issue need no commit; never add an empty one. It counts toward
  `MAX_REVIEWS` like any other review.
- A reviewer cannot launch another review (nested runs are rejected).
- Never post a review comment by hand with the footer of the reviewer's
  comments: the scripts count reviews by it.
- Each finding heading starts with `[must]` (must fix before merging) or
  `[optional]` (safe to leave unadopted). On a re-review, the must count
  includes the previous must findings that are still unresolved.

What a review covers, the context the script collects, the checks of the
footer and the count line, and the body file are in
[references/options.md](references/options.md).

The run can take up to about 30 minutes, or about 65 minutes in a Claude Code
cloud session, so run it in the background if your tooling supports that. Give
your tool a longer timeout than that: a shorter one stops the script before it
can report the result. In a cloud session the time is the setting
`CLOUD_REVIEW_TIMEOUT_SECONDS` plus a few minutes; go by it when the user
changed it.

Do not redirect the script's output to a file in the working tree (for
example `> review_out.txt`). Use your tool's background-execution output
instead; if you must capture it to a file, create it with `mktemp` outside the
repository and delete it afterwards.
