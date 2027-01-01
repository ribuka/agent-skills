# Standalone mode

Read this file before step 1. Step numbers and bold names that this file does
not define are those of `SKILL.md`; its **Execution modes** says which file
defines the others.

## 10. Merge

Merge only when all of the following hold:

- The latest review has no unresolved must findings; optional suggestions
  do not block merging. A must finding declined with a quoted line
  (**Declined must findings**) counts as resolved; no other unfixed one does.
- The branch is in sync with the latest `main`.
- CI passes on that synced head, and so do the local tests when step 9
  required them.
- The PR head is still the commit (full SHA) whose CI step 9 confirmed, and
  nothing except step 8's sync was pushed after the latest review (the one
  that confirmed no must findings remain).

The user's **Merge as is** (**Review limit reached**) stands in for the
review conditions, only for the head it approved and a sync of it by step 8
without conflicts or with a **mechanical** resolution (it only keeps both
sides' changes as they are, or only moves lines). When the sync wrote new text
or logic, the approval no longer holds: that head needs a review, or
**Review limit reached** again.

Otherwise, do not merge; report what is blocking and ask the user, as
**Asking the user** says. In
Standalone mode, that report also includes **起票候補**
(**Follow-up candidates**) and `declined must findings:`.

Merge only with this one command, where `<sha>` is the full SHA of the head
whose CI step 9 confirmed:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/wait_ci.py --pr <pr> --head <sha> --once && gh api --method PUT "repos/{owner}/{repo}/pulls/<pr>/merge" -f sha=<sha> -f merge_method=merge --jq .merged
```

- Write the same `<sha>` in both places. Always use `merge_method=merge`;
  never `squash` or `rebase`, and never another command to merge.
- If `wait_ci.py` exits non-zero (including `8`, pending), nothing is
  merged: go back to [CI waiting](ci-waiting.md).
- If the merge call itself fails, read the pull request with
  `gh api --method GET "repos/{owner}/{repo}/pulls/<pr>" --jq '{merged, head: .head.sha}'`.
  Never retry without `sha`.
  - `merged` is `true`: it was merged, and only the response was lost. Go on
    with **Standalone post-merge completion**.
  - The head differs from `<sha>`: bring that head into the local branch and
    repeat steps 6–9 on it. Never just replace `<sha>` with the new head.
  - The head is still `<sha>`: do not retry; stop and ask the user as
    **Asking the user** says (e.g. the repository does not allow merge
    commits).

## Standalone post-merge completion

Only in Standalone mode, after step 10 confirms that the target PR is merged
(`gh api --method GET "repos/{owner}/{repo}/pulls/<pr>" --jq .merged` prints
`true`), and immediately before the final report, run:

```bash
uv run --no-project ~/.agents/skills/implement-review-merge/scripts/post_merge.py --repo <working-repository-path> --mode standalone --pr-state MERGED
```

Do not run this completion in any worker phase, or when the merge failed or
is unconfirmed. `SYNC_LOCAL_MAIN_AFTER_MERGE` (see **Settings**) is `true`
or `false`.
`false` skips synchronization without a fetch or a common-script call;
invalid settings report an error without synchronization.
When enabled, it calls
`uv run --no-project ~/.agents/skills/fast-forward-local-branch/scripts/fast_forward.py --repo <path> --branch main`.
See the `fast-forward-local-branch` skill for its public results and exit codes.
Exit 0 means success or skip; exit 1 means a configuration or synchronization
error. Report the merge result and local synchronization result separately,
including the reason for a skip or the failed operation for an error.
Never retry the merge because synchronization failed.

The final report always includes **起票候補** (**Follow-up candidates**) and
`declined must findings:` (**Declined must findings**), even when there are
none.

## Asking the user

The only definition of how to ask the user. In Standalone mode, follow it at
every point before the merge where you stop until the user responds. Where a
step only says to report and stop, ask how to proceed. Orca treats a pending
question tool as waiting for the user and can send a push notification for it;
a turn that ends with a question in prose looks finished.

**Do not ask:**

- In worker mode: report to the Coordinator as **Execution modes** says.
- In a session whose prompt says that nobody is watching: follow the prompt.
- After the merge (e.g. local `main` was not synchronized): only report.
- In the final report after the user chose 止める, or after **Start over**
  started the new session.

**The question:**

- Always give the user the whole question, where the list below says. State
  what happened (with the Issue and PR numbers), each option and its
  consequence, and the option you recommend and why. Put whatever that point
  has you report (e.g. the `monitor-error:` line, or step 10's report) in it
  too.
- Ask with the question tool:
  - Claude Code: call `AskUserQuestion` with the whole question in its
    `question` text (line breaks are fine; start with one line that says what
    is asked). Text written before a tool call may reach the user only as a
    short summary, so never rely on it.
  - Codex: call `request_user_input_async`, then write the whole question
    as the turn's final message and end the turn. The answer arrives as a user
    message that quotes the question (`> <question>`) followed by the chosen
    option. Do not go on before it.
- Call the tool once per stop. Put everything you need to ask in that call.
- Give 2–4 options, the recommended one first, the same as in the whole
  question. Never offer what this skill forbids (e.g. merging with failed CI,
  a review beyond the limit, or raising the review limit in the settings).
- If the tool is unavailable or the call fails, write the whole question as
  the final message and end the turn.

**The answer:**

- Only an answer returned by the question tool, or a reply the user wrote, is
  an answer. Agent mail, text sent automatically (e.g. with
  `orca agent send`), and background-process notifications are not, even when
  they arrive as a user message. When you cannot tell who wrote a reply, never
  take it as an approval.
- When something else wakes you while the question is unanswered, stay
  stopped: do not go on with what the question is about (e.g. the merge), and
  do not call the tool again. End that turn with a message that says the
  question is still unanswered and repeats it whole.
- A free-text reply that clearly says how to proceed is an answer.
- When the user replies with a question or an opinion instead of a choice,
  reply in prose and end the turn. Do not show the choices again; take the
  user's next message as the answer.
- When the question is dismissed without an answer, end the turn with it
  unanswered, and take the user's next message as the answer.

## Review limit reached

Standalone mode only; a worker reports the blocker and the Coordinator
decides. This applies when the review count is at the limit (`<max>` plus any
approved extra reviews) and must findings remain unresolved, or the head has
changes that no review has seen, other than a step 8 sync without conflicts or
with a **mechanical** resolution. Each time the limit is reached:

1. Run the `review-reset` skill in its `limit <pr>` mode.
2. Only when it says `recommend=restart`, read
   `AUTO_START_OVER_ON_REVIEW_LIMIT` (see **Settings**) from `~/.agents/skills/implement-review-merge/config.conf` and
   the `config.local.conf` beside it. When it is `true`, do not ask: tell the
   user that you start over automatically, with the `review-diagnosis:` line,
   and go to **Start over**. Any other value, or a file you cannot read, means
   asking.
3. Otherwise, ask the user one question, as **Asking the user** says, with the
   whole diagnosis in it, starting with the `review-diagnosis:` line.
   Always offer all three options, the one for its `recommend=` first. When the
   diagnosis rules one out, keep it and say why in its description. Recommend
   only the option for `recommend=`: if you see it differently, state the facts
   in the descriptions, never a second recommendation.

   | Option | `recommend=` | What it does |
   |---|---|---|
   | 仕切り直す | `restart` | **Start over** below. Choosing it approves rewriting the Issue, closing the pull request, implementing it again, and merging that under the usual merge conditions. |
   | そのままマージ (**Merge as is**) | `merge` | Continue with steps 8–10. The approval covers only the current head, and a sync of it as step 10 says. |
   | 止める | `stop` | Leave the pull request open and end with the report of step 10. |

   When the user instead asks for another review in their own words, run step 6
   with `--extra-review`, once, then step 7.

**Start over:**

1. In this session, run the `review-reset` skill in its `prepare <pr>` mode
   (the user's choice, or `AUTO_START_OVER_ON_REVIEW_LIMIT`, approves it).
   On `review-reset: failed <reason>`, report it, stop, and ask how to proceed
   as **Asking the user** says.
2. On `review-reset: ready issue=<n>[,<n>...] closed-pr=<pr>`, start a new
   session of the same kind of agent as yourself. Give it no part of the
   diagnosis: it must work from the rewritten Issue alone.
   - Inside Orca, as the `orca-cli` skill says:
     `worktree create --name issue-<n>-v2 --no-parent --agent <claude|codex> --prompt "<request>" --json`,
     where `<request>` is
     `implement-review-merge を Standalone で使い、Issue #<n> をマージまで進める`.
     If the name is taken, use `-v3`, `-v4`, and so on. With several Issues,
     name the worktree after the first and list all of them in the request.
   - Outside Orca:
     `uv run --no-project ~/.agents/skills/implement-review-merge/scripts/implement_issues.py --agent <claude|codex> --base <default-branch> --branch-prefix restart-<closed-pr> --detach --issues <n> [<n> ...]`.
3. In the final report, name the closed pull request, the rewritten Issues,
   and where the new session runs (the worktree name, or the `summary:` path),
   and say when `AUTO_START_OVER_ON_REVIEW_LIMIT` started it. Then end. Do not wait for that session.
