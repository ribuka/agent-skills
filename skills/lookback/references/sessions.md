# sessions.py

`uv run --no-project ~/.agents/skills/lookback/scripts/sessions.py <command> ...`

## find

```text
find (<skill> | --all) [--since <ref|date>] [--agent claude|codex|all] [--limit N]
```

Output for `<skill>`, one `key: value` line each, then up to `N` sessions, newest first:

```text
skill_dir: <real path of the installed skill>
repo: <git top level of the skill's checkout, or empty>
since: <ISO 8601 UTC>
basis: <why the window starts there>
sessions: <found> (<listed>)
unreadable: <log files that could not be read>
session: <agent>\t<file>\t<first invocation>\t<invocations>\t<cwd>
```

Output for `--all`, tab-separated where `\t` stands:

```text
repo: <git top level of the skills' checkout>
skills: <number of skills>
unreadable: <log files that could not be read>
skill: <name>\t<skill_dir>\t<since>\t<basis>\t<found>\t<listed>
session: <name>\t<agent>\t<file>\t<first invocation>\t<invocations>\t<cwd>
skill_error: <name>\t<why its window cannot be fixed>
```

- The skills are those installed under `~/.agents/skills` or
  `~/.claude/skills` (the first wins for the same name) whose checkout shares
  its git common directory with the current directory, so any worktree of the
  repository gives the same skills. `lookback` itself is one of them.
- Skills are in name order, also those without a session. Each has its own
  window, and up to `N` sessions, newest first, follow its line. A session
  that used several skills appears under each of them.
- A skill whose window cannot be fixed gets a `skill_error:` line; the others
  go on.

### The window

The window starts when the skill took its current form, so runs of an
older version do not mix in:

| `basis:` | Start |
|----------|-------|
| `commit <sha> <subject>` | Commit time of the newest first-parent commit at `HEAD` of the skill's checkout that changed the skill directory, `tests/` excluded. The installed skill is that checkout, so this is when the running version appeared. |
| `uncommitted <path>` | The checkout has an uncommitted change in the skill directory newer than that commit. An edited file dates itself; a new, renamed, or deleted file is dated by its directory (for a deleted directory, the nearest existing parent), which is never earlier than the change. |
| `mtime <path>` | The skill is not in a git checkout; the start is the newest modification time of its files, `tests/` excluded. |
| `--since <value>` | Given explicitly: an ISO 8601 date or time, or one commit (its commit time), not a range. With `--all`, a commit is resolved once, in the current directory's checkout, and the time applies to every skill. |

Every commit resets the window, a typo fix included. When that leaves too
few sessions, rerun with `--since` set to the commit that last changed the
behavior.

### Sessions

| Agent | Files | An invocation is |
|-------|-------|------------------|
| `claude` | `~/.claude/projects/*/*.jsonl` | a `Skill` tool call with that skill, or a `/<skill>` command |
| `codex` | `~/.codex/sessions/**/rollout-*.jsonl` and `rollout-*.jsonl.zst` (compressed by Codex) | an injected `<skill>` block (`$<skill>`), or a tool call that reads `skills/<skill>/SKILL.md` |

Only invocations at or after `since` count. Invocations after the
session's first lookback invocation are ignored: from there on the session
reviews skills rather than uses them. Subagent transcripts are not
searched. Each log file is scanned once per run, in up to four processes.

When a folder has both `<name>.jsonl` and `<name>.jsonl.zst`, only the
`.jsonl` is read, and the session counts once. `<file>` is the path as found,
so it can end in `.jsonl.zst`.

`unreadable:` counts the files that had to be read but could not be opened or
decompressed, of both agents. They do not stop `find`; whether they used the
skill is unknown.

## digest

```text
digest <file> [--from <ISO 8601>] [--max-chars N]
```

`<file>` is a `.jsonl` or a `.jsonl.zst` file; both give the same output.
Prints one line per event, `[<time>] <KIND>: <text>`, shortened:
`USER`, `ASSISTANT`, `TOOL <name>` (input), and `TOOL ERROR` (Claude Code:
results flagged as errors; Codex: outputs with a non-zero exit code).
Injected context (system reminders, skill bodies, AGENTS.md) is left out.
Output stops at `N` characters (default 60000) with a line saying so; rerun
with a later `--from` to read on.

## Errors

Exit 1 with `error: ...` on stderr: the skill is not installed under
`~/.agents/skills` or `~/.claude/skills`, no commit touches the skill
directory (with `--all`, a `skill_error:` line instead), `--since` is neither
a date nor a commit, both or neither of `<skill>` and `--all` are given,
`--all` runs outside a git checkout or finds no skill of the repository, or
the session file does not exist or cannot be read or decompressed
(`error: cannot read <file>: <reason>`).
