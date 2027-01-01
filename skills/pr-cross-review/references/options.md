# pr-cross-review options

## Settings

Each value comes from, in order of precedence:

1. `config.local.conf` in the skill directory: the user's personal settings,
   ignored by git and optional. Set only the keys to change.
2. `config.conf` in the skill directory: the shared defaults, the only place
   defaults are defined. A missing key stops the script.

Both files use the same format, with LF or CRLF line endings:

- One `KEY=value` per line. Blank lines and lines whose first non-blank
  character is `#` are skipped.
- Spaces around the key and the value are trimmed. Everything after the first
  `=` is the literal value, keeping inner spaces and `=`: no shell evaluation,
  no quote removal, no inline comments.
- Examples: `MAX_REVIEWS=5`, `REVIEW_BODY_DIR=tmp/review drafts`.

Every script (`run_review.sh`, `review_status.sh`, `post_pr_comment.sh`)
checks both whole files before any GitHub lookup or reviewer launch. An
unknown key, a duplicate key, an empty value, a line without `=`, or an
unreadable file prints `error: <file>: ...` to stderr and exits 1.
`MAX_REVIEWS` is a decimal integer from 1
to 2147483647 without leading zeros.

`MAX_REVIEWS` is the normal per-PR limit for every PR; `run_review.sh` and
`review_status.sh` use the same effective value. To go past it on one PR, use
`--extra-review` with the user's approval; never edit either file for that.

The reviewer, its sandbox, permissions, and timeouts are settings of the
`run-reviewer` skill, not of this one. The model and effort can also be set
here, for each reviewer. Each comes from, in order of precedence:

1. `--model` / `--effort` given to `run_review.sh`.
2. This skill's `<REVIEWER>_MODEL` / `<REVIEWER>_EFFORT` for the reviewer that
   runs (`CODEX_*`, `CLAUDE_*`, `COPILOT_*`), unless it is `inherit`.
3. The `run-reviewer` skill's settings.

## Options

```
run_review.sh <pr-number> --author <claude|codex|copilot> [options] [-- <extra instructions>]
```

| Option | Notes |
|--------|-------|
| `--author <claude\|codex\|copilot>` | The agent asking for the review (required) |
| `--reviewer <claude\|codex\|copilot>` | The reviewer |
| `--model <model>`, `--effort <effort>` | The reviewer's model and reasoning effort |
| `--extra-review` | Run one review beyond `MAX_REVIEWS`, only after the user approved it. Rejected (exit 1) while the PR has fewer than `MAX_REVIEWS` cross-reviews. The success output then shows a count above the limit, e.g. `review-count: 4/3` |
| others | Passed to the `run-reviewer` skill as they are; its options reference lists them and which reviewer takes each. Not available here: `--check`, `--prompt-file`, `--output-file`, `--log-file` |

The launch options are validated, and the effective reviewer, model, and
effort decided, before any GitHub lookup. A reviewer that posts needs network
access. When the `run-reviewer` skill is not installed, the script exits 1
with `error: run-reviewer skill not found: <path>`.

Settings:

| Key | Meaning |
|-----|---------|
| `REVIEW_LANGUAGE` | Language of the review comment, as an English name (`Japanese`, `English`, ...) |
| `MAX_REVIEWS`     | Maximum cross-reviews per PR (all reviewers combined) |
| `REVIEW_BODY_DIR` | Directory for the comment body file `pr-<number>-review-<agent>.md`; relative paths start at the repository root. The script creates it and passes the exact file path in the prompt, single-quoted in the post command, so the path must not contain `'` or the quotes PowerShell treats alike, U+2018 to U+201B (exit 1 before any GitHub lookup) |
| `REVIEW_BODY_NOT_IGNORED` | `error` / `warn`: what to do when that file is not ignored by git |
| `REVIEW_BODY_PATH_ENFORCED` | `true` / `false`: `post_pr_comment.sh` rejects any other body file (and stdin) |
| `CODEX_MODEL`, `CODEX_EFFORT`, `CLAUDE_MODEL`, `CLAUDE_EFFORT`, `COPILOT_MODEL`, `COPILOT_EFFORT` | The model and effort given to that reviewer as `--model` / `--effort`, taken as they are (a copilot `default` leaves the choice to Copilot CLI). `inherit` (the shipped value) passes nothing, so the `run-reviewer` skill's setting applies |
| `CLOUD_REVIEW_RELAY_REPO` | Only in a cloud session: the relay repository, `<owner>/<repo>` (**Cloud sessions** below) |
| `CLOUD_REVIEW_TIMEOUT_SECONDS` | Only in a cloud session: how long to wait for the result of one request, a positive integer. The caller's own time limit for the script must be a few minutes longer |

The body file is removed after a successful post and kept on failure.

Before launching the reviewer, the script fetches the review context and puts
it in the prompt, which tells the reviewer not to look it up again nor to
re-run the test suite or linters: the PR's title and body, its linked issues in
the same repository (**Linked issues** below), on a re-review the body of the
latest cross-review (any agent), and the diff range with its `git diff --stat`. Every review, first or not, computes
the merge base with `git merge-base <base commit> <head commit>`; when that
fails, the script runs `git fetch --no-tags --quiet origin <base branch>` once
and tries again. The range is:

| Review | Range |
|--------|-------|
| First review | `<merge base>..<head>` |
| Re-review without commits after the previous review | `<merge base>..<head>`, read only as far as the previous must findings need it |
| Re-review, the merge base is an ancestor of the previously reviewed commit (the branch took in no base branch changes since) | `<previously reviewed commit>..<head>` |
| Re-review, it is not (the branch was rebased onto, or merged, newer base branch commits) | `<merge base>..<head>` |
| Re-review, git cannot tell (e.g. the previously reviewed commit is not available locally) | `<merge base>..<head>` |

In the last two cases the prompt says that the diff is the whole PR again, and
why. A re-review without new commits is rejected unless the latest cross-review
counted at least one must finding (`must=0` and a historical review without
counts are rejected). A stat git cannot compute is
written as `(diff stat unavailable)`. A failed GitHub lookup prints `error: failed to fetch the review context for PR
#<pr>`, and a merge base that is still missing prints `error: failed to find
the merge base of <base> and <head>`; both exit 2 without launching the
reviewer.

**Linked issues** are those the PR's body names right after a closing keyword
(`close`, `closes`, `closed`, `fix`, `fixes`, `fixed`, `resolve`, `resolves`,
`resolved`, in any case, with an optional `:`), as `#<n>`,
`<owner>/<repo>#<n>`, or the issue's URL: one reference per keyword, on the
same line, and none in code or HTML comments. A number that is a pull request is skipped; an issue
that cannot be read is a failed lookup. An issue linked only on the PR's page
is not found.

The prompt reaches the reviewer through stdin (a temp file that is always
removed), not the command line, so a long context cannot exceed the Windows
command-line limit. The post command in the prompt is
`bash '<post script>' <pr> '<body file>' <agent>`, except for Codex and
Copilot on Windows (`cygpath` available), whose PowerShell may not have Git
Bash on its `PATH`: they get
`& '<Git for Windows root>/bin/bash.exe' '<post script>' <pr> '<body file>' <agent>`.
The root comes from `cygpath -m /`. The `bin/bash.exe` wrapper sets up PATH
for commands such as `dirname`, which `usr/bin/bash.exe` can leave unavailable.
If the wrapper is missing, the review script exits 1 before querying GitHub
with `error: Git for Windows bash not found: <path>` on stderr.
For this PowerShell command, the prompt tells Codex (not Copilot) to request escalated
permissions on the first attempt when its sandbox is other than
`danger-full-access`.

The reviewer's own stdout/stderr never reaches the script's output. It goes to
a temp log that is always removed; on failure its last 40 lines go to stderr,
each cut to 300 characters and marked `... [truncated <n> chars]` when cut.

## Cloud sessions

With `CLAUDE_CODE_REMOTE=true`, `run_review.sh` launches no reviewer and needs no
`run-reviewer` skill. It starts the workflow `review.yml` (on `main`) of
`CLOUD_REVIEW_RELAY_REPO`, which has Codex run this script elsewhere with the
shared settings of the default branch, and waits for the PR comment that brings
the result.

- **Options:** `--author claude` (required) and `--extra-review`. Any other
  option, or `--`, exits 1 before any GitHub lookup.
- **Before the request:** the PR must be open and not from a fork (exit 1),
  because nobody would report that it was refused. The review limit and the
  check for new commits are those of a local run.
- **Result:** looked up every 15 seconds.
  - Success is a Codex review that was not on the PR before the request and
    whose `Reviewed commit:` is the head at the request or the PR's current head.
    Reviews of other commits are ignored.
  - A failure is a comment with the ID of this request. It gives the exit code
    and the `review-failure:` kind (`other` when it has none), and its `error:`
    lines go to stderr.
- **One request, one review:** the request is never sent twice. When its response
  is lost, the script looks for the run in the relay's list for 120 seconds.
- **Stopped runs:** the request is saved in the checkout's git directory
  (`pr-cross-review/pr-<number>.request`) until its result is known. A new run
  for the same head, with `--extra-review` given or not as before, waits for
  that result until the deadline of the first request instead of requesting a
  review. A request that does not fit is replaced.

| Exit code | `review-failure:` | Cause |
|---|---|---|
| 1 | `not-started` | The relay refused the request, or did not start within 120 seconds |
| 1 | `other` | The relay failed, or the posted review has no valid counts |
| 2 | `other` | GitHub lookups failed 10 times in a row while waiting; the request stays saved |
| 124 | `other` | No result within `CLOUD_REVIEW_TIMEOUT_SECONDS`: the other side does not accept the repository or the PR's author, is down, or has other reviews to do first. A review can still be posted later |

## review_status.sh

`review_status.sh <pr-number>` takes `--from <sha>` and any number of
`--mechanical <before-sha>..<after-sha>` (`SKILL.md` **Review status**). It reads the effective
`MAX_REVIEWS` and prints `review-count: <count>/<max>`,
`review-extra: <count>` (cross-reviews beyond `<max>`, which only
`--extra-review` runs can add; `0` otherwise), and
`review-latest: <comment-url>` (`none` without a cross-review), and
`review-latest-commit: <sha>` (the full 40-character commit in the latest
review's `Reviewed commit:` footer; `none` without a cross-review), followed
on the next line by `review-latest-findings: must=<n> optional=<n>`.
It reports `review-latest-findings: none` without a review, or
`review-latest-findings: unknown` for a historical review without counts.
`review-head: <sha>` and `review-head-content: <value>` follow. Exit codes:
0 success (also with `review-head-content: unknown (<reason>)`), 1 usage/config
error, 2 GitHub lookup failed.

To judge the head, it compares git trees: the head is a `clean-sync` when its
tree is the one that `git merge-tree` gives for the reviewed commit and the
merge base of the head and the base branch. It fetches the base branch, and the
commits missing locally, from `origin`, only when the head is not the reviewed
commit, and updates no branch. A rebase that git finished without conflicts can
still be `changed`, when taking in the base branch at once conflicts or gives
another result; git older than 2.38 gives `unknown`.

## Exit codes of run_review.sh

| Code | Meaning |
|------|---------|
| 0 | Review posted (`review-posted: <url>`, `review-count: <count>/<max>`, then `review-findings: must=<n> optional=<n>` on stdout). When the reviewer posted more than once, the latest comment is reported, the count includes all of them, and a `warning:` line on stderr lists the earlier comment URLs |
| 1 | Usage/config error, `run-reviewer` skill not found, nested launch from a reviewer, Git for Windows bash not found, review limit reached (or `--extra-review` below the limit), no new commits since the last review when it counted no must findings, or the reviewer exited without posting |
| 2 | GitHub lookup failed (PR head, comment history, or review context) or merge base not found |
| 124 | Codex hard timeout, or no result in time in a cloud session |
| 125 | Codex heartbeat timeout (hang suspected) |
| 75 | The reviewer, other than copilot, stopped on its usage limit (`reviewer-quota-exhausted: <agent>`, `reviewer-quota-detected-at: <time>`, and `reviewer-quota-reset: <reset-time>` on stdout) |
| other | Exit status of `codex exec` / `claude -p` / `copilot` |

Except for 0, 75, and a run stopped by INT or TERM (130 or 143), the last two
lines on stdout are `review-failure: <kind>` and `review-next: <instruction>`.
The kind depends only on how far the run got, not on the cause:

| `review-failure:` | Exit codes |
|---|---|
| `not-started` | 1 and 2 before the reviewer was launched. A failed `gh` or `git` command can also end the run with its own exit code and without an `error:` line |
| `not-posted` | 1 when the reviewer ended normally and the lookup found no new review comment |
| `other` | Every other failure after the launch: 1 for a posted review without valid counts, 2 for a failed lookup after the review, 124, 125, and the reviewer's own exit status, even when it is 130 or 143 |

## post_pr_comment.sh

The reviewer must post through this script: the scripts count reviews by the
footer it adds.

The last non-empty line of the body must be
`review-findings: must=<n> optional=<n>` (non-negative integers; both 0
without findings). The counts are recorded in the provenance footer after
`Reviewed commit:`. Missing or malformed counts prevent posting and exit 1 with this stderr message:
`error: review body must end with "review-findings: must=<n> optional=<n>"`.

The footer also records the model and reasoning effort the review wrapper
launched the reviewer with (after `--model` / `--effort` and config are
applied; `default` when Copilot CLI decided):

```text
_Reviewed by <Codex|Claude|Copilot>. Posted via pr-cross-review skill._
Reviewer model: <model>
Reasoning effort: <effort>
Reviewed commit: <sha>
review-findings: must=<n> optional=<n>
```

Without these values from the wrapper (or with whitespace in them), posting
exits 1 with
`error: PR_CROSS_REVIEW_REVIEWER_MODEL and PR_CROSS_REVIEW_REVIEWER_EFFORT must be set without whitespace`.

The script posts at most one review per run, so the reviewer can safely run it
again when it cannot tell whether the post went through. The wrapper passes
the IDs of this reviewer's review comments that were on the PR before the run
in `PR_CROSS_REVIEW_COMMENT_IDS_BEFORE`: separated by one space, or `none`
when there were none. When it is unset or has any other form, nothing is
posted and the script exits 1 with
`error: PR_CROSS_REVIEW_COMMENT_IDS_BEFORE must be "none" or space-separated comment IDs`.

After the checks of the body and the PR, right before posting, the script
looks for a review comment of the same reviewer that is not among those IDs:

| Result | Behavior |
|---|---|
| None | Posts the comment |
| Found | Posts nothing (a corrected body is not posted either), prints only the URL of the latest such comment on stdout and `info: this run's review is already posted; not posting again` on stderr, and exits 0 |
| Lookup failed | Posts nothing and exits 2 with `error: failed to query review comments for PR #<pr>` |
