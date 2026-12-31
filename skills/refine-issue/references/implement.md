# Implement (step 10)

How step 10 of `SKILL.md` implements the issues, only with `--implement`.

- If step 8 saved a markdown file instead of a GitHub issue, do not
  implement; report that there is no GitHub issue to implement and end.
- If the updated issue was given as a URL, compare the URL's owner and
  repository (ignoring case) with the output of
  `gh api --method GET "repos/{owner}/{repo}" --jq .full_name`. If they differ
  or the command fails, do not implement: `Closes #<number>` would close an
  unrelated issue of this repository. Report that the issue was updated but
  belongs to another repository (or the error), and end.
- Implement the issue this run created (Create mode) or updated (Update
  mode). When the work was split into several issues, implement them one at
  a time in the order they were created, repeating the steps below for each.

For each issue:

1. Prepare a new branch from the latest default branch:
   - If `git status --porcelain` prints anything, do not implement; report
     the uncommitted changes and stop.
   - Get the default branch with
     `gh api --method GET "repos/{owner}/{repo}" --jq .default_branch`,
     then run `git fetch origin`.
   - Name the branch `issue-<number>`. If that name already exists locally
     (`git show-ref --verify --quiet refs/heads/<name>`) or on origin
     (`git ls-remote --exit-code --heads origin <name>`), use the first
     free one of `issue-<number>-2`, `issue-<number>-3`, ...
   - `git switch -c <name> origin/<default-branch>`.
2. Run the implement-review-merge skill in Standalone mode to implement the
   issue on that branch through to merge. Put `Closes #<number>` in the pull
   request body.
3. If the issue was not merged (including when that skill stopped to ask
   the user), stop there and report the issues left filed but not
   implemented, by number.
