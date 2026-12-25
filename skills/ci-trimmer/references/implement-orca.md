# Implement with `orca` (step 9)

How step 9 of `SKILL.md` implements the filed issues when `IMPLEMENT_WITH` is
`orca`.

**`orca`:** select the Orca executable as the orca-cli skill says
(`ORCA_CLI_COMMAND` if set, otherwise `orca`), then:

```bash
<orca> agent launch --agent <claude|codex> --surface terminal --json \
  --prompt "Use the orca-issue-coordinator skill to coordinate GitHub issues #<number> #<number> ... through to merge."
```

When `result.launch.prompt.outcome` is `journaled` or `handed-to-terminal`,
report the handle (`result.launch.outcome.handle`) and the issue numbers
and end. If the launch fails, report its error; the issues stay filed.
