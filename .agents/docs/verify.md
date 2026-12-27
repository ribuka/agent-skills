# Real-run verification

`.agents/scripts/verify_review.py` runs the working tree's `run-reviewer` and `local-cross-review` with the real Codex and Claude CLIs. The tests use fake CLIs, so they cannot find a mismatch with the real ones or with Windows. Nothing is posted anywhere.

This is a trial; see **End of the trial**.

## When to run

Run it when the pull request changes any of these. Do not run it for changes to documents or tests only.

- `skills/run-reviewer/scripts/`, `skills/run-reviewer/config.conf`
- `skills/local-cross-review/scripts/`, `skills/local-cross-review/config.conf`

Run it before requesting the first cross-review. When one of these files changes after that, run it again on the final code before the merge.

## How to run

```bash
uv run --no-project .agents/scripts/verify_review.py [--reviewer <codex|claude>] [--keep]
```

- Without `--reviewer`, it checks both reviewers. The result in the pull request must cover both.
- `--keep` keeps the working directory after a success too.
- It runs only on Windows, and uses the login and the quota of the installed CLIs.
- Each case stops after 300 seconds, so the whole run takes at most about 10 minutes. Give the shell tool a longer timeout than that, or run it in the background.
- From Codex, run it outside the sandbox, as for pytest (`.agents/docs/pytest.md`).
- After an exit code other than 0, it keeps its directory under `tmp/verify/` and prints the location on stderr as `kept: <path>`. Delete the directory when you have finished the investigation.

## What to do with the result

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | Every case passed | Write the result in the pull request. |
| 1 | The preparation or a case failed | Find the cause, fix it, and run it again. Only when you confirmed that the cause is a problem of the environment unrelated to the change, write the reason in the pull request and call the result `unverified`. |
| 75 | No case failed, but a reviewer reached its usage limit | Write the reason in the pull request and call the result `unverified`. |
| 130 | Stopped by Ctrl+C | Run it again. |

When you cannot run it at all, also write the reason in the pull request and call the result `unverified`. Never hold back a merge only because the result is `unverified`.

## What to write in the pull request

Add a section `## Real-run verification` to the description, with the stdout of the last run and one `Found:` line:

````markdown
## Real-run verification

```
verify-commit: <sha>
case: codex/first-review pass 15s
case: codex/re-review pass 14s
case: claude/first-review pass 11s
case: claude/re-review pass 9s
```

Found: none
````

- Write `Found: none`, or `Found: <the defects found>`.
- List only defects that this verification found while the tests and CI passed.

## Cases

Each reviewer does both cases, in this order, in a throwaway repository with the effort `low` and the default model of `skills/run-reviewer/config.conf`. When the script's cases change, update the script and this table in the same pull request.

| Case | What it does | What it checks | What it does not check |
|---|---|---|---|
| `first-review` | Reviews a `feature` branch whose one commit removes the handling of an empty list from `calc.py` | The real CLI accepts the launch options and returns a review. `run_review.sh` exits 0, prints the three result lines (`1/3`), saves `review-1.md` with the right `reviewer` and `reviewed_commit`, and nothing else in the repository changes | The number, content, and quality of the findings |
| `re-review` | Handles an empty list again, in other words than `main` so that a diff from `main` remains, commits it together with `review-1.md`, and runs the same command | The same conditions for `review-2.md` and `2/3`, with a previous review in the history and in the prompt | Whether the reviewer judged the fix correctly |

Neither case checks an interruption (INT or TERM), the usage limit, or Codex's timeouts with a real CLI (the tests do, with fake CLIs), the Copilot reviewer, a user's `config.local.conf`, or other skills.

## End of the trial

When five merged pull requests have the `## Real-run verification` section, the trial ends. The pull request that added this document does not count, and one pull request counts once however often the script ran.

The agent in charge of the fifth one lists the five `Found:` lines in its final report and asks the user whether to go on. When all are `none`, recommend stopping, i.e. removing the script, this document, and its entry in `AGENTS.md`. Remove nothing until the user has decided.
