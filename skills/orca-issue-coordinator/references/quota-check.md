# Quota check

Read this before the first `<quota-check>` of a Run: with `QUOTA_CHECK: true`
when `resolve_config.py` prints `quota-check-guide:`, with `false` when
[Quota pause](quota-pause.md) or
[Reviewer quota retry](review-quota-retry.md) says so. `<quota-check>` means
the same as in `SKILL.md` **Quota control**.

- **Setup, once per Run:** right after creating the Orchestration Run (its ID
  is `<run-id>`), load `quota-guard` once and run the first `<quota-check>`.
  Claude Code first performs its documented `configure` setup using `uv run`;
  Codex skips Claude setup and uses the live Codex provider. If that check
  already blocks, pause as **On PAUSED_QUOTA or UNKNOWN** in `SKILL.md` says;
  no worker has been dispatched yet. Do not reload the skill or read snapshot
  history afterwards; only run `<quota-check>` and read its one-line JSON
  result.
- **Boundaries:** run `<quota-check>` before every Task dispatch, before
  every merge-preparation dispatch, before every merge, after processing
  each `worker_done`, and on every resume. Continue only on
  READY. PAUSED_QUOTA and UNKNOWN block all new work (dispatch, merge
  preparation, merge, re-dispatch).
- **Judge READY by exit code only:** `<quota-check>` exits `0` only on
  READY. Chain the gated command as `<quota-check> && <command>` so it runs
  only on exit `0`. Never grep the JSON output to decide READY, and never
  run the gated command on a separate line after the check.
- **Tell blocked states apart by JSON:** on a non-zero exit, read the
  `state` field of the one-line JSON result to tell PAUSED_QUOTA from
  UNKNOWN. Do not rely on the specific non-zero code: PowerShell
  `-Command` (used by Codex) reports any failing native command as `1`.
  A non-zero exit without a parseable `state` counts as UNKNOWN.
