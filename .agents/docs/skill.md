# Skill instructions

Skill instructions are `SKILL.md`, `references/`, and the text that scripts output for the agent (including prompts they build).

## Where to put an instruction

Decide by when the instruction is needed, not by its length alone. Take the first row that fits:

| Instruction | Place |
|---|---|
| A prohibition or rule that must hold even if the agent never reads another file (e.g. "never merge a pull request") | `SKILL.md` |
| Long details that one step looks up or fills in: option tables, templates, lists of criteria | A file in `references/`, linked from that step |
| Needed in nearly every run | `SKILL.md` |
| Needed only in some situations, and a script the skill already runs knows which (a setting, an exit kind, a state it found) | That script's output, only when it applies (**Conditional output**) |
| Needed only in some situations, and the agent judges which (the mode, the request, what it finds during the work) | A file in `references/` (**Reference files**) |

- Keep an instruction in `SKILL.md` when the text that would point to it is about as long as the instruction itself.
- Do not add a script, or a step that runs one, only to judge a condition the agent can judge itself.

## Conditional output

- A few lines: print the instruction itself. Longer: keep it in a file in `references/` and print the file's absolute path.
- Print nothing about it when it does not apply.
- In `SKILL.md`, document the output line and tell the agent to follow it. Do not repeat there how to judge the condition.
- When a script builds a prompt, include a sentence only when it applies to that prompt.

## Reference files

- In `SKILL.md`, write when to read the file, not a summary of it: an agent may act on the summary without reading the file.
- Point to the file from every path that leads to the situation, including retries, resumes, and messages that arrive unexpectedly.
- Make every file the agent has to read reachable directly: linked from `SKILL.md`, or its path printed by a script. Reference files may link to each other, but never leave such a link as the only way to a file.
- Tell the agent to read the file again when its content is no longer in the conversation (e.g. after compaction).
- Say what to do when the file cannot be read.
- Check that the file can be read at the moment it is needed. For example, `hooks/worker-quota-guard` denies a worker's file reads while the 5-hour quota is paused, so have the worker read what it needs then beforehand, and keep the minimum in `SKILL.md`.

## Moving existing instructions

- Moving must not change a rule. Compare the text before and after sentence by sentence, and list every sentence that changed in the pull request.
- Follow each path that used the moved text (first run, retry, resume) and confirm that it still reaches the text at the same point.
- Update every reference to the moved text (step numbers, section names, links) in the skill's files, other skills, and tests.
- Leave the text in one place only.
