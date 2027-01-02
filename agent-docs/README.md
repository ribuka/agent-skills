# Common agent docs

Rules for the common agent docs: what they may hold, and how other repositories copy them.

- The originals are in `agent-docs/` of the `ribuka/agent-skills` repository. Other repositories hold copies in `.agents/docs/common/`.
- The docs hold nothing specific to one repository. Copy them as-is, together with the files they link to.
- Do not write in them what belongs to one repository: its name, paths inside it (`tests/...`, `src/<package>/...`), Issue or PR numbers, or values measured and chosen in it (such as a pytest worker count). The location of the originals, written in this file, is the only exception.
- Put a repository's own rules in files outside the folder, and link from them to the files in it. Files in the folder link only to each other.
- In a copy, start each file with the line `<!-- source: ribuka/agent-skills/agent-docs/<file> @ <commit> -->`. The original files carry no such line.
- To change a rule, change the original, not a copy.
- Update a copy with the `sync-agent-docs` skill of `ribuka/agent-skills`, and commit the result in the copy's repository as a normal commit. Do not share these files through symbolic links: the original's changes would then leave no history or pull request in the copy's repository.
