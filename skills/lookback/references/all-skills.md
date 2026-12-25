# Reviewing every skill (`--all`)

Subagents (readers) read the sessions, find the problems, and score them;
you (the parent) assign the work, merge what several readers saw, and file.
The rules of `SKILL.md` apply to both.

## 1. Find the skills and their sessions (replaces step 1)

```bash
uv run --no-project ~/.agents/skills/lookback/scripts/sessions.py \
  find --all --limit <MAX_SESSIONS> [--since <ref|date>]
```

It prints `repo:`, `skills:`, `unreadable:` (log files that could not be read;
report them as unchecked when not 0), and for each skill a `skill:` line
followed by its `session:` lines, or a `skill_error:` line; details in
[sessions.md](sessions.md). Exit 1: report the `error:` line and stop. Go on
with the other skills after a `skill_error:` and report it.

Then load the past issues once, as step 2 says.

## 2. Assign the readers (replaces steps 3 and 4)

- Leave out the session that is running this review.
- Start one reader per skill that has sessions. Split a skill with more than
  10 listed sessions into groups of 10, newest first, and start one reader
  per group.
- A reader is a new subagent that does not inherit this conversation. Never
  use a kind that does (e.g. Claude Code's `fork`): it costs the whole
  conversation again and starts from your opinion.
- Run at most `MAX_PARALLEL_READERS` readers at the same time; when one ends,
  start the next.
- When a reader fails, or its reply lacks the results below, run the same
  assignment again once. If it fails again, report its sessions as
  `unchecked`.
- Without subagents, do the readers' work yourself, one assignment at a time
  in the same order.

Give each reader only this:

- its `skill:` line and `session:` lines, unchanged, and what the columns are;
- the names of all skills under review;
- the installed paths of this skill's `SKILL.md` (its Rules apply) and
  `references/analysis.md`;
- the work and the reply format below, and that it only reads: it edits no
  file and files, comments on, or posts nothing.

### The reader's work

1. Read the skill's current `SKILL.md`, references, and scripts in
   `<skill_dir>`.
2. Read each session's digest from its first invocation on:

   ```bash
   uv run --no-project ~/.agents/skills/lookback/scripts/sessions.py \
     digest <file> --from <first invocation>
   ```

   When the output says it was truncated, rerun with a later `--from` until
   the end. Follow up in the raw session file, or in the pull requests and
   issues it names, only where the digest does not settle a finding.
3. Judge the runs with `analysis.md`: find, classify, and merge the problems,
   drop the ones the current files already address, and score the `skill`
   findings.

### The reader's reply

No digest text; only:

- per session: its outcome (done, partly done, failed, unclear) and a short
  note;
- per finding: the skill whose files need the fix, `kind`, class, what
  happened, the evidence (agent, date, file, the step or tool call, a quote of
  a few lines at most), the skill's file and line that allows it, and the
  proposed change. For a `skill` finding, also each axis's score with its
  reason. Include findings below the filing bar: merged with another reader's,
  they may reach it.

## 3. Merge and rank (before step 5)

- A finding belongs to the one skill whose files need the fix, and its
  fingerprint names that skill. When several skills must change, use the one
  that changes most and name the other skills' files in the proposed change.
- A bug in a called skill is a `skill` finding of that skill when it is under
  review, not `environment`.
- Merge and score again only these; keep the readers' scores for the rest:
  - findings of a skill split among several readers: the same problem is one
    finding;
  - findings whose fix belongs to a skill the reader was not assigned: check
    that the skill's current files do not address them already, then merge
    them with that skill's findings of the same problem.
- For a merged finding, count each session once for recurrence. A single
  `rule-break` that readers classed as `agent` becomes a `skill` finding when
  the merge shows it in two or more sessions.
- Rank the `skill` findings of all skills together by score.

## 4. Deduplicate, file, and report (steps 5-7)

- `MAX_ISSUES_PER_RUN` is the limit for all skills together.
- Before filing a finding (or listing it as fileable with `--dry-run`), open
  the cited session and the cited lines of the skill yourself. When they do
  not show what the reader says, do not file it; report it as not confirmed
  and take the next finding.
- Report as [report.md](report.md) says, with its additions for `--all`.
