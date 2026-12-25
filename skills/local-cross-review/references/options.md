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
| `CODEX_MODEL`, `CODEX_EFFORT`, `CLAUDE_MODEL`, `CLAUDE_EFFORT`, `COPILOT_MODEL`, `COPILOT_EFFORT` | The model and effort given to that reviewer as `--model` / `--effort`, taken as they are (a copilot `default` leaves the choice to Copilot CLI). `inherit` (the shipped value) passes nothing, so the `run-reviewer` skill's setting applies |

Both files use the same format, with LF or CRLF line endings:

- One `KEY=value` per line. Blank lines and lines whose first non-blank
  character is `#` are skipped.
- Spaces around the key and the value are trimmed. Everything after the first
  `=` is the literal value: no shell evaluation, no quote removal, no inline
  comments.

An unknown key, a duplicate key, an empty value, a line without `=`, or an
unreadable file prints `error: <file>: ...` to stderr and exits 1.

The reviewer, its sandbox, permissions, and timeouts are settings of the
`run-reviewer` skill, not of this one. The model and effort can also be set
here, for each reviewer. Each comes from, in order of precedence:

1. `--model` / `--effort` given to `run_review.sh`.
2. This skill's `<REVIEWER>_MODEL` / `<REVIEWER>_EFFORT` for the reviewer that
   runs (`CODEX_*`, `CLAUDE_*`, `COPILOT_*`), unless it is `inherit`.
3. The `run-reviewer` skill's settings.

## Options of run_review.sh

| Option | Notes |
|--------|-------|
| `--author <claude\|codex\|copilot>` | The agent asking for the review (required) |
| `--reviewer <claude\|codex\|copilot>` | The reviewer |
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
- Git can track the review file: it would not be ignored, its directory is not
  git's own (`.git`), and the directory does not go through a symbolic link.
- Something outside `REVIEW_DIR` changed since the merge base, and since the
  commit of the previous review.
- The review limit is not reached (or `--extra-review` is given at the limit).

## What is reviewed

The first review covers `<merge base>..<HEAD>`. A later one gets the previous
review file with its replies, and covers:

- `<previous reviewed commit>..<HEAD>` when the current merge base is an
  ancestor of the previous reviewed commit;
- the whole branch again, `<merge base>..<HEAD>`, when it is not: the branch
  took in the base after the previous review, by a merge or a rebase onto a
  newer base. Such a review takes longer.

`REVIEW_DIR` is always excluded. The prompt lists the branch's own commits as
background, without merges and without commits that changed only review files;
the diff range alone decides what is reviewed. After a rebase, the previous
reviewed commit is still used while it exists; once git has removed it, the
scripts exit 1.

## Review files

`<REVIEW_DIR>/<branch>/review-<n>.md`, where `<n>` is the highest existing
number plus 1 (a number that the merge base uses stays taken even if the branch
deleted that file). It is chosen before the launch. If the reviewer creates a
file at that path, the script keeps that file, prints the review text to stderr,
and exits 1.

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
the limit, and the numbering continues after them.

The name alone makes a file a review. When the frontmatter of any other
`review-<n>.md` in the directory cannot be read (no `---` lines, or
`reviewed_commit`, `must`, or `optional` is missing, invalid, or repeated), the
scripts name the file and exit 1, even if it is an unrelated file: repair,
rename, or remove it. The same goes for a symbolic link, and for a committed
review file that is missing from the working tree (e.g. in a sparse checkout).

## Exit codes of run_review.sh

| Code | Meaning |
|------|---------|
| 0 | Review saved |
| 1 | Usage/config error, a failed check above, no valid `review-findings:` line at the end of the review, or the review file could not be written, e.g. the reviewer created it (the review text goes to stderr) |
| 75 | The reviewer, other than copilot, stopped on its usage limit |
| 124 / 125 | Codex hard timeout / heartbeat timeout |
| other | Exit status of the reviewer's CLI |

Except for 0, 75, and a run stopped by INT or TERM (130 or 143), the last two
lines on stdout are `review-failure: <kind>` and `review-next: <instruction>`.
The kind depends only on how far the run got, not on the cause:

| `review-failure:` | Exit codes |
|---|---|
| `not-started` | 1 before the reviewer was launched: a usage or config error, or a failed check above. A failed command can also end the run with its own exit code and without an `error:` line |
| `other` | Every failure after the launch: 1 for a review without a valid count line or that could not be saved, 124, 125, and the reviewer's own exit status, even when it is 130 or 143 |

`review_status.sh` exits 0, or 1 on a usage, config, or git error.
