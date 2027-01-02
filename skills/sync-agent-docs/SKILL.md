---
name: sync-agent-docs
description: List which repositories hold outdated copies of the common agent docs (the originals in `agent-docs/` of agent-skills), and update the copies in a repository without losing its own changes. Use only when the user asks for it, e.g. "共通 docs を同期して", "共通 docs のコピーを最新にして", "どのリポジトリの共通 docs が遅れている？".
disable-model-invocation: false
---

# Sync agent docs

The originals of the common agent docs are in `agent-docs/` of agent-skills.
Other repositories hold copies in `.agents/docs/common/`, whose first line
records the commit they were copied from.

## Rules

- Run only when the user asks. Never run it on your own or schedule it.
- Only update the files and report the result. The skill ends there.
- Never edit a copy or its first line by hand; only the script writes them.
- Use `--overwrite` only for a file whose diff the user has seen and chose to
  overwrite, and `--add` only for a file the user wants.
- agent-skills is public, and its own files are the originals: never write the
  name or path of another repository into it.

## Which command

| The user asks | Run |
|---|---|
| Which repositories are outdated | `check` only |
| To update a repository's copies | `sync` on that repository |
| To update several or all outdated repositories | `check`, then `sync` on each one it lists as `behind` or `blocked` |

Both commands fetch agent-skills first and compare with its `origin/main`, so
changes to the originals count only once they are there.

## check

```bash
uv run --no-project ~/.agents/skills/sync-agent-docs/scripts/sync_docs.py check
```

Looks at the repositories directly in `REPOS_DIR` and reads the copies on the
default branch of each one's `origin` (at the local `HEAD` without an
`origin`). It changes no file and no branch. It prints:

| Line | Meaning |
|---|---|
| `latest:` | The commit of the latest originals |
| `scanned:` | How many repositories it looked at, and where |
| `repo: <name>: <state>` | A repository with copies: `up-to-date`, `behind` (`sync` can update it), or `blocked` (`sync` would stop) |
| `  <file>: <state>` | A file of that repository that is not `up-to-date` |
| `error: <name>: <reason>` | A repository that could not be read |

Exit 0: every repository was read, whatever their states. Exit 1: there is an
`error:` line. Report it together with the rest of the list.

## sync

```bash
uv run --no-project ~/.agents/skills/sync-agent-docs/scripts/sync_docs.py sync --repo <path> [--overwrite <file>]... [--add <file>]...
```

Reads and writes the files in the working tree that holds `<path>`. `<file>` is
a name such as `coding.md`. For a repository without any copy, name the files
to start with by `--add`.

| State | Meaning | What `sync` does |
|---|---|---|
| `up-to-date` | Same as the latest original | Nothing |
| `behind` | An older original, unchanged | Updates it: `updated` |
| `source-outdated` | Same as the latest original, but its first line does not say so | Updates the first line: `updated` |
| `modified` | Has changes of its own | Stops; with `--overwrite`: `overwritten` |
| `unknown` | Differs, and the first line leads to no original | Stops; with `--overwrite`: `overwritten` |
| `no-source` | Has no source line | Stops; with `--overwrite`: `overwritten` |
| `not-copied` | An original the repository does not hold | Nothing; with `--add`: `added` |
| `not-in-original` | There is no such original | Nothing |

- **Exit 0:** report what changed. When a file is `not-copied` or
  `not-in-original`, only say so.
- **Exit 3:** nothing was written, not even the other files. Below the states
  it prints a diff for each file that stopped it: for `modified`, from the
  recorded original to the copy (the repository's own changes); for `unknown`
  and `no-source`, from the copy to the latest original (what overwriting would
  change). Show the user the diffs, and ask for each file:
  - **Overwrite it:** run `sync` again with `--overwrite` for the files chosen.
  - **Keep it as it is:** the other files cannot be updated either as long as
    one file stops the command; say so.
  - **Put the change into the original first:** `agent-docs/` in agent-skills
    is changed first, which is a separate task. Run `sync` again once the change
    is on its `origin/main`.
- **Exit 1:** report the `error:` line. Files listed above it as written stay
  updated; once the cause is gone, run the same command again, without `--add`
  for the files already `added`.

## Settings

`config.conf` holds the default; the user's git-ignored `config.local.conf`
beside it overrides it.

| Key | Meaning |
|---|---|
| `REPOS_DIR` | The folder whose direct subfolders `check` looks at. Empty: the folder that holds the main checkout of agent-skills. |
