# Run completion

This is `SKILL.md` step 17. Read it when no start, merge, or waiting Task is
left in the Run. Step numbers, `<...>` placeholders, and bold section names
mean the same as in `SKILL.md`.

## Report

Mark only confirmed merged Issues as complete. Report the
outcome and PR for each Issue.
For each `review-limit:` line with `answer=auto-restart`, say that `AUTO_RESTART`
chose to start over without a question, and how far it got:
- `closed-pr=none`: it failed before the PR was confirmed closed; give the
  reason and the PR's current state.
- `closed-pr=` set, `new-task=none`: the PR was closed, but the new
  implementation did not start; give the reason and the Issues.
- Both set: the closed PR, the Issues, and the new PR with its outcome.

List any open Issues outside the fixed set that you noticed during the
Run as outside this Run's scope, with their numbers and titles.
Collect each Issue handoff's `follow-up candidates:` (as saved in the
Run checkpoint) under **起票候補**, keeping each candidate's lines as
the worker reported them, including its `起票の価値:` line. Do not rate
candidates yourself; the worker that read the code did. Merge
`local test failure:` items with the same test ID into one entry stating
the count and the Issue numbers it came from, with the highest
`起票の価値:` among them. That count is the number of such reports plus
every CI rerun of the same test ID recorded in step 14 (`ci-reruns:`);
a rerun test with no such report gets its own entry, without a
`起票の価値:` line. Also list, without that line, every `outside-diff`
must finding of a PR merged with **Merge as is**, as recorded in the
checkpoint. Mark every `local test failure:` or rerun entry
whose total is two or more with "suggest filing an Issue", and still
list entries with a total of one. Do not create Issues; the user
decides which candidates to file.
Before writing **起票候補**, check every other follow-up candidate (a
review suggestion or a note from implementation; not a
`local test failure:` item) on the final `origin/main`, since a PR
merged later in the Run may have fixed or changed it. This check is an
exception to step 2's "do not investigate code" and covers nothing
else:
- Run `git fetch --prune origin` once, then check only the files,
  identifiers, and wording the candidate names, with
  `git grep <pattern> origin/main -- <path>` or
  `git show origin/main:<path>` narrowed to the lines needed. Use at
  most a few commands per candidate; never read a whole file, run
  tests, or start a worker.
- When a candidate names nothing to check, state that it was not
  checked.
- Only when the check confirmed the candidate no longer applies on the
  final `origin/main`, replace its value line with
  `起票の価値: 不要（<reason>）`, with the checked location (e.g. `<path>:<line>`) in the reason; keep
  `不要` candidates in the list. Otherwise leave the worker's value.
- When candidates would be done by the same work, because a worker said
  so or because different Issues reported them, say they can be filed as
  one Issue, by their numbers in this list (e.g.
  「1 と 5 は 1 件にまとめられます」).
- A `高` value changes nothing about filing: do not file it or ask
  whether to file it.
Alongside them under **起票候補**, list every PR merged with remaining
criteria (**Unmet or unverified acceptance criteria**): the PR, the
original Issue and its state (closed by the merge), the summary, the
reasons for proposing an Issue, and the draft comment URL. Do not ask
whether to file them; file only what the user instructs, when
instructed.
Remove this Run's reservation, if any (**Run completion** in
[Waiting](waiting.md)).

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
