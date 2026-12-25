# Implement with `new-session` (step 9)

How step 9 of `SKILL.md` implements the filed issues when `IMPLEMENT_WITH` is
`new-session`.

**`new-session` (default):** start the unattended runner of the
implement-review-merge skill, detached, and do not wait for it:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py \
  --agent <claude|codex> --base <default-branch> --branch-prefix ci-trimmer --detach \
  --issues <number> <number> ...
```

`--agent` is the agent running this session. It prints `started: <pid>` and
`summary: <path>`; report the two lines and end. Exit 1 means nothing was
started: report its `error:` line; the issues stay filed.
