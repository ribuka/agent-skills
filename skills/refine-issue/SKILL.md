---
name: refine-issue
description: Refine a feature request or an existing GitHub issue into an implementation-ready issue with no ambiguity left, interviewing the user with multiple-choice questions until every open point is decided, then create the issue (or save it as markdown when there is no git remote) or update the existing one on GitHub; with `--implement`, then implement it through to merge in the same session with the implement-review-merge skill; with `--auto`, do both without the interview. Use when the user asks to file, refine, clarify, or write up an issue, even with only "起票して", or to file an issue and then implement it, e.g. "起票してから実装して" (use `--implement`), "この要望を issue にして", "issue 12 を詰めて". Do not use when the user only asks to implement an existing issue.
disable-model-invocation: false
---

# Refine issue

Turn a rough request or an existing issue into an issue that an implementer
can pick up without asking a single question.

## Done when

- The issue is broken down to implementable granularity.
- No ambiguity remains in the specification or the implementation approach.
  Every open point was either settled from the codebase, decided by the
  user through a multiple-choice question, or (only without an interview,
  or for the points not asked yet when the user delegates the rest partway
  through the interview, see step 5) settled by the recommended option and
  marked `[auto]`.
- Every acceptance criterion states its `Intent:` and has a `Check:` the
  implementing agent can run in its expected environment and permissions,
  with a stated `Passing:` result, or is a user-required pre-merge check
  with a plan recorded in the issue (see step 4).

## Output format

Issues this skill writes keep this format, which other tools may rely on.
The template's section headings (`## Background`, `## Goal`,
`## Specification`, `## Related issues`, `## Out of scope`,
`## Implementation plan`, `## Acceptance criteria`, `## Post-merge checks`,
`## Decisions`) and the labels stay in English whatever the issue's language.

- Each acceptance criterion:

  ```markdown
  - [ ] Intent: <the property that must hold, independent of how it is checked>
    - Check: <test, command, or operation; one way to check the property>
    - Passing: <the result that counts as passing>
  ```

  `Intent:` is the criterion; `Check:` and `Passing:` are one example of
  checking it.
- Each line in Decisions is `- <question>: <decision> (<reason>)`. The
  separator is an ASCII colon and a space (`: `) in every language, including
  Japanese; never use the full-width colon (`：`). A
  decision the user did not choose (the recommended option taken without an
  interview, or for a point not asked yet when the user delegated the rest
  partway through the interview) starts with `- [auto] `. Points the code or
  docs settled are not marked.
- A `## Related issues` section appears when an open issue or unmerged pull
  request touches the same feature, file, or state. It states the assumed
  state of the default branch and decides every point that depends on the
  other's outcome for each case; it never says "undecided".

## Inputs

| Input                  | Mode    | Output |
|------------------------|---------|--------|
| A request (free text)  | Create  | New GitHub issue, or a markdown file when there is no git remote |
| An issue number or URL | Update  | The same issue, rewritten on GitHub |

If the input is both (an issue number plus extra requests), use Update mode
and treat the extra requests as additional requirements.

**`--implement`:** when the arguments include `--implement`, or the user's
own message asks to implement the issue after filing it (e.g.
"起票してから実装まで", "実装まで進めて"), run step 10 after step 9. It works
in both modes and combines with `--no-interview`; without
`--no-interview`, interview first as usual.

**`--auto`:** shorthand for `--no-interview --implement`: do exactly what
this skill says for those two together. Treat the user's own message the
same way when it asks both to skip the interview and to implement the issue
after filing it (e.g. "おすすめで実装まで進めて"). Passing either of the two
along with `--auto` changes nothing.

## Workflow

### 1. Gather the source

- Create mode: the user's request.
- Update mode: read the issue and its comments. Comments may contain
  decisions; take them into account.

  ```bash
  gh api --method GET "repos/{owner}/{repo}/issues/<number>" --jq '{number, title, body, labels: [.labels[].name]}'
  gh api --method GET --paginate "repos/{owner}/{repo}/issues/<number>/comments" --jq '.[] | {user: .user.login, created_at, body}'
  ```

`gh` fills `{owner}/{repo}` from the git remote. When the input is an issue
URL, write the URL's owner and repository there instead in every command on
that issue (the two above and step 8's Update mode); otherwise an issue of
another repository would be taken for the same number in this one.

### 2. Investigate the codebase

Read the code, docs, and existing issues the request touches. Resolve
everything the repository already answers (existing conventions, file
locations, APIs, naming, test layout) yourself. Never ask the user something
the code can answer.

Find open issues and unmerged pull requests that touch the same feature,
files, or state. One call lists both:

```bash
gh api --method GET --paginate "repos/{owner}/{repo}/issues" -f state=open -f per_page=100 --jq '.[] | {number, title, is_pr: (.pull_request != null)}'
```

Read the bodies of those that may be related with step 1's first command (it
works for pull requests too). Write what you find in Related issues.

### 3. List the open points

Write down every point that still has more than one reasonable answer:
behavior, scope and non-goals, inputs/outputs, error handling, edge cases,
UI/CLI/API shape, configuration, compatibility, data migration, tests,
documentation. Treat vague words ("fast", "appropriate", "etc.", "as needed")
as open points until they are made concrete.

Also list these as open points where they apply to the change; list none when
none applies:

- **Conflicting rules**: when two rules apply to the same input or moment,
  which one wins. Existing behavior kept "as before" counts as a rule.
- **Changes in between**: for check-then-act, waiting, or event-driven steps,
  the outcome if meanwhile the target changes or disappears, a new or repeated
  input arrives, or no response comes; if cancellable, the last moment to cancel.
- **Failures and timeouts**: for each external command, write, or wait the
  change adds, the outcome when it fails and when it times out; for each time
  limit, where it starts and ends.
- **External input**: the accepted format, and what happens to anything else.
  Decide the format from real data when it is available.

For these, decide only the outcome and the scope, not the mechanism. Not every
case has to be supported: leaving one out in `Out of scope` is also an answer.

### 4. Plan how each acceptance criterion is verified

For each draft acceptance criterion, name the test, command, or operation
the implementing agent can run with the environment and permissions it is
expected to have, and the result that counts as passing.

- When a criterion needs real GUI interaction, a specific device, an
  account, or a human, look for an available way to check the same
  behavior (automated tests, simulated input, a headless run). If a
  simulated check covers only part of the path, state what it covers and
  what it does not (e.g. a synthetic drop event reaches the handler but
  skips the OS drag-and-drop between processes).
- A check the agent cannot run by itself is not an acceptance criterion by
  default. This includes a check that needs a tool or permission the agent
  lacks (e.g. `gh` cannot attach an image to a pull request). If the check
  is still wanted, record it as a post-merge check.
- When a criterion uses a measured value as a threshold, measure the
  default branch at least 3 times and look at the median and the spread
  (minimum to maximum) before choosing the value. State in `Passing:` how
  run-to-run variation is handled (e.g. judged on the median, or m of n
  runs pass), and record the measurements in Decisions.
  - Measure the baseline through the `Check:`'s same entry point, data,
    and settings (the same function or command). When the default branch
    cannot run that check (the feature is missing or fails), measure a
    prototype that goes through the same entry point.
  - Never choose a threshold from a measurement that skips or replaces
    part of the path (e.g. a prototype that processes all the data at
    once while the real code processes it chunk by chunk).
  - In Decisions, record the entry point measured and whether it ran on
    the default branch or a prototype.
- When a criterion records a value only the PR's own CI produces (a value
  known only after that PR's CI runs, e.g. the duration or run ID of the
  PR's run), have it recorded in a pull request comment, and make
  `Check:` reading that comment.
  - Require recording it in a file only when a file is needed: the user
    asks for it, or the repository's rules keep measurements in files.
    Then state in `Passing:` the run that counts (the run of the last
    commit that changed what is measured) and that later commits not
    changing what is measured do not replace the value.
- Only when the user explicitly requires such a check before merging, keep
  it as a pre-merge acceptance criterion and decide, before publishing: who
  runs it, the environment and steps, when it runs (e.g. after review, on
  the PR head), the passing result, and what happens if it cannot be run.
  Ask the user only for the points the code and existing procedures cannot
  settle.
- When whether a merge-deciding check can be run at all cannot be judged
  from the code and existing tests, split off a short investigation first
  (a separate issue or a first implementation step whose result decides the
  remaining criteria), and settle the criteria from its result.

Add every point this leaves undecided (e.g. whether a real-device check
must block the merge) to the open points.

### 5. Interview the user

Resolve the open points with a multiple-choice question tool, within that
tool's limits:

| Tool | Available | Questions per round | Options per question |
|------|-----------|---------------------|----------------------|
| `AskUserQuestion` (Claude Code) | Always | 1-4 | 2-4 |
| `request_user_input` (Codex) | Plan mode only | 1-3 | 2-3 |
| Numbered options in plain text | When neither tool is available | 1-4 | 2-4 |

- Ask the most fundamental questions first; later questions often depend on
  earlier answers.
  - When the request names a means (e.g. copying to the clipboard) and your
    investigation shows that the requested means cannot meet the expected
    scale or the purpose, ask about the requested means itself before any
    detailed question. Include alternative means that meet the purpose
    (e.g. an existing file export) among its options.
- Give concrete, mutually exclusive options. Put your recommendation first
  and mark it `(Recommended)`; explain each option's trade-off in its
  description.
- Read free-text answers carefully: they may add requirements or open new
  points.
- After each round, go back to step 3. Repeat until no open point remains.

**Without an interview:** when the arguments include `--no-interview`, or
the user asks to skip the interview (e.g. "インタビュー無しで", "おすすめで進めて"):

- Do not skip steps 2–4 or the checks in step 6.
- Do not ask; take the recommended option for each open point and record it
  in Decisions marked `[auto]`.
- Do not create a pre-merge check run by a person; step 4 keeps one only
  when the user explicitly requires it. Put such wanted checks under
  Post-merge checks.
- Step 7 still follows `CONFIRM_BEFORE_PUBLISH`.
- In step 9, list the `[auto]` decisions.

**Delegated partway:**

- When the user answers one question with the recommendation (picks the
  `(Recommended)` option, or writes "おすすめ" in Other), treat it as the
  answer to that question: it is the user's decision, not `[auto]`.
- When the user delegates the rest partway through the interview (e.g.
  "あとはおすすめで", "残りは任せる"):
  - Keep the points already answered as the user's decisions.
  - Take the recommended option for only the points not asked yet, and mark
    them `[auto]`.
  - From then on, follow "Without an interview" above: do not skip steps
    2–4 or the checks in step 6, do not create a pre-merge check run by a
    person, and list the `[auto]` decisions in step 9.
- When you cannot tell whether an answer is the answer to that one question
  or a delegation of the rest, treat it as the answer to that question and
  keep asking in the next round.

### 6. Write the issue

Follow [the issue template](references/issue-template.md). Write the issue
in the language of the user's request (Update mode: of the existing issue).

- Update mode: rewrite the whole body; do not keep the old body (GitHub keeps
  the edit history). Fold every still-valid intent of the old body and its
  comments into the new one. Update the title too if it no longer fits.

Before publishing, check the draft against "Done when" and these points:

- Each criterion's `Passing:` is consistent with both the Specification and
  the current code.
- Every count you wrote matches the items you listed (count them again).
- Every statement about current behavior ("same as X", "at the time of Y")
  rests on a file and function you read. For behavior driven by a trigger
  ("push on commit", "apply on save"), list every path that changes the
  state and confirm whether each goes through the trigger.
- Related issues contains no "undecided" or "decide before starting".
- The section headings and labels are in English, and every line in
  Decisions separates the question from the decision with `: `.
- Each of the four kinds of points at the end of step 3 that applies to the
  change has its answer in the Specification, or is left out in `Out of scope`.
  Any sentence that reads as "all" or "any" is reworded to state the scope it
  covers.
- No step of the Implementation plan contradicts the Specification, including
  a step that would change something the Specification says stays unchanged.

If any sentence still allows two readings or a check fails, go back to
step 5.

### 7. Confirm (optional)

Read `CONFIRM_BEFORE_PUBLISH` from `config.conf` in the same folder as this
`SKILL.md` (the shared defaults). If `config.local.conf` (the user's git-ignored
settings) exists beside it, read it too: a key it sets overrides the value
from `config.conf`. Both files use `KEY=value` lines; skip blank lines and
lines starting with `#`, and trim the key and value.
If `false`, go straight to step 8. If `true`, ask for approval with the
multiple-choice tool (approve / request changes), one question per issue:

- Put the whole title and body in the question text itself (Claude Code:
  `question` of `AskUserQuestion`), after one first line that says what
  approval is asked for. Never replace them with a summary, an excerpt, or a
  file path, and never rely on text written before the tool call: it may reach
  the user only as a short summary.
- When the user requests changes, apply them and ask again the same way, with
  the whole changed title and body, not only the differences.
- If the tool is unavailable or the call fails, write the same text with
  numbered options as the final message, end the turn, and wait for the
  user's reply.
- Publish only an issue the user approved. No answer is not an approval.

### 8. Publish

Write the body to a file under `tmp/` (git-ignored) with your
file-writing tool, not a shell heredoc (the body contains quotes and
backticks), and pass it with `-F body=@<file>`, never inline. Pass the title
with `-f`, never `-F` (`-F` converts a numeric title and reads a title that
starts with `@` as a file name). Delete the file once the issue is created,
updated, or saved as markdown.

**Update mode:**

```bash
gh api --method PATCH "repos/{owner}/{repo}/issues/<number>" -F body=@tmp/issue-body.md [-f title="<title>"] --jq .html_url
```

**Create mode:** run `git remote`. When it fails or prints nothing, save a
markdown file. When it prints a remote, publish to GitHub. First confirm the
repository:

```bash
gh api --method GET "repos/{owner}/{repo}" --jq .full_name
```

Only after that command exited 0, create the issue with a separate command:

```bash
gh api --method POST "repos/{owner}/{repo}/issues" -f title="<title>" -F body=@tmp/issue-body.md --jq .html_url
```

**When a `gh api` command of this step fails**, in either mode and whatever
the reason (permissions, network, a remote that is not on GitHub): report the
error `gh` printed, the path of the body file, and any issue this run already
filed, and end the run without step 10. Keep the body file, do not save a
markdown issue instead, and do not run the POST again: the issue may exist
although the response was lost.

**Markdown file:**

- Directory: an existing directory in the repository that already holds
  issues or task specs (e.g. `docs/issues/`, `issues/`). If none exists,
  use `docs/issues/`.
- File name: `issue_<yyyy-mm-ddTHHmm>.md` in local time, e.g.
  `issue_2026-11-02T1430.md`. Get it with `date +%Y-%m-%dT%H%M` (bash) or
  `Get-Date -Format "yyyy-MM-dd'T'HHmm"` (PowerShell).
- Never overwrite an existing file. If the name is taken (e.g. several
  issues saved in the same minute), append `_2`, `_3`, ... before `.md`
  (`issue_2026-11-02T1430_2.md`), using the first free one.
- Put the title as the first line (`# <title>`), followed by the body.

### 9. Report

Report the issue URL or the file path, and list the decisions made in the
interview and the decisions marked `[auto]`.

### 10. Implement (only with `--implement`)

Without `--implement`, end after step 9. With it, after step 9, read
[implement.md](references/implement.md) and follow it. Read it again if its
content is lost from the conversation (e.g. by compaction).
