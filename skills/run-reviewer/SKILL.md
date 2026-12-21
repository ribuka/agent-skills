---
name: run-reviewer
description: Launch a coding agent (Codex CLI, Claude Code, or GitHub Copilot CLI) non-interactively as a reviewer with a prompt file, and report how it ended (final message, timeout, usage limit). A building block that other skills' scripts call; not meant to be used directly.
disable-model-invocation: true
---

# Run reviewer

Launches the reviewer a caller asks for and waits for it. The caller writes
the prompt and decides what to do with the result.

```
bash ~/.agents/skills/run-reviewer/scripts/run_reviewer.sh --author <agent> [--reviewer <agent>] --prompt-file <file> [--output-file <file>] [--log-file <file>] [options]
bash ~/.agents/skills/run-reviewer/scripts/run_reviewer.sh --author <agent> [--reviewer <agent>] --check [options]
```

`<agent>` is `claude`, `codex`, or `copilot`.

- `--author` (required): the agent asking for the review. It is never guessed.
- `--reviewer`: the agent that reviews. When omitted, a default is configured
  for each author. The same agent as the author is allowed.
- `--model`, `--effort`, and the other launch options default to the settings
  of the reviewer. See [references/options.md](references/options.md).
- `--prompt-file`: the prompt, passed to the reviewer through stdin.
- `--output-file`: on success, receives the reviewer's final message. On any
  failure the file is neither created nor changed.
- `--log-file`: receives the reviewer's log and is kept; the caller deletes
  it. Without it, the log is temporary.
- `--check`: launches nothing. Runs the same validation as a launch and
  prints `reviewer: <agent>`, `model: <model>`, `effort: <effort>`, and, for
  a codex reviewer, `sandbox: <mode>`, one per line. For a copilot reviewer,
  the model or effort `default` means that Copilot CLI decides.

The reviewer runs in the current directory and inherits the environment. Its
own output never reaches this script's output. Stopping the script (INT or
TERM) also stops the reviewer and the processes it started. A reviewer cannot
launch another reviewer.

## Exit codes of run_reviewer.sh

| Code | Meaning |
|------|---------|
| 0 | The reviewer ended successfully (or `--check` passed) |
| 1 | Invalid arguments or settings, a nested launch, the reviewer's CLI is missing, or no final message with `--output-file` |
| 75 | The reviewer stopped on its usage limit (never for copilot) |
| 124 | Codex hard timeout |
| 125 | Codex heartbeat timeout (hang suspected) |
| other | Exit status of `codex exec` / `claude -p` / `copilot` |

Failures print an `error:` line to stderr, followed by the tail of the
reviewer's log when the reviewer ran. Exit 75 also prints to stdout:

```
reviewer-quota-exhausted: <claude|codex>
reviewer-quota-detected-at: <ISO 8601 local time>
reviewer-quota-reset: <reset-time>
```

`<reset-time>` is the reset time the reviewer stated (an ISO 8601 time, or its
own phrase such as `resets 10:10am (Asia/Tokyo)`), or `unknown`. A phrase
without a date means its occurrence nearest to the detection time.

## Diagnose a missing result

When the reviewer exited 0 but did not do what the prompt asked, pass the file
given as `--log-file` and the reviewer `--check` printed:

```
bash ~/.agents/skills/run-reviewer/scripts/diagnose_log.sh <claude|codex|copilot> <log-file>
```

It prints the tail of the log to stderr, and exits 75 with the three lines
above when the reviewer stopped on its usage limit, 0 when not (always for
copilot), and 1 on invalid arguments or an unreadable log.
