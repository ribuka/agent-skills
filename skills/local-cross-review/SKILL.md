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
2. Read only the saved file (`review-saved:`). First settle which must findings
   you decline: only those that a line of the `## Out of scope` section of the
   specification (`--issue`) excludes, and never one about a security or data
   loss problem that this branch newly introduces. Quote that line under
   `## Replies`, change no code for the finding, and tell the user at the end
   which findings you declined, each with its line. A finding declined this
   way counts as resolved: leave it out of the must counts below.
   - **must >= 1** (except the next case): fix every must finding, write what
     you did under `## Replies` for each finding, commit the fixes together
     with the review file, and run the script again; when `review-count` is
     already at its limit, go to step 3 instead of running it.
     - For each finding, put the broken rule into words and check every place
       in this branch's changes where the same rule applies. Fix the places
       you find together, and change nothing else.
     - Prefer a fix that removes code or special cases over one that adds them.
   - **must >= 2 in the second or a later review** (`review-count` is 2 or
     more, also at the limit; the must findings declined with a quoted line do
     not count): if the repository's instructions (e.g.
     `AGENTS.md`) say how to proceed in this case, follow them instead of the
     rest of this item. Otherwise, do not fix anything and do not run the
     script again:
     1. Write under `## Replies` that you stopped here, and commit the review
        file.
     2. Tell the user the following, and wait for the answer:
        - the number of must findings in each review so far;
        - which of the remaining findings your own earlier fixes caused;
        - your recommendation: redo a smaller change on a new branch (and what
          to leave out of it), or keep fixing this one.
     3. If the user chooses to keep fixing, fix and re-review as in
        **must >= 1**. If the next review again has 2 or more must findings,
        stop again.
   - **must = 0** (also when you declined every must finding): do not request
     another review. Write the replies (why each optional suggestion was not
     adopted) and commit the review file.
3. When the script fails or the review limit is reached, judge by the `error:`
   line; the exit code alone does not tell these cases apart.
   - **Refused before the launch because of a slip of yours** (your own changes
     or the previous review file left uncommitted, a wrong option or path,
     `--extra-review` left out although the user already approved it): no
     review has started and none is counted. Correct it and run the script
     again yourself; do not ask the user. If the same refusal comes back, treat
     it as the next case.
   - **Anything else:** tell the user, and do not retry on your own. This
     covers the review limit without an approved extra review (also when step 2
     sent you here without running the script), the reviewer's exhausted usage
     limit (state the reset time), any other failure, and a refusal you could
     only get past by changing the settings or by committing or discarding
     changes that are not yours.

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
