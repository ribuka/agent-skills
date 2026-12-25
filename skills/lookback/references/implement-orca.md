# Implement with `orca` (step 8)

How step 8 of `SKILL.md` implements the filed issues when `IMPLEMENT_WITH` is
`orca`.

**`orca`:** hand the filed issues to a new Orca agent that runs the
orca-issue-coordinator skill as the Coordinator (its workers implement them
in parallel and it merges them one at a time), and do not wait for it.
Select the Orca executable as the orca-cli skill says (`ORCA_CLI_COMMAND`
if set, otherwise `orca`), then start the agent running this one
(`claude` or `codex`) in this checkout, as a terminal: the Coordinator must
run in an Orca terminal.

```bash
<orca> agent launch --agent <claude|codex> --surface terminal --json \
  --prompt "Use the orca-issue-coordinator skill to coordinate GitHub issues #<number> #<number> ... through to merge."
```

The handoff is done when `result.launch.prompt.outcome` is `journaled` or
`handed-to-terminal`: report the agent handle (`result.launch.outcome.handle`)
and the issue numbers; this session's work ends here. If the launch fails
(e.g. Orca is not running), report its error; the issues stay filed.
