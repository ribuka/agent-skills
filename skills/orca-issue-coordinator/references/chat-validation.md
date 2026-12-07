# Chat Coordinator validation (Issue #105)

What was checked against a real Orca for running this skill's Coordinator in
an Orca chat, and what was not. Unit tests (local fakes) cover the scripts;
this file records only real-runtime evidence.

## Environment

- Orca 1.4.291 on Windows 11, local host. `orca agent send` exists since
  1.4.287.
- Date: 2026-12-08 (JST).

## Verified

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
4. **Worker cards.** Orca's own data showed that `worker-start` records the
   worker's card (`agent-start`) in the journal of the calling chat whenever
   the caller has an Orca session, and that a terminal caller records none.
5. **Orca quota refresh interval.** `orca account list --json`
   `rateLimits.claude.updatedAt` advanced about every five minutes (its age
   reached 281 seconds before refreshing), and asking did not make Orca
   refetch. Hence the 360-second limit for Orca evidence in `quota-guard`.

## Not verified

- A full Run started from a chat: worker cards appearing in the Coordinator
  chat, notification delivery after the turn ends, `reply` to a `question`,
  and completion handling.
- A `coordinator-wait` or `quota-guard` automation waking a chat
  Coordinator during a Run (only the mechanism in 2 and 3 was checked).
- `agent send` to a closed chat: the CLI cannot close a chat, so this was
  not reproduced. `wake-chat` reports `sent: true` only when the receipt
  names the requested session.
- Terminal-mode regression in a real Run; only unit tests cover it.
- A chat worker (structured chat with `structworker_…`) as Coordinator: the
  user saw no cards for one earlier, which conflicts with item 4.

## Cleanup

The automations created for item 2 were removed. The two throwaway chats
must be closed by hand in Orca (the CLI cannot close a chat).
