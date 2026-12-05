# Candidate request and record

Each filed candidate produces two texts and a marker: the **request**
handed to the refine-issue skill, which turns it into the issue body; the
**fingerprint marker** appended to the body of every issue created from it;
and the **record** comment posted on each of those issues. Keep the
headings in English; write the text in the language of the repository's
recent issues.

## Request

Free text for refine-issue's Create mode. State the problem, the evidence,
and the proposed change; leave the specification, acceptance criteria, and
title to refine-issue.

```markdown
CI time candidate found by measuring <workflow file> at <default branch commit SHA>.

## Problem

Which job decides the whole CI time, how long it takes, and why (the signal
from step 4).

## Before

The `ci_durations.py` lines this change is judged by, unchanged:
`window:`, `wall:`, `critical:`, the critical job's `job:` and `step:`
lines, `shards:` and `trend:` when relevant.

## Evidence

- CI log excerpts, `--pytest-summary` lines, `pytest_durations.py` lines
  (local numbers as shares only).

## Proposed change

The remedy in a few sentences, and the expected saving of the whole CI
time in seconds with how it was estimated (the new critical job).

## Measurement

Measure the acceptance criteria on CI, not locally: run
`ci_durations.py` (or compare the same CI jobs) before and after the change
and leave the result as a comment on the pull request.

## Not doing

Alternatives considered and why not.
```

## Fingerprint marker

One line appended to the end of the issue body, after refine-issue created
the issue:

```markdown
<!-- ci-trimmer fingerprint: <kind>:<workflow-file>:<job-group>:<topic> -->
```

## Record

Posted with `gh issue comment <number> --body-file <file>` on each issue
created from the candidate.

```markdown
## CI Trimmer record

- Fingerprint: `<kind>:<workflow-file>:<job-group>:<topic>`
- Measured: <workflow file> at <default branch commit SHA>, window `<window: line>`
- Saving: <seconds> s of <wall median> s (<percent>%); billed minutes <change>
- Benefit: <1-3> - <reason>
- Cost: <1-3> - <reason>
- Risk: <1-3> - <reason>
- Score: <benefit * 2 - cost - risk>
```

## Fingerprint

- `kind` is one of `parallelize`, `split-job`, `shard`, `rebalance`, `move-step`,
  `test-cost`, `cache`, `measure` (see [remedies.md](remedies.md)).
- `workflow-file` is the file name (e.g. `ci.yml`); `job-group` is the job
  name, or the shard group without ` (<i>/<n>)`; `topic` is a short
  kebab-case topic.
- The fingerprint is a first-pass match only; deduplication also compares
  by intent.
