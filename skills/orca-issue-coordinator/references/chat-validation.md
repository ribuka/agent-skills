# Chat Coordinator validation (Issue #105)

What was checked against a real Orca for running this skill's Coordinator in
an Orca chat, and what was not. Unit tests (local fakes) cover the scripts;
this file records only real-runtime evidence.

## Environment

- Orca 1.4.291 on Windows 11, local host. `orca agent send` exists since
  1.4.287.
- Skills at agent-skills `main` after PR #248 (`9cbfe2a`).
- Date: 2026-12-08 (JST).

## Mechanism checks

1. **Surface detection.** In a top-level Claude Chat (no
   `ORCA_TERMINAL_HANDLE`),
   `check_preconditions.py --orca <orca> --identity` printed
   `coordinator-surface: chat` and
   `coordinator-id: orca_session_id:<uuid>`, exit `0`.
2. **Waking an idle chat from an automation precheck.** An Orca automation
   whose precheck ran `<orca> agent send <orca_session_id> <text> --json` woke
   an idle Claude Chat (Claude Haiku) and an idle Codex Chat. Both answered in
   a new turn of the same chat. `agent send` returned `ok: true`,
   `status: accepted`, `delivery: admitted_submitted`, and a
   `receipt.orcaSessionId` equal to the target. The automation runs ended as
   `skipped_precheck`, so no automation agent started.
3. **`wake-chat` against the real CLI.** `quota_guard.py wake-chat` to the
   same two idle chats printed `{"sent": true}` and exited `1`; both chats
   answered in a new turn. To an unknown session it printed
   `{"sent": false, "error": "agent_unknown"}` and exited `1` (Orca reported
   `effectsApplied: false`).
4. **Orca quota refresh interval.** `orca account list --json`
   `rateLimits.claude.updatedAt` advanced about every five minutes (its age
   reached 281 seconds before refreshing), and asking did not make Orca
   refetch. Hence the 360-second limit for Orca evidence in `quota-guard`.

## Smoke Runs

The test Issue was ribuka/wiggum#36. It asked the worker to send the
Coordinator one `ask` question, wait for the reply, and finish with
`worker_done` without changing the repository or GitHub. Each Run was started
in its own new Orca workspace with
`orca worktree create --agent <agent> --surface <chat|terminal> --prompt <skill invocation>`.

| Run | Coordinator | Checkpoint | Result |
| --- | --- | --- | --- |
| `run_7d67b879130b` | Claude Chat | `coordinator-surface: chat`, `coordinator-id: orca_session_id:…` | Completed |
| `run_dfaa81fa9228` | Codex Chat | `coordinator-surface: chat`, `coordinator-id: orca_session_id:…` | Completed |
| `run_6db481537a93` | Claude Code in a terminal | `coordinator-surface: terminal`, `coordinator-id: term_…` | Completed |

5. **Worker cards.** In both chat Runs the user saw, in the Coordinator chat,
   a card for the pre-dispatch check worker and one for the implementation
   worker ("開始済み …"), plus a row for each worker message.
6. **Notifications after the turn ends.** In both chat Runs, the
   pre-dispatch check's `worker_done`, the implementation worker's
   `question`, and its `worker_done` each woke the idle Coordinator chat in a
   new turn.
7. **Question and reply.** Both chat Coordinators answered the worker's
   `question` with `orchestration reply`; each worker reported that it
   received the reply.
8. **Completion.** All three Coordinators verified the report (no PR, no
   remote branch), released both workers, deleted `tmp/<run-id>/`, and ended
   the Run. The Codex Chat Coordinator also asked the user a question
   (whether #36's dependency on #105 blocked it); the answer, sent with
   `orca agent send`, resumed it in the same chat.
9. **Terminal regression.** The terminal Coordinator ran the same Run to
   completion with `coordinator-surface: terminal` and its terminal handle,
   including `orchestration reply` to the worker's question.
10. **Timed wake-up through the installed `wake-chat`.** After the Claude
    Chat Run had ended, an automation fired at a set minute with the precheck
    `uv run --no-project "<quota-guard>/scripts/quota_guard.py" wake-chat --orca <orca> --session <the Coordinator chat> --text <text>`.
    The run ended as `skipped_precheck` with stdout `{"sent": true}`, and the
    same chat answered the text in a new turn.
11. **Closed chat.** Removing a chat's workspace left the chat with
    `places: []`. `wake-chat` to it printed `{"sent": true}`: `agent send`
    returned `status: accepted` for the same session, with
    `delivery: admitted_queued`. Orca then failed to start the agent
    ("Orca couldn't prepare Claude to start on the computer running this
    chat"), so no turn ran, and no other session was created. `sent: true`
    therefore means only that Orca accepted the text for that chat, not that
    the chat ran a turn.

## Not verified

- A `coordinator-wait` or `quota-guard` reservation made by a chat
  Coordinator during a Run (Pending CI, a reviewer quota retry, or a quota
  pause): the test Runs never reached one, and item 10 woke a chat whose
  Run had ended.
- A chat closed in the Orca UI while its workspace stays open.
- A chat worker (structured chat with `structworker_…`) as Coordinator.

## Cleanup

The automations, the smoke workspaces with their branches, and the workers'
worktrees were removed; ribuka/wiggum#36 was closed. The chats themselves
must be closed by hand in Orca (the CLI cannot close a chat).
