# block-fork-pr-checkout

A PreToolUse hook that stops an agent from bringing a stranger's pull request to
this PC, where running its tests would run the stranger's code. See the module
docstring of `block_fork_pr_checkout.py` for the purpose and its limits.

## Behavior

A pull request is allowed when its branch is in a repository owned by an
`ALLOW_OWNER` in the settings, whoever opened it and whether or not it is a fork.

| Command | Result |
| --- | --- |
| `gh pr checkout <pull request>` (also `gh pr co`, `gh co`) | asks GitHub for the owner; allow or deny |
| `git fetch` / `git pull` of `pull/<number>/head` or `pull/<number>/merge` | asks GitHub for the owner; allow or deny |
| `gh pr checkout` without a pull request | deny |
| Any of the above in the arguments of `xargs` | deny |
| `git fetch` / `git pull` of `refs/pull/*`, `refs/*`, or `pull/$PR/head` | deny |
| `git config` or `git -c` that sets `refs/pull/` | deny |
| One of the above, but the owner cannot be confirmed (GitHub, `gh`, remote, working directory, or settings; or the same command changes an environment variable, a remote, or a setting that decides them) | deny |
| Anything else | allow, no output, no query |

- One query takes about 0.6 seconds. All queries of one call stop after 20
  seconds and the command is denied, so register the hook with a longer timeout:
  an agent may let a command run when its hook timed out.
- To check out a denied pull request after reading it, use your own terminal,
  where the hook does not run.

## Settings

`config.conf` (tracked) holds the defaults. To change them for yourself, create
the git-ignored `config.local.conf` beside it; its `ALLOW_OWNER` lines replace
those of `config.conf`.

## Install

Create one junction per agent once (from this repository's root, in PowerShell).
The shared parser in `hooks/_shared/` needs no junction.

```powershell
New-Item -ItemType Junction -Path "$HOME\.claude\hooks\block-fork-pr-checkout" -Target "$PWD\hooks\block-fork-pr-checkout"
New-Item -ItemType Junction -Path "$HOME\.codex\hooks\block-fork-pr-checkout" -Target "$PWD\hooks\block-fork-pr-checkout"
```

### Claude Code

Add to `~/.claude/settings.json` `hooks.PreToolUse`, using the installed path:

```json
{
  "matcher": "Bash",
  "hooks": [
    {
      "type": "command",
      "command": "uv run --isolated --no-project --no-config --quiet --python \">=3.10\" C:/Users/<user>/.claude/hooks/block-fork-pr-checkout/block_fork_pr_checkout.py || exit 1",
      "timeout": 30
    }
  ]
}
```

### Codex

Add to `~/.codex/hooks.json` `hooks.PreToolUse`, using the Codex installed path:

```json
{
  "matcher": "^Bash$",
  "hooks": [
    {
      "type": "command",
      "command": "uv run --isolated --no-project --no-config --quiet --python \">=3.10\" C:/Users/<user>/.codex/hooks/block-fork-pr-checkout/block_fork_pr_checkout.py || exit 1",
      "timeout": 30
    }
  ]
}
```

Then trust the hook in the Codex CLI with `/hooks`, and check there that its
`Trust` is `Trusted`. Until then Codex skips the hook, and tool calls go
through without its check.

Trust covers the registration, not the script (as of codex-cli 0.180.0):

- After changing the registration (e.g. `matcher`, `command`, or `timeout`),
  trust the hook again. Changes to the script or `config.conf` take effect
  without it.
- Trust is recorded by position in `hooks.json`, so add new entries at the end
  of `PreToolUse`. After inserting, removing, or reordering entries, trust
  again every hook whose position changed.

## Test

```bash
uv run --no-project --with pytest -m pytest hooks/block-fork-pr-checkout/tests --tb=short -q
```
