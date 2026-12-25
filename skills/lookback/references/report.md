# Report

The report that ends every run (step 7). Write it in Markdown, in the
language you answer the user in, with the sections below in this order.

- Put every list of items in a table, one row per item, keeping each cell
  to one line.
- A section with nothing to report keeps its heading and says "None".
- Open with one or two sentences: which skill, how many sessions were read,
  how many findings were found and filed, and anything the reader must
  know first (e.g. `--dry-run`, too few sessions).

## Scope

| Item | Value |
|------|-------|
| Skill | `<skill>` at `<skill_dir>` |
| Window | since `<since>` (`<basis>`) |
| Sessions | read / found, per agent; when `unreadable:` is not 0, also "<count> log files unchecked (unreadable)" |
| Past issues | issues with `ISSUE_LABEL`: open / closed |
| Mode | filing, `--dry-run`, or not filed (why) |

With `--all`, replace the Skill, Window, and Sessions rows with this table,
one row per skill, also for a skill with no session or with a `skill_error:`
(write its message in Window):

| Skill | Window | Read / found |
|-------|--------|--------------|
| `<skill>` | since `<since>` (`<basis>`) | <read> / <found> |

When `unreadable:` is not 0, add one sentence below this table: that many log
files are unchecked because they could not be read.

Also with `--all`, add a Skill column after the first column of every table
below. In Sessions, write one row per skill and session.

## Filed issues

| # | Issue | Title | Score | I / R / C |
|---|-------|-------|-------|-----------|
| 1 | <URL> | <title> | <score> | <impact> / <recurrence> / <cost> |

## Unfiled findings

Every `skill` finding not filed, highest score first:

| # | Title | Kind | Score | I / R / C | Why not filed |
|---|-------|------|-------|-----------|---------------|

Why not filed is one of: beyond `MAX_ISSUES_PER_RUN`, below the filing
bar, rejected at confirmation, waiting for open pull request #<number>,
refine-issue did not file it, evidence not confirmed, `--dry-run`, no GitHub remote, or the current
directory is not the skill's repository.

Then one subsection per finding: the problem, the evidence (session and
step), and the proposed change.

## Agent and environment findings

Problems whose fix does not belong in the skill:

| Finding | Class | Session | Note |
|---------|-------|---------|------|

## Skipped as duplicates

| Finding | Fingerprint | Matching issue | Match |
|---------|-------------|----------------|-------|

## Sessions

| Agent | Date | Invocations | Outcome | Notes |
|-------|------|-------------|---------|-------|

Outcome is one of: done, partly done, failed, unclear, unchecked (its reader
failed twice; `--all` only). List sessions found
but not read (beyond `MAX_SESSIONS`) as one row.
