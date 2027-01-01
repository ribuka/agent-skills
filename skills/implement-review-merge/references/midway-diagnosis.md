# Midway diagnosis

Step numbers and bold names that this file does not define are those of
`SKILL.md`; its **Execution modes** says which file defines the others.

Before fixing anything, run the `review-reset` skill in its `midway <pr>`
mode, in Standalone and worker mode alike, and write its report out. Never
diagnose on your own without running it, however well you know the reviews. Do
not ask the user or the Coordinator, except where `decide` says so. Act on its
`recommend=`:

- `continue`: fix the findings as usual.
- `decide`: settle every undecided point the report lists in the Issue before
  you change any code.
  1. Choose the method and the boundary that need the fewest mechanisms the
     Issue does not ask for, even when that means changing something the Issue
     already decided.
  2. If the choice changes nothing the Issue already decided (its
     specification, scope, acceptance criteria, or a line of `## Decisions`,
     `[auto]` or not), do not ask. Add one line with the decision to
     `## Specification`, or to `## Out of scope` when the point is not to be
     supported, and one `- [auto] ` line to `## Decisions`, changing nothing
     else.
  3. If it changes something already decided, ask before editing the Issue, all
     such points in one question: the user, as **Asking the user** says; in
     worker mode, the Coordinator with the ORCA Orchestration `ask` command.
     Write the answer into the lines it changes and into `## Decisions`,
     without `[auto]`.
  4. Then fix the findings to match the decisions, and remove every added
     mechanism that they do not need.

  Never put a point about security or data loss in `## Out of scope`. Edit with
  `gh api --method PATCH "repos/{owner}/{repo}/issues/<n>" -F body=@<file> --jq .html_url`,
  in the Issue the point belongs to,
  adding a section that is missing. When the pull request closes no Issue,
  write the decisions in the same sections of its description instead. If one
  mechanism also came up in two or more reviews, treat it as `simplify` says.
- `simplify`: do not stack another fix on the same mechanism. Do one of:
  - Replace it with a smaller design that still meets the Issue's
    specification and acceptance criteria.
  - Only when the finding is classified `added-mechanism` or `unlikely-case`
    and nothing in the Issue's specification or acceptance criteria asks for
    the behavior: remove the mechanism, add one line to the Issue's
    `## Out of scope` and one `- [auto] ` line to its `## Decisions`
    (with the same command, changing nothing else), and
    decline the finding by quoting the added line. Never do this for a finding
    about security or data loss.

Record the diagnosis, whatever it recommends:

- Start the reply to that review (step 5) with the report's
  `review-diagnosis:` line, unchanged, then one line for each source that came
  up in two or more reviews. For `decide`, also quote the lines you added to or
  changed in the Issue.
- List those lines in the final report (Standalone) or with the review status
  in `worker_done`.
