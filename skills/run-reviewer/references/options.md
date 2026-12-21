# run-reviewer options

## Settings

Each value comes from, in order of precedence:

1. The matching command-line option, for a single run.
2. `config.local.conf` in the skill directory: the user's personal settings,
   ignored by git and optional. Set only the keys to change.
3. `config.conf` in the skill directory: the shared defaults, the only place
   defaults are defined. A missing key stops the script.

Both files use the same format, with LF or CRLF line endings:

- One `KEY=value` per line. Blank lines and lines whose first non-blank
  character is `#` are skipped.
- Spaces around the key and the value are trimmed. Everything after the first
  `=` is the literal value, keeping inner spaces and `=`: no shell evaluation,
  no quote removal, no inline comments.

Both whole files are checked before the reviewer is launched. An unknown key,
a duplicate key, an empty value, a line without `=`, or an unreadable file
prints `error: <file>: ...` to stderr and exits 1.

## Options for every reviewer

| Option | Key | Notes |
|--------|-----|-------|
| `--reviewer <claude\|codex\|copilot>` | `REVIEWER_FOR_CLAUDE`, `REVIEWER_FOR_CODEX`, `REVIEWER_FOR_COPILOT` | The key is chosen by `--author`. Other values exit 1 |
| `--model <model>` | `CODEX_MODEL` / `CLAUDE_MODEL` / `COPILOT_MODEL` | Copilot: `default` passes no model, so Copilot CLI decides |
| `--effort <effort>` | `CODEX_EFFORT` / `CLAUDE_EFFORT` / `COPILOT_EFFORT` | Codex: passed as `-c model_reasoning_effort=<effort>`. Claude: `low` / `medium` / `high` / `xhigh` / `max`. Copilot: `default` passes no effort, so Copilot CLI decides |

An option the reviewer does not take exits 1 with
`error: <option> is not supported by the <reviewer> reviewer`.

## Codex only

| Option | Key | Notes |
|--------|-----|-------|
| `--sandbox <mode>` | `CODEX_SANDBOX` | `read-only` / `workspace-write` / `danger-full-access` |
| `--network-access <true\|false>` | `CODEX_NETWORK_ACCESS` | `workspace-write` only |
| `--timeout-seconds <n>` | `CODEX_TIMEOUT_SECONDS` | Hard limit on the whole run |
| `--heartbeat-timeout-seconds <n>` | `CODEX_HEARTBEAT_TIMEOUT_SECONDS` | Kill when the progress log stops growing |
| `--approve-for-me` | - | Passed through to `codex exec` |

The log's path is printed to stderr at start, so it can be tailed.

Every run also passes `--disable memories --disable plugins --disable apps
--disable computer_use --disable browser_use --disable image_generation
-c mcp_servers={}`: a reviewer uses none of them, and each would add its
instructions and tools to every request. No option or key changes this.

## Claude only

| Option | Key | Notes |
|--------|-----|-------|
| `--permission-mode <mode>` | `CLAUDE_PERMISSION_MODE` | `acceptEdits` / `auto` / `bypassPermissions` / `manual` / `dontAsk` / `plan` |

## Copilot only

| Option | Key | Notes |
|--------|-----|-------|
| `--permission-mode <mode>` | `COPILOT_PERMISSION_MODE` | `allow-all` / `assisted`. Other values exit 1 |

- `allow-all`: every tool, path, and URL is allowed (`copilot --allow-all`).
- `assisted`: Copilot CLI judges each request (`copilot --assisted-approval`).

Every run also passes `--output-format json --no-ask-user
--disable-builtin-mcps`: the events tell the final message from the remarks
between tool calls, nobody can answer a question, and the built-in GitHub MCP
server would let the reviewer act on GitHub on its own.

Copilot's usage limit is not detected, because its message is not known: such
a stop ends with the exit status of `copilot` and the log tail, never with 75.

## Reviewer log

On failure, the last 40 lines of the log go to stderr, each cut to 300
characters and marked `... [truncated <n> chars]` when cut. With
`--output-file`, Claude's stderr and stdout are collected separately: the log
holds stderr, a `---- reviewer stdout ----` line, then stdout, and the line
limits apply to each. Copilot's are always collected this way; its stdout is
JSON events. The usage limit is detected only in the last 5 lines (for Codex,
only in its error events), so a review that quotes such a message is not
mistaken for one.
