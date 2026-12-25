# Unattended runs

Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

To implement several GitHub issues through to merge with nobody watching,
run this skill in Standalone mode once per issue with:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py \
  --agent <claude|codex> --base <default-branch> --branch-prefix <prefix> \
  [--repo <path>] [--detach] --issues <number> <number> ...
```

It implements the issues one at a time in the given order, each in a new
unattended session of `--agent` (`claude -p` or `codex exec`) that runs this
skill in Standalone mode, on a new branch `<prefix>/issue-<number>` from the
latest `origin/<default-branch>`, in its own git worktree (the caller's
checkout is not touched). It stops at the first issue that is not merged
and comments the reason on that issue; the rest stay not started.

- `--detach`: starts itself in the background, prints `started: <pid>` and
  `summary: <path>` (the run summary, written when the run ends), and exits 0.
- Without `--detach`: prints one line per issue,
  `#<number>: <merged|stopped|timeout|failed|not-started> <detail>`, then
  `summary: <path>`. Exit 0 when every issue is merged, 2 when some issue is
  not.
- Exit 1 in both: nothing was started (e.g. invalid settings, a missing
  `git`, `gh`, or agent executable, not a git repository), with `error:` on
  stderr.

`UNATTENDED_TIMEOUT_SECONDS`, `UNATTENDED_CLAUDE_PERMISSION_MODE`, and
`UNATTENDED_CODEX_SANDBOX` (see **Settings**) set each session's time limit,
`claude -p` permission mode, and `codex exec` sandbox.
