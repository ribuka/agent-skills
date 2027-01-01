---
name: review-reset
description: Diagnose why the cross-reviews of a GitHub pull request do not settle, recommend how to go on, and, once starting over is approved, rewrite the issue and close the pull request so that it can be implemented again. Use when a pull request still has must findings after several cross-reviews or reached its review limit, or when asked e.g. "review-reset", "レビューが収まらない原因を診断して", "この PR を閉じて Issue からやり直して".
disable-model-invocation: false
---

# Review reset

Find out why a pull request keeps getting must findings, and prepare a fresh
start when that is the way out. Run it in a checkout of the pull request's
repository; `<pr>` is the pull request's number.

| Mode | When | Changes |
|---|---|---|
| `midway <pr>` | Must findings remain, and reviews are left | Nothing |
| `limit <pr>` | The review limit is reached | Nothing |
| `prepare <pr>` | Only when starting over is approved (see `prepare`) | The issue and the pull request |

Implementing the issue again is not part of this skill: the caller does it
for the issues that `prepare` reports as `ready`.

## Diagnosis: `midway` and `limit`

Read only: do not change, comment on, or label the issue or the pull request,
and do not change or commit code. A closed or merged pull request can be
diagnosed too.

### 1. Read

- The pull request:
  `gh api --method GET "repos/{owner}/{repo}/pulls/<pr>" --jq '{title, body, state, merged, base: .base.sha, head: .head.sha}'`.
- The body of every issue it closes:
  `gh api --method GET "repos/{owner}/{repo}/issues/<n>" --jq '{title, body, is_pr: (.pull_request != null)}'`.
  - Those are the issues that the pull request's body names right after a
    closing keyword on the same line: `close`, `closes`, `closed`, `fix`,
    `fixes`, `fixed`, `resolve`, `resolves`, or `resolved`, in any case, with
    an optional `:`, then `#<n>`, `<owner>/<repo>#<n>`, or the issue's URL. One
    issue per keyword; ignore code and HTML comments.
  - Leave out another repository's issues, a number you already have, and a
    number whose `is_pr` is `true`: never treat a pull request as an issue.
  - When one cannot be read, stop and report it: diagnose nothing and change
    nothing (in `prepare`, end with `review-reset: failed <reason>`).

  Without one, the issue is `none`, and
  the pull request's body stands in for the issue below.
- The review count and limit:
  `bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr>`
  (`review-count: <count>/<max>`).
- Every cross-review and the replies to them, oldest first:
  `gh api --method GET --paginate "repos/{owner}/{repo}/issues/<pr>/comments"`. A
  cross-review is a comment whose footer has
  `Posted via pr-cross-review skill`.
- The parts of the diff that the findings are about:
  `git fetch origin pull/<pr>/head`, then
  `git diff $(git merge-base <base> <head>)..<head> -- <path>`.
  To see what a review was answered with, read the commits after its
  `Reviewed commit:`.

### 2. Classify every must finding

Take the must findings of every review one by one and give each the first
class of this table, from the top, whose condition holds:

| Class | Condition |
|---|---|
| `outside-diff` | The pull request does not change the code the finding is about. |
| `added-mechanism` | It is about a mechanism that the issue does not ask for and that was added to answer an earlier finding. Name that earlier finding too. |
| `issue-gap` | It is about a point the issue does not decide, or on which the issue contradicts itself. Name the undecided point too. |
| `unlikely-case` | The reasoning is right, but no path that occurs in the actual use of this repository can be shown. |
| `implementation-mistake` | None of the above: a mistake in the implementation or its tests. |

- The **source** of a finding is the undecided point for `issue-gap`, and the
  mechanism for `added-mechanism`. When the earlier finding that the mechanism
  answered leads back, directly or through other added mechanisms, to an
  `issue-gap`, the source is that undecided point instead: the mechanism only
  fills the gap. The other classes have no source. Findings about different
  symptoms of one mechanism or one undecided point share one source.
- A point that the issue's body decides now is not undecided, even if it was
  when the finding was posted.
- Never classify a finding about security or data loss as `unlikely-case`.
- Judge also whether each finding was valid.

### 3. Recommend

`limit`: the first of these, from the top, that holds. The remaining must
findings are those of the latest review.

1. `restart`: must findings from one source came up in two or more reviews,
   and that mechanism or undecided point is still in the pull request. Never
   when the body of an issue it closes has a
   `<!-- review-reset: closed-pr=<n> -->` mark: that issue was already
   restarted once.
2. `merge`: every remaining must finding is fixed, was declined by quoting a
   line of the issue's `## Out of scope`, or is `outside-diff` or
   `unlikely-case`; and the commits after the latest review only fix findings
   and add no new mechanism.
3. `stop`: none of the above.

`midway`: the first of these, from the top, that holds.

1. `decide`: must findings whose source is one undecided point came up in two
   or more reviews. Fixing the code cannot settle them: the issue has to decide
   the point first.
2. `simplify`: must findings whose source is one mechanism came up in two or
   more reviews.
3. `continue`: neither.

### 4. Report

The first line has exactly this format; write the rest in the user's
language.

```text
review-diagnosis: mode=<midway|limit> pr=<n> issue=<n>[,<n>...]|none reviews=<count>/<max> recommend=<value>
```

Then:

- (a) For each review: the URL of its comment, the number of must findings,
  and for each of them its summary, class (with its source), and whether it was valid.
- (b) Whether the issue decided what it had to, and why the reviews did not
  settle. Name every source that came up in two or more reviews, with those
  reviews.
- (c) The recommendation and the reason. For `decide`, list every undecided
  point that came up in two or more reviews, as the question the issue has to
  answer. For `stop`, name what keeps the pull request from being merged (the
  findings left, and the changes no review has seen). For `limit`, never suggest
  a review beyond the limit.
- (d) Only when recommending `restart`: what to change in the issue.

## `prepare`: rewrite the issue and close the pull request

Run it only when starting over is approved: the user chose it, or the caller
says that a setting of the user approves it. Ask nothing. Work from the
`limit` diagnosis of the pull request (given by the caller or already in this
conversation; without one, make it first).

Do these in this order. When one fails, stop there and end with
`review-reset: failed <reason>`. In particular, never close the pull request
when an issue was not updated. If the pull request is already merged, change
nothing and end with that line.

1. Rewrite every issue the pull request closes with the `refine-issue` skill,
   as `#<issue> --no-interview`. If it closes none, create a new issue with
   the same skill, with the pull request's body as the request and
   `--no-interview`. The rewrite is already approved, so do not ask for
   another approval before publishing. The result must have:
   - for every `issue-gap` point, the decided method and boundary;
   - under `## Out of scope`, what not to widen the change to, one item per
     line;
   - under `## Implementation plan`, the designs of the closed pull request
     not to carry over;
   - as acceptance criteria or tests, the valid must findings: every
     `implementation-mistake`, and the others that still apply under the
     changed approach;
   - under `## Background`, the closed pull request's number and branch name,
     for reference.
2. Append the mark `<!-- review-reset: closed-pr=<pr> -->` as the last line
   of each issue's body (`gh api --method PATCH "repos/{owner}/{repo}/issues/<n>" -F body=@<file> --jq .html_url`),
   and read the body back to confirm that it is there.
3. Comment the reason on the pull request (`gh api --method POST "repos/{owner}/{repo}/issues/<pr>/comments" -F body=@<file> --jq .html_url`),
   then close it without merging
   (`gh api --method PATCH "repos/{owner}/{repo}/pulls/<pr>" -f state=closed --jq .state`). Do not delete its
   branch or its worktree.
4. End with this line, naming every issue:

   ```text
   review-reset: ready issue=<n>[,<n>...] closed-pr=<pr>
   ```

Write the body files under the repository's git-ignored `tmp/` and delete
them afterwards.
