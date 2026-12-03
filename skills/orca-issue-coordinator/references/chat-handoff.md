# Chat handoff

Use this only when `check_preconditions.py` exits `2` and prints
`preconditions: handoff`: this conversation is a local Orca chat (Claude Chat
or Codex Chat), and every precondition except the Orca terminal passed. The
Coordinator needs an Orca terminal, so hand the invocation off to a new
Coordinator in a terminal of the same workspace before any Run exists.

`<skill-dir>` and the printed values (`orca-executable:`, `chat-agent:`,
`chat-worktree:`) mean the same as in `SKILL.md` and the script output.

## Steps

1. Do not run `local_main.py freeze`, `resolve_config.py`, the Orca guides,
   `run-create`, or any other Run step in this chat.
2. Build `<prompt>`: the user's invocation reproduced verbatim, with the
   arguments exactly as the user wrote them: `/orca-issue-coordinator <args>`
   for Claude, `$orca-issue-coordinator <args>` for Codex.
3. Run, once:

   ```bash
   uv run --no-project <skill-dir>/scripts/handoff_to_terminal.py --orca <orca-executable> --agent <chat-agent> --worktree <chat-worktree> --prompt <prompt> [--model <id>]
   ```

   - Claude: always pass your exact model ID from your system prompt (e.g.
     `claude-opus-5-5`, not an alias such as `opus`) as `--model`. The script
     takes the effort from `CLAUDE_EFFORT`.
   - Codex: pass no `--model`; the script reads the chat's model and effort
     from the Codex app-server.
4. Act on the exit code:
   - `0`: report to the user that the Coordinator now runs in an Orca
     terminal, with the `terminal:` handle and the `model:` / `effort:` it
     runs with (`effort: default` means Orca's default effort). With
     `prompt: unconfirmed`, also say that the command may not have reached
     the terminal: if the terminal is not running it, run the same command
     there. Then end the turn.
   - `3`: the model is unknown. Ask the user for the model and effort to
     hand off, giving the `need-model:` reason. Rerun step 3 with the answer
     as `--model <id> --effort <level> --model-source user`. If the user
     cancels, start nothing and end the turn.
   - `1`: report the `error:` line and stop.

## Never

- Never send the prompt again (`terminal send` or a second launch), even with
  `prompt: unconfirmed`: the Coordinator may already be running.
- Never retry a failed handoff, or start the Coordinator another way
  (`terminal create`, `agent launch` by hand, another workspace).
- After the handoff, never monitor, wait for, or schedule a wake-up for the
  terminal's Run from this chat; the terminal Coordinator owns it.
