# local-cross-review options

## Settings

Each value comes from, in order of precedence:

1. `config.local.conf` in the skill directory: the user's personal settings,
   ignored by git and optional. Set only the keys to change.
2. `config.conf` in the skill directory: the shared defaults, the only place
   defaults are defined. A missing key stops the script.

| Key | Meaning |
|-----|---------|
| `REVIEW_LANGUAGE` | Language of the review, as an English name (`Japanese`, `English`, ...) |
| `MAX_REVIEWS` | Maximum reviews per cycle of a branch, all reviewers combined. A decimal integer from 1 to 2147483647 without leading zeros |
| `REVIEW_DIR` | Directory of the review files, relative to the repository root. No empty, `.` or `..` parts, backslashes, colons, quotes, or glob characters |
| `BASE_BRANCH` | The local branch to merge into when `--base` is omitted |

Both files use the same format, with LF or CRLF line endings:

- One `KEY=value` per line. Blank lines and lines whose first non-blank
  character is `#` are skipped.
- Spaces around the key and the value are trimmed. Everything after the first
  `=` is the literal value: no shell evaluation, no quote removal, no inline
  comments.

An unknown key, a duplicate key, an empty value, a line without `=`, or an
unreadable file prints `error: <file>: ...` to stderr and exits 1.

The reviewer, its model, effort, sandbox, permissions, and timeouts are
settings of the `run-reviewer` skill, not of this one.

## Options of run_review.sh

| Option | Notes |
|--------|-------|
| `--author <claude\|codex>` | The agent asking for the review (required) |
| `--reviewer <claude\|codex>` | The reviewer |
| `--model <model>`, `--effort <effort>` | The reviewer's model and reasoning effort |
| `--base <branch>` | Local branch to merge into |
| `--issue <file>` | Put this file in the prompt as the specification. Relative to the current directory; repeatable |
| `--extra-review` | Run one review beyond `MAX_REVIEWS`, only after the user approved it; each further one needs a new approval. Rejected while the branch has fewer reviews |
| others | Passed to the `run-reviewer` skill as they are; its options reference lists them. Not available here: `--check`, `--prompt-file`, `--output-file`, `--log-file` |

A codex reviewer gets `--network-access false` unless that option is given:
nothing is posted.

## Checks before the launch

Each failure prints `error:` and exits 1 without launching the reviewer:

- The `run-reviewer` skill (both its scripts) is installed and accepts the
  launch options.
- A branch is checked out, it is not the base branch, and the base is a local
  branch with common history. Nothing is fetched.
- The working tree has no uncommitted changes, untracked files included.
- The review file would not be ignored by git.
- Something outside `REVIEW_DIR` changed since the merge base, and since the
  commit of the previous review.
- The review limit is not reached (or `--extra-review` is given at the limit).

## What is reviewed

The first review covers `<merge base>..<HEAD>`; a later one covers
`<previous reviewed commit>..<HEAD>` and gets the previous review file with
its replies. `REVIEW_DIR` is always excluded. When the base branch was merged
in between two reviews, the prompt rules out changes that belong to none of
the branch's own commits, and shows what each merge changed beyond the
automatic merge result (this needs Git 2.35 or later). Git cannot compute that
for a merge of more than two parents, so the reviewer is told to find it. The
commits listed in the prompt leave out those (merges included) that brought in
nothing but review files. After a rebase, the previous reviewed commit is still
used while it exists; once git has removed it, the scripts exit 1.

## Review files

`<REVIEW_DIR>/<branch>/review-<n>.md`, where `<n>` is the highest existing
number plus 1. An existing file is never overwritten.

```markdown
---
reviewer: codex
model: <model>
effort: <effort>
base: main
reviewed_commit: <40-character SHA>
must: 1
optional: 2
---

# Review 1: <branch>

<review text, ending with "review-findings: must=1 optional=2">

## Replies
```

The scripts read only the frontmatter. Files that the merge base already has
belong to an earlier use of the same branch name: they are not counted toward
the limit, and the numbering continues after them. A file without at
least three of these fields before its text is not a review and is not counted
either; a review with a damaged frontmatter stops the scripts with exit 1.

## Exit codes of run_review.sh

| Code | Meaning |
|------|---------|
| 0 | Review saved |
| 1 | Usage/config error, a failed check above, no valid `review-findings:` line at the end of the review, or the reviewer left files so that the next review file is ignored by git (the review text goes to stderr) |
| 75 | The reviewer stopped on its usage limit |
| 124 / 125 | Codex hard timeout / heartbeat timeout |
| other | Exit status of the reviewer's CLI |

`review_status.sh` exits 0, or 1 on a usage, config, or git error.
