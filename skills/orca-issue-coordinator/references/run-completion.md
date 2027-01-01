# Run completion

This is `SKILL.md` step 17. Read it when no start, merge, or waiting Task is
left in the Run. Step numbers, `<...>` placeholders, and bold section names
mean the same as in `SKILL.md`.

## Report

Mark only confirmed merged Issues as complete. Report the
outcome and PR for each Issue.
For an Issue with `answer=auto-restart` in its PR's `review-limit:` line, also
say that starting over was chosen without a question, and name the closed PR
(`closed-pr=`, unless `none`). Unless its new PR was merged, state where the
work stopped, whatever the stage, and why.
List any open Issues outside the fixed set that you noticed during the
Run as outside this Run's scope, with their numbers and titles.
Then write **起票候補** as **Follow-up candidates** below says.
Remove this Run's reservation, if any (**Run completion** in
[Waiting](waiting.md)).

## Follow-up candidates

Write everything below under **起票候補** as one table, in the format that
**Follow-up candidates** in the `implement-review-merge` skill defines, one row
per candidate, numbered anew. With no candidates, write `**起票候補**: なし`.

```text
| # | 候補 | 価値 | 理由 | main での確認 | 出どころ |
|---|---|---|---|---|---|
```

| Candidate | 価値 |
|---|---|
| Each row of `follow-up candidates:` in an Issue's handoffs (as saved in the Run checkpoint) | The worker's |
| Each row of `follow-up candidates:` in a review diagnosis (as saved in the Run checkpoint) | The diagnosis worker's |
| A problem outside the PR's scope that a handoff or a diagnosis describes only in free text | Yours |
| Each `outside-diff` must finding in a review diagnosis that its `follow-up candidates:` lacks (read the saved diagnosis file) | Yours; `不要` when the diagnosis judged the finding wrong |
| A test rerun in CI (`ci-reruns:`, step 14) that no worker reported | Yours |
| A PR merged with remaining criteria (**Unmet or unverified acceptance criteria**) | The one in its draft comment |
| A problem you noticed yourself during the Run | Yours |

- **Not candidates:** what a handoff reports in a field of its own
  (`declined must findings:`, `unmet/unverified acceptance criteria:`,
  `restated acceptance criteria:`, unresolved must findings, blockers) is not
  free text and gets no row. Remaining criteria get a row only for a PR merged
  with a draft comment.
- **Every row has a value and no empty cell.** Write `\|` for a `|` inside a
  cell. `高`, `中`, and `低` weigh the
  impact on users, the effort, and any urgency. Keep a value that a row already
  has: the worker that read the code chose it. Only merging rows and the check
  below change it.
- **Yours:** rate a candidate that arrived without a value from what was
  reported and the check below, and start its 理由 with `Coordinator の評価: `.
  Do not investigate further or ask a worker for it. Fill any other missing
  cell from the report too; `main での確認` is then `未確認`, unless the check
  below confirmed the candidate.
- **Same problem:** merge rows that describe the same problem, including test
  failures with the same test ID, into one row with the highest value and every
  source.
- **Test failures:** add the count to 候補: the number of
  `local test failure:` rows for that test ID plus its CI reruns in
  `ci-reruns:`. With two or more, also write `起票を推奨` there; still list a
  count of one. 出どころ names the Issues it came from.
- **Remaining criteria:** 候補 is the summary of the draft comment, 理由 its
  value's reason and the reasons for proposing an Issue, `main での確認` is
  `未確認`, and 出どころ names the PR, the original Issue and its state (closed
  by the merge), and the draft comment URL.
- Say below the table which rows can be filed as one Issue, because a worker
  said so or because they would be done by the same work, by their numbers in
  this table (e.g. 「1 と 5 は 1 件にまとめられます」).
- Do not create Issues or ask whether to file them, whatever the value; file
  only what the user instructs, when instructed.

Before writing the table, check every candidate except test failures and
remaining criteria on the final `origin/main`, since a PR merged later in the
Run may have fixed or changed it. This check is an exception to step 2's "do
not investigate code" and covers nothing else:

- Run `git fetch --prune origin` once, then check only the files,
  identifiers, and wording the candidate names, with
  `git grep <pattern> origin/main -- <path>` or
  `git show origin/main:<path>` narrowed to the lines needed. Use at
  most a few commands per candidate; never read a whole file, run
  tests, or start a worker.
- Write the result in `main での確認`:
  - It still applies: `コードで確認`. Keep a worker's `実行して確認` when the
    code it names did not change since.
  - It no longer applies: `コードで確認` too. Change 価値 to `不要`, with the
    checked location (e.g. `<path>:<line>`) in 理由, and keep the row.
  - The check could not settle it, or the candidate names nothing to check:
    `未確認`.
- For a test failure, keep the worker's `main での確認`; a test that was only
  rerun in CI gets `未確認`.

## End the Run

Then end the Run. ORCA has no command that closes a Run; the Run ends
when no worker terminal still owes a decision. Run `list_workers.py`
(step 10) for the whole Run and reconcile every row: no worker may be
`active`; follow every non-empty `next`; release a `reclaimable` worker
nobody will use; report `release_pending` / `release_unknown` and
unresolved `stop_unknown` results as unresolved blockers, not as done,
except a row with `unfoundTerminal: true`: handle it as **At Run completion**
in [Unfound terminal](unfound-terminal.md) says.
A worker the user kept open or took over stays open: name it in the
report as intentionally retained. Do not report the Run complete while
a release or an unknown state other than an unfound-terminal release
remains.
If the checkpoint's `question-chats:` is not `none`, say in one line that
those chats' tabs can be closed (**Asking the user**).

## Delete the Run's files

Finally delete this Run's files with these commands only, from the
Coordinator's working repository:
- Temporary directory:
  `uv run --no-project <skill-dir>/scripts/cleanup_run.py --run-id <run-id>`.
  It deletes only `tmp/<run-id>/` under the git top level of the current
  directory and prints one JSON line `{"status": ..., "path": ...}`.
  Exit `0`: removed or already absent; `1`: deletion failed, `path`
  remains; `2`: refused (invalid Run ID, or the path resolves outside
  `tmp/<run-id>/`), nothing deleted.
- Quota checkpoint (see **Quota control**):
  `uv run --no-project ~/.agents/skills/quota-guard/scripts/quota_guard.py clear-checkpoint --provider <agent> --operation <run-id>`.
  Exit `0`: deleted or already absent; `1`: deletion failed, `path`
  remains; `2`: invalid Run ID, nothing deleted.
- If either command exits non-zero or is rejected (e.g. by an approval
  policy), do not retry with another command (`rm -rf`, `Remove-Item`,
  ...); report the remaining paths to the user.

Read the checkpoint's `skill-checkout-frozen:` value before running
`cleanup_run.py`. As the Run's very last command (so the two commands
above still run the pinned skill version), from the Coordinator's
working repository, run
`uv run --no-project <skill-dir>/scripts/local_main.py finish --frozen <sha|no>`
with that value. It restores a pinned skill checkout to its branch and
fast-forwards the working repository's local default branch to
`origin`. Report its `local-main:` result (`updated`, `up-to-date`, or
`skipped (<reason>)`, stating the reason). If it exits non-zero, do not
fix it with other commands; report the `error:` line and the same
`finish` command to the user.
