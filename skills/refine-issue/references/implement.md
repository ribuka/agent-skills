# Implement (step 10)

How step 10 of `SKILL.md` implements the issues, only with `--implement`.

- If step 8 saved a markdown file instead of a GitHub issue, do not
  implement; report that there is no GitHub issue to implement and end.
- Implement only when the issue is in the repository that the steps below
  use. Both of these must name the same host, owner, and repository as the
  issue URL that step 8 printed (ignore case and a trailing `.git`; an SSH
  URL such as `git@github.com:acme/app.git` names them too):
  - every `origin` line of `git remote -v`, fetch and push (at least one
    each);
  - the output of `gh api --method GET "repos/{owner}/{repo}" --jq .html_url`.

  If one differs or cannot be read, do not implement: report the issue URL
  and what differs (or the error), and end.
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
