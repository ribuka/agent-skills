---
name: review-reset
description: Diagnose why the cross-reviews of a GitHub pull request do not settle, recommend how to go on, and, after the user chose to start over, rewrite the issue and close the pull request so that it can be implemented again. Use when a pull request still has must findings after several cross-reviews or reached its review limit, or when asked e.g. "review-reset", "レビューが収まらない原因を診断して", "この PR を閉じて Issue からやり直して".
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
| `prepare <pr>` | Only after the user chose to start over | The issue and the pull request |

Implementing the issue again is not part of this skill: the caller does it
for the issues that `prepare` reports as `ready`.

## Diagnosis: `midway` and `limit`

Read only: do not change, comment on, or label the issue or the pull request,
and do not change or commit code. A closed or merged pull request can be
diagnosed too.

### 1. Read

- The pull request:
  `gh pr view <pr> --json title,body,state,baseRefOid,headRefOid,closingIssuesReferences`.
- The body of every issue it closes (`closingIssuesReferences`):
  `gh issue view <n> --json title,body`. Without one, the issue is `none`, and
  the pull request's body stands in for the issue below.
- The review count and limit:
  `bash ~/.agents/skills/pr-cross-review/scripts/review_status.sh <pr>`
  (`review-count: <count>/<max>`).
- Every cross-review and the replies to them, oldest first:
  `gh api --paginate "repos/{owner}/{repo}/issues/<pr>/comments"`. A
  cross-review is a comment whose footer has
  `Posted via pr-cross-review skill`.
- The parts of the diff that the findings are about:
  `git fetch origin pull/<pr>/head`, then
  `git diff $(git merge-base <baseRefOid> <headRefOid>)..<headRefOid> -- <path>`.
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

- The **source** of a finding is the mechanism for `added-mechanism` and the
  undecided point for `issue-gap`. The other classes have no source. Findings
  about different symptoms of one mechanism or one undecided point share one
  source.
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
3. `extra-review`: every must finding is fixed or was declined that way, but
   the commits after the latest review add a new mechanism.
4. `stop`: none of the above.

`midway`:

- `simplify`: must findings from one source came up in two or more reviews.
- `continue`: otherwise.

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
- (c) The recommendation and the reason.
- (d) Only when recommending `restart`: what to change in the issue.

## `prepare`: rewrite the issue and close the pull request

Run it only after the user chose to start over. Ask nothing. Work from the
`limit` diagnosis of the pull request (given by the caller or already in this
conversation; without one, make it first).

Do these in this order. When one fails, stop there and end with
`review-reset: failed <reason>`. In particular, never close the pull request
when an issue was not updated. If the pull request is already merged, change
nothing and end with that line.

1. Rewrite every issue the pull request closes with the `refine-issue` skill,
   as `#<issue> --no-interview`. If it closes none, create a new issue with
   the same skill, with the pull request's body as the request and
   `--no-interview`. The user already approved the rewrite, so do not ask for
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
   of each issue's body (`gh issue edit <n> --body-file <file>`), and read the
   body back to confirm that it is there.
3. Comment the reason on the pull request (`gh pr comment <pr> --body-file <file>`),
   then close it without merging (`gh pr close <pr>`). Do not delete its
   branch or its worktree.
4. End with this line, naming every issue:

   ```text
   review-reset: ready issue=<n>[,<n>...] closed-pr=<pr>
   ```

Write the body files under the repository's git-ignored `tmp/` and delete
them afterwards.
