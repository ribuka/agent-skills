# Asking the user

Read this right before asking the user a question, and before handling the
reply when it is no longer in this conversation, together with `SKILL.md`
**Asking the user**, which holds the message's format and the rules that always
apply. `<skill-dir>`, `<orca>`, and `<run-id>` mean the same as in `SKILL.md`.

## Why a separate chat

`AskUserQuestion` stops the whole Run until the user answers.
`request_user_input_async` does not, but no answer arrives until every open
question is answered, so independent questions wait for each other, and a
timed wake-up of a chat can remove the choices of an unanswered question. A
separate Claude chat asks instead, in both Codex and Claude Code; Orca sends a
push notification for its question, only that chat waits, and it mails the
answer to the Run.

## Open a question chat

1. Give the question an ID that is new in the Run (`q1`, `q2`, ...). One ID
   covers one set of at most 4 related questions; give independent questions
   (e.g. about different PRs) and any beyond 4 their own IDs, so that one
   answer never waits for another.
2. Write `tmp/<run-id>/question-<id>.json` with your file-writing tool: an
   array with, per question, `question` (enough to decide on, with the
   Issue/PR numbers), `header` (at most 12 characters), and 2-4 `options`
   that follow the **Options**, the recommended one first, each with a
   `label` and a `description`.
3. Run:

   ```bash
   uv run --no-project <skill-dir>/scripts/ask_user.py --orca <orca> --run <run-id> --id <id> --questions-file <path>
   ```

   When an earlier question's chat has already answered (`answer=` is not
   `pending`), add `--reuse <session-id>` with the latest such chat, to keep
   the number of tabs down; the script starts a new chat when that one
   cannot take the question.
4. Record the printed session ID in the checkpoint's `question:` and
   `question-chats:` lines and end the turn as usual. On exit `1`
   (`error: <reason>`), state the error in one line, record
   `chat=none reopen=yes`, and continue the Run: the question in the message
   still stands, and the next resume opens the chat once more
   ([Waiting](waiting.md) **On every resume**).

## After asking

- **Take the answer** from the question chat's mail (**Receive messages** in
  [Waiting](waiting.md)) or from a reply the user writes here,
  whichever comes first; record it in `answer=` at once. When the reply here
  comes first and the chat still shows the question, tell the user in one line
  that they can skip it there; Orca cannot withdraw it.
- When the user answers with a question or an opinion instead of a choice,
  reply here in prose and end the turn. Do not open a question chat for it
  again: record `chat=none reopen=no`, keep `answer=pending`, and take the
  user's next message as the answer.
