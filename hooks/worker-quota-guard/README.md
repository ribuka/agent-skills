# worker-quota-guard

A PreToolUse hook that makes an Orca worker stop itself when the shared
5-hour quota reaches quota-guard's pause threshold. See the module docstring
of `worker_quota_guard.py` for the full decision order.

## Behavior

| Situation | Result |
| --- | --- |
| Not in Orca (`ORCA_TERMINAL_HANDLE` unset) | allow, no output |
| `quota_guard.py check` is READY or UNKNOWN | allow, no output |
| PAUSED_QUOTA, shell command allowed by the settings | allow, no output |
| PAUSED_QUOTA, terminal is not an open Orca worker Dispatch (Coordinator, Standalone) | allow, no output |
| PAUSED_QUOTA, open Orca worker Dispatch, anything else | deny with a reason |
| `config.conf` missing or invalid, or `config.local.conf` invalid | allow, warning on stderr |

- The threshold comes from quota-guard (`check` runs without `--threshold`);
  the allowed commands come from the settings. The script holds neither.
- UNKNOWN is allowed because quota telemetry is often stale right after a wait.
- The Coordinator and Standalone sessions are never blocked: the Coordinator
  still needs every tool to save its checkpoint and schedule the resume, and
  it gates its own work with `quota_guard.py check`. Only the Coordinator
  schedules wake-ups; the hook schedules nothing.
- The hook is stateless: Codex may run it twice for one tool call.
- One `check` takes about 0.2 seconds, plus about 0.5 seconds when it reads
  the account-wide usage from `orca account list` (at most once per 30
  seconds). That usage includes every worker's, so PAUSED_QUOTA reaches the
  workers without the Coordinator's own statusLine. The worker list is queried
  only when PAUSED_QUOTA.

## Settings

`config.conf` (tracked) holds every default. To change a setting for yourself,
create the git-ignored `config.local.conf` beside it with only the keys to
change; a key it sets replaces every line of that key in `config.conf` (so a
local `ALLOW_COMMAND` list replaces the shared list). Both files use the same
`KEY=VALUE` format; an unknown key, a repeated `QUOTA_GUARD`, or an empty value
is an error naming the file and line.

## Install

Create one junction per agent once (from this repository's root, in PowerShell):

```powershell
New-Item -ItemType Junction -Path "$HOME\.claude\hooks\worker-quota-guard" -Target "$PWD\hooks\worker-quota-guard"
New-Item -ItemType Directory -Force -Path "$HOME\.codex\hooks"
New-Item -ItemType Junction -Path "$HOME\.codex\hooks\worker-quota-guard" -Target "$PWD\hooks\worker-quota-guard"
```

### Claude Code

Add to `~/.claude/settings.json` `hooks.PreToolUse`, using the installed path:

```json
{
  "matcher": "*",
  "hooks": [
    {
      "type": "command",
      "command": "uv run --isolated --no-project --no-config --quiet --python \">=3.10\" C:/Users/<user>/.claude/hooks/worker-quota-guard/worker_quota_guard.py --provider claude || exit 1",
      "timeout": 60
    }
  ]
}
```

### Codex

Add to `~/.codex/hooks.json` `hooks.PreToolUse`, using the Codex installed path
and `--provider codex`:

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "uv run --isolated --no-project --no-config --quiet --python \">=3.10\" C:/Users/<user>/.codex/hooks/worker-quota-guard/worker_quota_guard.py --provider codex || exit 1",
      "timeout": 60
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
uv run --no-project --with pytest -m pytest hooks/worker-quota-guard/tests --tb=short -q
```
