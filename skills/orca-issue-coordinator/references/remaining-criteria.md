# Remaining acceptance criteria

Read this right before merging a PR (`SKILL.md` step 15) whose latest handoff
has an `unmet/unverified acceptance criteria:` field that is not `none`, once
every other merge condition holds (sync, review, tests, CI).

1. Write one draft comment on the original Issue in this format:

   ```markdown
   ## 起票候補（下書き）

   PR #<pr> でマージ。次の受け入れ条件が残っています。起票はしていません。

   - **概要**：<残った作業を 1〜2 文で>
   - **起票を提案した理由**：<残った各条件と、満たせなかった・確かめられなかった理由>
   - **起票の価値**：<高|中|低>（Coordinator の評価: <1 行の理由>）
   ```

   Choose the value yourself from the impact on users, the effort, and any
   urgency, as far as the handoff shows them.

2. Record the comment URL, the criteria, the reasons, the value, and the
   merge-target head (full SHA) in the Run checkpoint, then merge. Keep
   `Closes #<issue>` in the PR body so the merge closes the original
   Issue; do not change it to `Refs`.
- If the comment cannot be confirmed, do not merge; handle the failure
  as a blocker.
- On resume, reuse the comment recorded in the checkpoint. If none is
  recorded and it is unknown whether it was written, check the original
  Issue for a `## 起票候補（下書き）` comment that references the same PR
  before writing one. Never write a duplicate.
