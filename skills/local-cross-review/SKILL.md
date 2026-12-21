---
name: local-cross-review
description: Have another coding agent review the commits of the current branch without GitHub or a remote, and save the review as a markdown file committed to the repository. Use when a cross-review is wanted in a repository without a GitHub remote, or when the user asks for a local review kept in markdown, e.g. "local-cross-review", "ローカルでクロスレビューして", "レビューを md に残して". Handles re-reviews and a per-branch review limit.
disable-model-invocation: false
---

# Local cross-review

Launch another coding agent as a non-interactive reviewer for the commits of
the current branch. The script saves the review to
`docs/reviews/<branch>/review-<n>.md` (configurable directory); you add the
replies and commit the file, so that the review stays in the history.

```
bash ~/.agents/skills/local-cross-review/scripts/run_review.sh --author <claude|codex|copilot> [--issue <file>]...
```

- `--author` (required): yourself, the agent asking for the review: `claude`
  for Claude Code, `codex` for Codex, `copilot` for GitHub Copilot.
- `--reviewer <claude|codex|copilot>`, `--model <model>`, `--effort <effort>`: who
  reviews. Each one omitted takes its configured default; `--model` and
  `--effort` come from this skill's settings for that reviewer, or from the
  `run-reviewer` skill's when those are `inherit`.
- `--issue <file>`: a markdown file with the specification or acceptance
  criteria (e.g. under `docs/issues/`). Repeatable. Files are never searched
  for automatically.
- `--base <branch>`: the local branch to merge into. The default is
  configured (`main`).
- `-- <text>` at the end adds instructions to the review prompt.

Other options, settings, and the checks before the launch are in
[references/options.md](references/options.md). The `run-reviewer` skill
launches the reviewer and holds the launch defaults.

## Steps

1. Commit your changes: only commits are reviewed, and the script refuses to
   run with uncommitted changes. Then run the script. It can take up to about
   30 minutes, so run it in the background if your tooling supports that, and
   wait for it to finish.
2. Read only the saved file (`review-saved:`).
   - **must >= 1:** fix every must finding, write what you did under
     `## Replies` for each finding, commit the fixes together with the review
     file, and run the script again.
   - **must = 0:** do not request another review. Write the replies (why each
     optional suggestion was not adopted) and commit the review file.
3. Tell the user, and do not retry on your own, when the review limit is
   reached, the script fails, or the reviewer's usage limit is exhausted
   (state the reset time).

Change nothing above `## Replies` in a review file: the scripts read its
frontmatter. Never name another file `review-<n>.md` in that directory: the
scripts take it for a review and stop when they cannot read it. Do not change
files or commit while a review is running.

## Result

- Success: exit 0 and

  ```
  review-saved: docs/reviews/<branch>/review-1.md
  review-count: 1/3
  review-findings: must=1 optional=2
  ```

  `review-count` is the number of reviews of this branch including this one,
  and the limit. A `warning:` on stderr means the reviewer changed the
  repository; check those paths, nothing was reverted.
- Failure: a non-zero exit with an `error:` line on stderr. No review file is
  written, and the attempt does not count. When the reviewer created a file at
  the path of the review, that file is kept and the review text is on stderr.
- Reviewer's usage limit: exit 75 with `reviewer-quota-exhausted: <agent>`,
  `reviewer-quota-detected-at: <time>`, and
  `reviewer-quota-reset: <reset-time>` on stdout.

At most `MAX_REVIEWS` reviews run per branch. Only when the user approved one
more review, add `--extra-review`: it runs exactly one review beyond the
limit, and each further one needs a new approval. Never edit the settings to
get past it.

## Review status

```
bash ~/.agents/skills/local-cross-review/scripts/review_status.sh [--base <branch>]
```

Prints, without running a review:

```
review-count: 1/3
review-latest: docs/reviews/<branch>/review-1.md
review-latest-commit: <sha>
review-latest-findings: must=1 optional=2
review-unreviewed-changes: yes
```

Without a review, the `review-latest*` values are `none`.
`review-unreviewed-changes` is `no` when nothing but review files changed
since the reviewed commit, so committing the replies keeps it `no`.
