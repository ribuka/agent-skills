# Unfound terminal

Read this when `list_workers.py` prints `"guide"`, in `SKILL.md` step 11 after
`worker-release` returned `release_unknown`, or at the end of the Run.

An **unfound-terminal release** is a worker whose `list_workers.py` row has
`unfoundTerminal: true`: Orca no longer finds the terminal it recorded, so no
retry can prove the process gone. Tell it apart by this field only, never by
the receipt's `lastError` text.

## After `release_unknown`

When `worker-release` returns `release_unknown`, run
`worker-show --dispatch <dispatch_id> --json` once, as the receipt's
`next` says, then retry `worker-release` exactly once with a fresh
request ID (without `--retry-request`). If the worker is still an
unfound-terminal release, do not retry again: write
`unreleased: <dispatch_id> <absolute worktree path> (terminal not found)`
on that Task's checkpoint entry, keep the Run going, and state it in one
line in that turn's final message.

## At Run completion

Run `worker-release` exactly once for each unfound-terminal release: if it is
released, treat it as any released worker; if it is still an unfound-terminal
release, it does not block the Run's completion.

When only unfound-terminal releases remain, report the Run complete and list
them separately under **解放を確かめられなかった worker**, one item per
worker with: the Issue number, the dispatch ID, the absolute worktree path,
the reason (Orca no longer finds the terminal it recorded, so it cannot prove
the process is gone), and what the user should do (in the Orca UI, check
whether an agent terminal is still running in that worktree, and close it if
one is).
