# Implement with `new-session` (step 8)

How step 8 of `SKILL.md` implements the filed issues when `IMPLEMENT_WITH` is
`new-session`.

**`new-session` (default):** start the unattended runner of the
implement-review-merge skill, detached, and do not wait for it. It
implements the issues one at a time in the given order, each in a new
unattended session of the agent running this one (`claude` or `codex`)
that runs the implement-review-merge skill in Standalone mode, on a new
branch `lookback/issue-<number>` from the latest `origin/<default-branch>`,
in its own git worktree (this checkout is not touched). It stops at the
first issue that is not merged and comments the reason on that issue; the
rest stay filed and not started.

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py \
  --agent <claude|codex> --base <default-branch> --branch-prefix lookback --detach \
  --repo <repo> --issues <number> <number> ...
```

It prints `started: <pid>` and `summary: <path>` (the run summary, written
when the run ends) and exits 0; exit 1 means nothing was started (`error:`
on stderr; the issues stay filed). Report the two lines, or the error;
this session's work ends here.
