"""Tests for the local-cross-review scripts, using real git and fake codex/claude/copilot commands.

Run with: uv run --no-project --with pytest -m pytest skills/local-cross-review/tests
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

import pytest

SKILLS_DIR = Path(__file__).resolve().parents[2]
SKILL_DIR = SKILLS_DIR / "local-cross-review"
FINDINGS = "review-findings: must=1 optional=2"
REVIEW = f"### [must] Broken\n\n`app.txt:1` is wrong.\n\n{FINDINGS}\n"

HARNESS = r"""
eval "$FAKE_SETUP"
gh() { echo "gh $*" >>"$FAKE_GH_FILE"; return 1; }
fake_reviewer() {
    local message_file=""
    local previous=""
    local arg
    for arg in "$@"; do
        [ "$previous" = "--output-last-message" ] && message_file=$arg
        previous=$arg
    done
    { printf 'args: %s\ncwd: %s\n' "$*" "$(pwd -P)"; cat; } >"$FAKE_CAPTURE_FILE"
    eval "$FAKE_ACTION"
    if [ -n "$message_file" ]; then cat "$FAKE_REVIEW_FILE" >"$message_file"; else cat "$FAKE_REVIEW_FILE"; fi
    [ -z "$FAKE_LOG" ] || printf '%s\n' "$FAKE_LOG"
    return "$FAKE_EXIT_CODE"
}
claude() { fake_reviewer "$@"; }
codex() { fake_reviewer "$@"; }
copilot() {
    local FAKE_REVIEW_FILE=$FAKE_EVENTS_FILE
    fake_reviewer "$@"
}
export -f gh fake_reviewer claude codex copilot
bash "$@"
"""


def find_bash() -> str:
    """Return an available Bash executable."""
    bash = shutil.which("bash")
    if bash is not None:
        return bash
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if git_bash.is_file():
        return str(git_bash)
    pytest.skip("Bash is required to test the scripts")


class Repo:
    """A repository without a remote, on branch `feature/a` one commit ahead of `main`."""

    def __init__(self, root: Path, home: Path) -> None:
        self.root = root / "repo"
        self.home = home
        self.files = root
        self.skills = home / ".agents" / "skills"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("app.txt", "base\n", "base")
        self.git("switch", "-q", "-c", "feature/a")
        self.commit("app.txt", "one\n", "Change one")

    def environment(self) -> dict[str, str]:
        """Return an environment without the user's settings."""
        env = {
            **os.environ, "HOME": self.home.as_posix(), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        env.pop("RUN_REVIEWER_IN_PROGRESS", None)
        return env

    def git(self, *arguments: str) -> str:
        """Run git in the repository and return its output."""
        return subprocess.run(
            ["git", *arguments], cwd=self.root, env=self.environment(), check=True,
            capture_output=True, text=True, encoding="utf-8",
        ).stdout.strip()

    def write(self, name: str, text: str) -> Path:
        """Write a file in the repository."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def commit(self, name: str, text: str, message: str) -> str:
        """Write and commit a file, and return the commit."""
        self.write(name, text)
        return self.commit_all(message)

    def commit_all(self, message: str) -> str:
        """Commit everything and return the commit."""
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def configure(self, skill: str, text: str) -> None:
        """Write a skill's personal settings file."""
        (self.skills / skill / "config.local.conf").write_text(text, encoding="utf-8", newline="\n")

    def run(self, script: str, *arguments: str, review: str = REVIEW, action: str = "", log: str = "",
            setup: str = "", exit_code: int = 0, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        """Run a script of the skill with a fake reviewer returning the review."""
        (self.files / "review").write_text(review, encoding="utf-8", newline="\n")
        # Copilot prints JSON events, with a remark before the review.
        (self.files / "events").write_text("".join(
            json.dumps({"type": "assistant.message", "data": {"content": content}}, separators=(",", ":")) + "\n"
            for content in ("INTERIM-REMARK", review.rstrip("\n"))
        ), encoding="utf-8", newline="\n")
        (self.files / "capture").unlink(missing_ok=True)
        temp_dir = self.files / "temp"
        temp_dir.mkdir(exist_ok=True)
        return subprocess.run(
            [find_bash(), "-c", HARNESS, "harness",
             (self.skills / "local-cross-review" / "scripts" / script).as_posix(), *arguments],
            cwd=cwd or self.root, check=False, capture_output=True, text=True, encoding="utf-8",
            env={
                **self.environment(), "TMPDIR": temp_dir.as_posix(),
                "FAKE_GH_FILE": (self.files / "gh").as_posix(),
                "FAKE_CAPTURE_FILE": (self.files / "capture").as_posix(),
                "FAKE_REVIEW_FILE": (self.files / "review").as_posix(),
                "FAKE_EVENTS_FILE": (self.files / "events").as_posix(),
                "FAKE_ACTION": action, "FAKE_SETUP": setup, "FAKE_LOG": log, "FAKE_EXIT_CODE": str(exit_code),
            },
        )

    def review(self, *arguments: str, author: str = "claude", **options: object) -> subprocess.CompletedProcess[str]:
        """Run run_review.sh."""
        return self.run("run_review.sh", "--author", author, *arguments, **options)

    def status(self, *arguments: str) -> dict[str, str]:
        """Run review_status.sh and return its lines as a mapping."""
        result = self.run("review_status.sh", *arguments)
        assert result.returncode == 0, result.stderr
        return dict(line.split(": ", 1) for line in result.stdout.splitlines())

    def prompt(self) -> str:
        """Return the arguments and the prompt of the last reviewer, or "" when none ran."""
        path = self.files / "capture"
        return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.fixture
def repo(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Repo:
    """Return a repository, with copies of the skills in a temporary HOME."""
    home = tmp_path_factory.mktemp("home")
    for name in ("local-cross-review", "run-reviewer"):
        target = home / ".agents" / "skills" / name
        shutil.copytree(SKILLS_DIR / name / "scripts", target / "scripts")
        shutil.copy2(SKILLS_DIR / name / "config.conf", target / "config.conf")
    return Repo(tmp_path, home)


NEXT_STEPS = {
    "not-started": (
        "No review was saved, and none is counted. If the error shows your own slip (your own changes or the previous "
        "review file left uncommitted, a wrong option or path, or --extra-review left out for an extra review the user "
        "already approved), correct it and run the script again without asking. Otherwise, or when the same failure "
        "comes back, tell the user and do not run the script again. Changing the settings, or committing or discarding "
        "changes that are not yours, is never a correction."
    ),
    "other": "Tell the user, and do not run the script again.",
}


def failure(kind: str) -> str:
    """Return the whole stdout of a run_review.sh run that failed with that kind."""
    return f"review-failure: {kind}\nreview-next: {NEXT_STEPS[kind]}\n"


FIRST = "docs/reviews/feature/a/review-1.md"
SECOND = "docs/reviews/feature/a/review-2.md"


@pytest.mark.parametrize(
    ("author", "header"),
    [("claude", "reviewer: codex\nmodel: gpt-6.2-sol\neffort: high\n"),
     ("codex", "reviewer: claude\nmodel: opus\neffort: medium\n"),
     ("copilot", "reviewer: copilot\nmodel: default\neffort: default\n")],
)
def test_first_review_is_saved(repo: Repo, author: str, header: str) -> None:
    """The review is saved in the documented format; neither gh nor a commit is involved."""
    head = repo.git("rev-parse", "HEAD")
    result = repo.review(author=author)

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"review-saved: {FIRST}\nreview-count: 1/3\n{FINDINGS}\n"
    assert (repo.root / FIRST).read_text(encoding="utf-8") == (
        f"---\n{header}base: main\nreviewed_commit: {head}\nmust: 1\noptional: 2\n---\n\n"
        f"# Review 1: feature/a\n\n{REVIEW}\n## Replies\n"
    )
    assert repo.git("rev-parse", "HEAD") == head
    assert repo.git("status", "--porcelain", "--untracked-files=all") == f"?? {FIRST}"
    assert not (repo.files / "gh").exists()
    assert "warning:" not in result.stderr
    assert list((repo.files / "temp").iterdir()) == []


def test_fix_reply_and_rereview(repo: Repo) -> None:
    """Review, fix with a reply, and re-review: the second one covers only the fix and sees the reply."""
    reviewed = repo.git("rev-parse", "HEAD")
    merge_base = repo.git("rev-parse", "main")
    assert repo.review().returncode == 0
    assert f"git diff {merge_base}..{reviewed} -- . ':(exclude)docs/reviews'" in repo.prompt()
    assert "Change one" in repo.prompt()

    review_file = repo.root / FIRST
    review_file.write_text(
        review_file.read_text(encoding="utf-8") + "\n---\nmust: 99\nFIXED-REPLY\n", encoding="utf-8", newline="\n")
    fixed = repo.commit("app.txt", "two\n", "Fix two")
    assert repo.status()["review-unreviewed-changes"] == "yes"

    result = repo.review(review="No findings.\n\nreview-findings: must=0 optional=0\n")
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"review-saved: {SECOND}\nreview-count: 2/3\nreview-findings: must=0 optional=0\n"
    prompt = repo.prompt()
    assert "Re-review the branch feature/a" in prompt
    assert f"git diff {reviewed}..{fixed} -- . ':(exclude)docs/reviews'" in prompt
    assert f'<previous-review path="{FIRST}">' in prompt and "FIXED-REPLY" in prompt
    assert "Fix two" in prompt and "Change one" not in prompt
    stat = prompt.split("<diff range=", 1)[1]
    assert "app.txt" in stat and "docs/reviews" not in stat
    assert "whole branch again" not in prompt
    assert_classification(prompt)


def test_commit_list_omits_record_only_commits(repo: Repo) -> None:
    """A commit of review files alone is not listed; one that also changes code is."""
    assert repo.review().returncode == 0
    repo.commit_all("Record alone")
    repo.write(FIRST, (repo.root / FIRST).read_text(encoding="utf-8") + "\nreply\n")
    repo.commit("app.txt", "two\n", "Fix with the reply")
    assert repo.review().returncode == 0
    commits = repo.prompt().split("<branch name=", 1)[1].split("</branch>", 1)[0]
    assert "Fix with the reply" in commits
    assert "Record alone" not in commits


def test_commit_list_holds_thousands_of_commits(repo: Repo) -> None:
    """The list does not depend on the limit of a command-line argument."""
    count = 4000
    stream = ["reset refs/heads/feature/a\nfrom refs/heads/feature/a^0\n"]
    for number in range(count):
        content = f"{number}\n"
        stream.append(
            f"commit refs/heads/feature/a\ncommitter t <t@example.com> {1700000000 + number} +0000\n"
            f"data <<EOT\nBulk {number}\nEOT\nM 100644 inline bulk.txt\ndata {len(content)}\n{content}\n"
        )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repo.root, env=repo.environment(), check=True,
                   input="".join(stream).encode("utf-8"))
    repo.git("reset", "-q", "--hard")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    subjects = re.findall(r"^[0-9a-f]+ (Bulk \d+|Change one)$", repo.prompt(), re.M)
    assert subjects == ["Change one", *(f"Bulk {number}" for number in range(count))]


def test_commit_list_holds_commits_of_merged_side_branches(repo: Repo) -> None:
    """Merges are not listed; the commits they bring in are, except commits of review files alone."""
    assert repo.review().returncode == 0
    repo.commit_all("Record alone")
    for branch, name in (("notes", "docs/reviews/note.md"), ("code", "code.txt")):
        repo.git("switch", "-q", "-c", branch, "main")
        repo.commit(name, "x\n", f"Commit on {branch}")
        repo.git("switch", "-q", "feature/a")
        repo.git("merge", "-q", "--no-ff", "-m", f"Merge {branch}", branch)
    repo.commit("app.txt", "two\n", "Fix two")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    commits = repo.prompt().split("<branch name=", 1)[1].split("</branch>", 1)[0]
    subjects = [line.split(" ", 1)[1] for line in commits.splitlines()[1:] if line.strip()]
    assert subjects == ["Commit on code", "Fix two"]


def test_failure_to_list_commits_stops_the_review(repo: Repo) -> None:
    """A git failure is not taken for an empty list."""
    result = repo.review(setup='git() { [ "$1" != log ] || return 128; command git "$@"; }; export -f git')
    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert "error: git log failed for " in result.stderr
    assert repo.prompt() == ""


def test_committing_the_record_needs_no_rereview(repo: Repo) -> None:
    """A commit of review files alone leaves nothing to review."""
    head = repo.git("rev-parse", "HEAD")
    assert repo.status() == {
        "review-count": "0/3", "review-latest": "none", "review-latest-commit": "none",
        "review-latest-findings": "none", "review-unreviewed-changes": "yes",
    }
    assert repo.review().returncode == 0
    expected = {
        "review-count": "1/3", "review-latest": FIRST, "review-latest-commit": head,
        "review-latest-findings": "must=1 optional=2", "review-unreviewed-changes": "no",
    }
    assert repo.status() == expected
    repo.commit_all("Record the review")
    assert repo.status() == expected

    result = repo.review()
    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert f"no changes after the previous review ({head})" in result.stderr
    assert repo.prompt() == ""


def test_reused_branch_name_starts_a_new_cycle(repo: Repo) -> None:
    """Reviews merged with an earlier branch of the same name are kept, not counted, and not overwritten."""
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    old = (repo.root / FIRST).read_text(encoding="utf-8")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge", "feature/a")
    repo.git("branch", "-q", "-d", "feature/a")
    repo.git("switch", "-q", "-c", "feature/a")
    repo.commit("app.txt", "again\n", "Change again")

    assert repo.status()["review-count"] == "0/3"
    result = repo.review()
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"review-saved: {SECOND}\nreview-count: 1/3\n")
    assert "Re-review" not in repo.prompt()
    assert (repo.root / FIRST).read_text(encoding="utf-8") == old


def test_number_of_a_deleted_earlier_review_is_not_reused(repo: Repo) -> None:
    """A new review never takes the path of one that the merge base has, or it would not be counted."""
    repo.git("switch", "-q", "main")
    repo.commit(SECOND, "old\n", "Old record")
    repo.git("switch", "-q", "feature/a")
    repo.git("merge", "-q", "-m", "Sync with main", "main")
    repo.git("rm", "-q", SECOND)
    repo.git("commit", "-q", "-m", "Drop the old record")
    result = repo.review()
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("review-saved: docs/reviews/feature/a/review-3.md\nreview-count: 1/3\n")
    assert repo.status()["review-count"] == "1/3"


def test_branch_and_tag_of_the_same_name(repo: Repo) -> None:
    """A tag named like the branch does not change the directory of the reviews."""
    repo.git("tag", "feature/a")
    assert f"review-saved: {FIRST}\n" in repo.review().stdout


def test_latest_review_has_the_highest_number(repo: Repo) -> None:
    """Numbers are compared as numbers: 10 comes after 9."""
    assert repo.review().returncode == 0
    text = (repo.root / FIRST).read_text(encoding="utf-8")
    for number in (9, 10):
        repo.write(f"docs/reviews/feature/a/review-{number}.md", text)
    status = repo.status()
    assert (status["review-count"], status["review-latest"]) == ("3/3", "docs/reviews/feature/a/review-10.md")


@pytest.mark.parametrize("sync", ["merge", "rebase", "none"])
def test_range_of_the_rereview(repo: Repo, sync: str) -> None:
    """The whole branch is reviewed again after taking in the base, else only what follows the previous review."""
    reviewed = repo.git("rev-parse", "HEAD")
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("other.txt", "x\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    if sync == "merge":
        # An edit made in the merge itself, in a file the base did not change.
        repo.git("merge", "-q", "--no-commit", "--no-ff", "main")
        repo.write("merged.txt", "edited while merging\n")
        repo.commit_all("Sync with main")
    elif sync == "rebase":
        repo.git("rebase", "-q", "main")
    repo.commit("extra.txt", "x\n", "Add extra")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    assert "review-count: 2/3\n" in result.stdout
    prompt = repo.prompt()
    start = reviewed if sync == "none" else repo.git("rev-parse", "main")
    assert f"git diff {start}..{repo.git('rev-parse', 'HEAD')} -- . ':(exclude)docs/reviews'" in prompt
    assert ("whole branch again" in prompt) == (sync != "none")
    assert "previous must findings have been resolved" in prompt and f'<previous-review path="{FIRST}">' in prompt
    assert "Add extra" in prompt and "Unrelated on main" not in prompt and "Sync with main" not in prompt
    stat = prompt.split("<diff range=", 1)[1]
    assert "extra.txt" in stat and "other.txt" not in stat
    assert ("merged.txt" in stat) == (sync == "merge")


def test_limit_and_extra_review(repo: Repo) -> None:
    """The limit stops a review; --extra-review runs only at the limit."""
    repo.configure("local-cross-review", "MAX_REVIEWS=1\n")
    result = repo.review("--extra-review")
    assert result.returncode == 1
    assert "has 0 of 1 reviews" in result.stderr

    assert repo.review().returncode == 0
    repo.commit("app.txt", "two\n", "Fix two")
    result = repo.review()
    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert "already has 1 reviews; the maximum is 1" in result.stderr
    assert repo.prompt() == ""
    result = repo.review("--extra-review")
    assert result.returncode == 0, result.stderr
    assert "review-count: 2/1\n" in result.stdout

    # The user can approve another one: each use of the option runs one review.
    repo.commit("app.txt", "three\n", "Fix three")
    assert "the maximum is 1" in repo.review().stderr
    assert "review-count: 3/1\n" in repo.review("--extra-review").stdout


def assert_classification(prompt: str) -> None:
    """Check that the prompt limits must findings to real harm in normal use, without the old broad definition."""
    for text in ("State both, the situation and the harm, in the finding",
                 "These are [must] even when they are rare or need crafted input",
                 "a security or permission check lets through what it must stop", "data is lost or leaked",
                 "if nothing shows it, the finding is [optional]"):
        assert text in prompt
    assert "bugs or incorrect behavior" not in prompt


def assert_conditional_rules(prompt: str, *, rereview: bool, issue: bool) -> None:
    """Check that the prompt has the re-review rules only on a re-review and the `Out of scope` rules only with an Issue."""
    exception = (" when this change itself newly introduces a security or data loss problem, "
                 "raise it even if `Out of scope` excludes it.")
    for text, expected in (
        ("Judge a problem in a fix by the same rules, also when the fix answers an earlier [must].", rereview),
        (" On re-review, count only unresolved must findings from the previous review and new findings in this diff; "
         "do not repeat previous optional suggestions that were not adopted.", rereview),
        (" Do not raise a finding about a point that the `Out of scope` section of the given Issue excludes.", issue),
        (" On re-review, count a must finding of the previous review as resolved when the current `Out of scope` "
         f"section excludes it. Exception to both:{exception}", rereview and issue),
        ("Exception to both:", rereview and issue),
        (f"excludes. Exception:{exception}", issue and not rereview),
        ("Exception:", issue and not rereview),
    ):
        assert (text in prompt) == expected, text
    assert ("On re-review" in prompt) == rereview
    assert ("Out of scope" in prompt) == issue


@pytest.mark.parametrize("issue", [False, True])
def test_prompt_has_only_the_rules_that_apply(repo: Repo, issue: bool) -> None:
    """The first review and the re-review get the rules for their own case."""
    (repo.files / "one.md").write_text("ISSUE-ONE", encoding="utf-8")
    arguments = ("--issue", "../one.md") if issue else ()
    assert repo.review(*arguments).returncode == 0
    assert_conditional_rules(repo.prompt(), rereview=False, issue=issue)

    repo.commit("app.txt", "two\n", "Fix two")
    assert repo.review(*arguments).returncode == 0
    assert_conditional_rules(repo.prompt(), rereview=True, issue=issue)


def test_prompt_contents(repo: Repo) -> None:
    """The prompt has the rules, every issue file, and the extra instructions, and the reviewer runs at the root."""
    (repo.files / "one.md").write_text("ISSUE-ONE", encoding="utf-8")
    (repo.files / "two.md").write_text("ISSUE-TWO", encoding="utf-8")
    subdirectory = repo.root / "sub"
    subdirectory.mkdir()
    result = repo.review("--issue", "../../one.md", "--issue", "../../two.md", "--", "focus", "on", "tests",
                         cwd=subdirectory)

    assert result.returncode == 0, result.stderr
    prompt = repo.prompt()
    assert '<issue path="../../one.md">\nISSUE-ONE\n</issue>\n<issue path="../../two.md">\nISSUE-TWO\n</issue>' in prompt
    assert prompt.rstrip().endswith("Additional instructions: focus on tests")
    assert re.search(r"^cwd: \S*/repo$", prompt, re.M)
    for text in ("Write the review in Japanese.", "`path:line`", "[must]", "[optional]",
                 "Do not change, create, or delete any file", "do not commit",
                 "Do not run the repository's test suite", "Your final message is saved as the review"):
        assert text in prompt
    assert_classification(prompt)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [((), "network_access=false"), (("--network-access", "true"), "network_access=true")],
)
def test_codex_network_access(repo: Repo, arguments: tuple[str, ...], expected: str) -> None:
    """Codex runs without network unless the caller asks for it."""
    assert repo.review(*arguments).returncode == 0
    assert expected in repo.prompt().splitlines()[0]


def test_launch_options_are_passed_on(repo: Repo) -> None:
    """--reviewer, --model, and --effort reach the reviewer and the frontmatter."""
    result = repo.review("--reviewer", "claude", "--model", "m", "--effort", "low")
    assert result.returncode == 0, result.stderr
    assert repo.prompt().startswith("args: -p --model m --effort low ")
    assert "reviewer: claude\nmodel: m\neffort: low\n" in (repo.root / FIRST).read_text(encoding="utf-8")


SKILL_MODEL_CONFIG = "CODEX_MODEL=skill-codex\nCODEX_EFFORT=minimal\nCLAUDE_MODEL=skill-claude\nCLAUDE_EFFORT=max\n"


def count_launch_checks(repo: Repo) -> Path:
    """Wrap the copied run_reviewer.sh to record each --check call, and return the record file."""
    scripts = repo.skills / "run-reviewer" / "scripts"
    (scripts / "run_reviewer.sh").rename(scripts / "real_run_reviewer.sh")
    record = repo.files / "checks"
    (scripts / "run_reviewer.sh").write_text(
        f'[[ " $* " == *" --check "* ]] && echo check >>"{record.as_posix()}"\n'
        'exec bash "$(dirname -- "${BASH_SOURCE[0]}")/real_run_reviewer.sh" "$@"\n',
        encoding="utf-8", newline="\n",
    )
    return record


def test_inherited_model_and_effort_keep_run_reviewer_settings(repo: Repo) -> None:
    """With `inherit`, run-reviewer's settings apply and the launch is checked once."""
    record = count_launch_checks(repo)
    repo.configure("run-reviewer", "CLAUDE_MODEL=rr-model\nCLAUDE_EFFORT=high\n")
    result = repo.review("--reviewer", "claude")
    assert result.returncode == 0, result.stderr
    assert repo.prompt().startswith("args: -p --model rr-model --effort high ")
    assert "reviewer: claude\nmodel: rr-model\neffort: high\n" in (repo.root / FIRST).read_text(encoding="utf-8")
    assert record.read_text(encoding="utf-8") == "check\n"


@pytest.mark.parametrize(
    ("reviewer", "args", "header", "other"),
    [("claude", "args: -p --model skill-claude --effort max ", "model: skill-claude\neffort: max\n", "skill-codex"),
     ("codex", "--model skill-codex -c model_reasoning_effort=minimal ", "model: skill-codex\neffort: minimal\n",
      "skill-claude")],
)
def test_skill_config_sets_model_and_effort_by_reviewer(
    repo: Repo, reviewer: str, args: str, header: str, other: str
) -> None:
    """The running reviewer's keys of this skill win over run-reviewer's settings; the other reviewer's do not apply."""
    repo.configure("local-cross-review", SKILL_MODEL_CONFIG)
    repo.configure("run-reviewer", "CLAUDE_MODEL=rr-model\nCLAUDE_EFFORT=high\nCODEX_EFFORT=low\n")
    result = repo.review("--reviewer", reviewer)
    assert result.returncode == 0, result.stderr
    first_line = repo.prompt().splitlines()[0]
    assert args in first_line + " "
    assert other not in first_line
    assert f"reviewer: {reviewer}\n{header}" in (repo.root / FIRST).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("arguments", "model", "effort"),
    [(("--model", "cli-model"), "cli-model", "max"), (("--effort", "low"), "skill-claude", "low")],
)
def test_cli_option_overrides_skill_config(repo: Repo, arguments: tuple[str, ...], model: str, effort: str) -> None:
    """A command-line --model or --effort wins over this skill's key; the other still comes from this skill."""
    repo.configure("local-cross-review", SKILL_MODEL_CONFIG)
    result = repo.review("--reviewer", "claude", *arguments)
    assert result.returncode == 0, result.stderr
    assert repo.prompt().startswith(f"args: -p --model {model} --effort {effort} ")
    assert f"reviewer: claude\nmodel: {model}\neffort: {effort}\n" in (repo.root / FIRST).read_text(encoding="utf-8")


def test_configured_model_is_not_taken_for_an_option(repo: Repo) -> None:
    """A model value that looks like `--effort` does not stop this skill's effort from being passed."""
    repo.configure("local-cross-review", "CLAUDE_MODEL=--effort\nCLAUDE_EFFORT=max\n")
    result = repo.review("--reviewer", "claude")
    assert result.returncode == 0, result.stderr
    assert repo.prompt().startswith("args: -p --model --effort --effort max ")


# Checks before the launch


def make_dirty(repo: Repo) -> None:
    """Leave an untracked file."""
    repo.write("new file.txt", "x")


def detach(repo: Repo) -> None:
    """Detach HEAD."""
    repo.git("switch", "-q", "--detach")


def switch_to_main(repo: Repo) -> None:
    """Check out the base branch."""
    repo.git("switch", "-q", "main")


def ignore_reviews(repo: Repo) -> None:
    """Make git ignore the review directory."""
    repo.commit(".gitignore", "docs/\n", "ignore")


def only_review_changes(repo: Repo) -> None:
    """Branch off main with changes under the review directory only."""
    repo.git("switch", "-q", "main")
    repo.git("switch", "-q", "-c", "records")
    repo.commit("docs/reviews/note.md", "x\n", "note")


def rename_main(repo: Repo) -> None:
    """Remove the configured base branch."""
    repo.git("branch", "-m", "main", "trunk")


def remove_run_reviewer(repo: Repo) -> None:
    """Uninstall the run-reviewer skill."""
    shutil.rmtree(repo.skills / "run-reviewer")


def remove_diagnose_log(repo: Repo) -> None:
    """Break the run-reviewer installation."""
    (repo.skills / "run-reviewer" / "scripts" / "diagnose_log.sh").unlink()


@pytest.mark.parametrize(
    ("prepare", "error"),
    [
        (make_dirty, "uncommitted changes"),
        (detach, "HEAD is detached"),
        (switch_to_main, "the current branch is the base branch: main"),
        (ignore_reviews, f"the review file would be ignored by git: {FIRST}"),
        (only_review_changes, "records has no changes to review against main"),
        (rename_main, "no local base branch: main"),
        (remove_run_reviewer, "run-reviewer skill not found: "),
        (remove_diagnose_log, "run-reviewer skill not found: "),
    ],
)
def test_checks_before_the_launch(repo: Repo, prepare: Callable[[Repo], None], error: str) -> None:
    """Each failed check exits 1 without launching the reviewer."""
    prepare(repo)
    result = repo.review()

    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert f"error: {error}" in result.stderr
    assert repo.prompt() == ""


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (("--issue", "missing.md"), "cannot read the issue file: missing.md"),
        (("--issue",), "--issue requires a value"),
        (("--base", "none"), "no local base branch: none"),
        (("--base", "main~0"), "no local base branch: main~0"),
        (("--check",), "unknown option: --check"),
        (("--bogus",), "unknown option: --bogus"),
        (("--permission-mode", "plan"), "--permission-mode is not supported by the codex reviewer"),
    ],
)
def test_invalid_arguments(repo: Repo, arguments: tuple[str, ...], error: str) -> None:
    """Invalid arguments exit 1 without launching the reviewer."""
    result = repo.review(*arguments)
    assert (result.returncode, result.stdout, result.stderr) == (
        1, failure("not-started"), f"error: {error}\n")
    assert repo.prompt() == ""


def test_author_is_required(repo: Repo) -> None:
    """The author is never guessed."""
    result = repo.run("run_review.sh")
    assert (result.returncode, result.stderr) == (1, "error: --author is required\n")


# Results of the reviewer


@pytest.mark.parametrize(
    "review", ["No count line\n", f"{FINDINGS}\nclosing remark\n", "review-findings: must=x optional=0\n"]
)
def test_invalid_last_line_saves_nothing(repo: Repo, review: str) -> None:
    """Without a valid count line at the end, no file is written."""
    result = repo.review(review=review)
    assert (result.returncode, result.stdout) == (1, failure("other"))
    assert 'error: review must end with "review-findings: must=<n> optional=<n>"' in result.stderr
    assert repo.status()["review-count"] == "0/3"


def test_last_line_tolerates_blank_lines_and_crlf(repo: Repo) -> None:
    """Blank lines around the review and CRLF do not matter."""
    result = repo.review(review=f"\n\nText\r\n\r\n{FINDINGS}\r\n\r\n\n")
    assert result.returncode == 0, result.stderr
    saved = (repo.root / FIRST).read_bytes().decode("utf-8")
    assert f"# Review 1: feature/a\n\nText\n\n{FINDINGS}\n\n## Replies\n" in saved


QUOTA_LOG = '{"type":"turn.failed","error":{"message":"You hit your usage limit, try again at 10:10 AM."}}'


@pytest.mark.parametrize(("review", "exit_code"), [(REVIEW, 1), ("cut off\n", 0)])
def test_usage_limit(repo: Repo, review: str, exit_code: int) -> None:
    """A usage-limit stop exits 75 whether or not the CLI reports failure, and counts as no review."""
    result = repo.review(review=review, exit_code=exit_code, log=QUOTA_LOG)
    assert result.returncode == 75
    assert result.stdout.startswith("reviewer-quota-exhausted: codex\nreviewer-quota-detected-at: ")
    assert result.stdout.endswith("reviewer-quota-reset: try again at 10:10 AM\n")
    assert "review-failure:" not in result.stdout
    assert repo.status()["review-count"] == "0/3"


@pytest.mark.parametrize("exit_code", [3, 124, 130, 143])
def test_failed_reviewer_keeps_its_status(repo: Repo, exit_code: int) -> None:
    """The reviewer's exit status is returned, even one that looks like a timeout or a signal, and nothing is saved."""
    result = repo.review(exit_code=exit_code)
    assert (result.returncode, result.stdout) == (exit_code, failure("other"))
    assert f"exited with status {exit_code}" in result.stderr
    assert not (repo.root / "docs").exists()


TERMINATE_HARNESS = HARNESS.rsplit('bash "$@"', 1)[0] + r"""
long_reviewer() {
    # A child process of the reviewer, as its tool calls are.
    (while :; do date +%s%N >"$FAKE_CAPTURE_FILE"; sleep 0.2; done) &
    wait
}
codex() { long_reviewer; }
export -f long_reviewer codex

bash "$@" >"$TMPDIR/../script-stdout" \
    2> >(cat >"$TMPDIR/../script-stderr"; : >"$TMPDIR/../pipe-closed") &
script_pid=$!
for _ in $(seq 150); do
    [ -s "$FAKE_CAPTURE_FILE" ] && break
    sleep 0.2
done
[ -s "$FAKE_CAPTURE_FILE" ] || { cat "$TMPDIR/../script-stderr"; echo "reviewer not started"; exit 99; }
kill -TERM "$script_pid"
wait "$script_pid"
echo "status: $?"
# Well below the `sleep 20` of the fake lookups, whose own end would also close the pipe.
deadline=$((SECONDS + 10))
until [ -f "$TMPDIR/../pipe-closed" ] || [ "$SECONDS" -ge "$deadline" ]; do sleep 0.1; done
before=$(cat "$FAKE_CAPTURE_FILE")
sleep 1.5
[ "$before" = "$(cat "$FAKE_CAPTURE_FILE")" ] && echo "reviewer stopped"
[ -f "$TMPDIR/../pipe-closed" ] && echo "pipe closed"
exit 0
"""


def test_terminating_the_script_stops_the_reviewer(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    """TERM ends the reviewer and its child processes, removes the temp files, and reports no failure kind."""
    monkeypatch.setitem(globals(), "HARNESS", TERMINATE_HARNESS)
    result = repo.review()

    assert result.stdout == "status: 143\nreviewer stopped\npipe closed\n", result.stdout + result.stderr
    assert (repo.files / "script-stdout").read_text(encoding="utf-8") == ""
    assert list((repo.files / "temp").iterdir()) == []


def test_terminating_the_script_before_the_launch_stops_at_once(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TERM during a slow check ends the check too, so the caller's pipe closes; no kind is reported."""
    monkeypatch.setitem(globals(), "HARNESS", TERMINATE_HARNESS)
    result = repo.review(setup=(
        'git() { case "$*" in *" status "*) echo waiting >"$FAKE_CAPTURE_FILE"; sleep 20; '
        'echo finished >"$FAKE_CAPTURE_FILE" ;; *) command git "$@" ;; esac; }; export -f git'
    ))

    assert "status: 143\n" in result.stdout, result.stdout + result.stderr
    assert "pipe closed\n" in result.stdout
    assert repo.prompt() == "waiting\n"
    assert (repo.files / "script-stdout").read_text(encoding="utf-8") == ""
    assert list((repo.files / "temp").iterdir()) == []


@pytest.mark.parametrize("exit_code", [0, 3])
def test_failed_removal_of_files_keeps_the_exit_status(repo: Repo, exit_code: int) -> None:
    """After the review, an `rm` that fails (e.g. a locked file) neither hides a success nor changes a failure."""
    result = repo.review(exit_code=exit_code, setup=(
        'rm() { command rm "$@"; [ "$1" != "-rf" ] || [ ! -f "$FAKE_CAPTURE_FILE" ]; }; export -f rm'
    ))
    expected = f"review-saved: {FIRST}\nreview-count: 1/3\n{FINDINGS}\n" if exit_code == 0 else failure("other")
    assert (result.returncode, result.stdout) == (exit_code, expected), result.stderr


def test_changes_by_the_reviewer_are_warned_about(repo: Repo) -> None:
    """The review is saved, the changed paths are named, and nothing is reverted."""
    head = repo.git("rev-parse", "HEAD")
    result = repo.review(action="echo x >committed.txt; git add -A; git commit -q -m sneaky; echo y >left.txt")

    assert result.returncode == 0, result.stderr
    assert re.search(rf"^warning: the reviewer moved HEAD from {head} to \S+; changed paths:\ncommitted\.txt$",
                     result.stderr, re.M)
    assert "warning: the reviewer left changes in the working tree:\n?? left.txt\n" in result.stderr
    assert (repo.root / "left.txt").exists()
    assert f"reviewed_commit: {head}\n" in (repo.root / FIRST).read_text(encoding="utf-8")


def test_file_created_by_the_reviewer_is_not_overwritten(repo: Repo) -> None:
    """A file already at the path of the review stays as it is, and the review text goes to stderr."""
    result = repo.review(action=f"mkdir -p docs/reviews/feature/a; echo mine >{FIRST}")
    assert (result.returncode, result.stdout) == (1, failure("other"))
    assert f"error: the review file already exists: {FIRST}" in result.stderr
    assert "`app.txt:1` is wrong." in result.stderr and FINDINGS in result.stderr
    assert (repo.root / FIRST).read_text(encoding="utf-8") == "mine\n"
    assert not (repo.root / SECOND).exists()


def test_review_is_saved_when_git_stops_working(repo: Repo) -> None:
    """Even when the reviewer moved the repository's .git away, the review is saved with warnings."""
    result = repo.review(action="mv .git ../moved")
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"review-saved: {FIRST}\nreview-count: 1/3\n{FINDINGS}\n"
    assert "`app.txt:1` is wrong." in (repo.root / FIRST).read_text(encoding="utf-8")
    assert "warning: the reviewer moved HEAD" in result.stderr


def test_unwritable_directory_keeps_the_review_text(repo: Repo) -> None:
    """When the directory cannot be created, the review text goes to stderr."""
    result = repo.review(action="echo x >docs")
    assert (result.returncode, result.stdout) == (1, failure("other"))
    assert "error: cannot create the directory: docs/reviews/feature/a" in result.stderr
    assert "`app.txt:1` is wrong." in result.stderr


# Review files and settings


def test_crlf_review_file_is_read(repo: Repo) -> None:
    """A review file checked out with CRLF line endings is read the same."""
    assert repo.review().returncode == 0
    path = repo.root / FIRST
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert repo.status()["review-latest-findings"] == "must=1 optional=2"


@pytest.mark.parametrize("extra", ["", "# Reviewer metadata", "note: x"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_extra_line_in_the_frontmatter_is_read(repo: Repo, newline: str, extra: str) -> None:
    """A blank line, a comment, or another field between the fields does not hide the review."""
    assert repo.review().returncode == 0
    path = repo.root / FIRST
    text = path.read_text(encoding="utf-8").replace("reviewer: codex\n", f"reviewer: codex\n{extra}\n")
    path.write_text(text, encoding="utf-8", newline=newline)
    status = repo.status()
    assert (status["review-count"], status["review-latest-findings"]) == ("1/3", "must=1 optional=2")


INVALID = "invalid frontmatter in the review file"


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [("must: 1\n", "must: many\n", INVALID),
     ("optional: 2\n", "", INVALID),
     ("must: 1\n", "must: many\nmust: 1\n", INVALID),
     ("must: 1\n", "must:1\n", INVALID),
     ("must: 1\n", "metadata:\n  must: 1\n", INVALID),
     ("must: 1\n", "must:\nmust: 1\n", INVALID),
     ("must: 1\n", "must:1\nmust: 1\n", INVALID),
     ("reviewed_commit: ", "reviewed_commit: x", INVALID),
     ("reviewed_commit: ", "commit: ", INVALID),
     ("---\n", "", INVALID),
     ("---\n", "--\n", INVALID),
     ("---\n", "\n---\n", INVALID),
     ("\n---\n", "\n", INVALID),
     (None, "0" * 40, "no longer exists")],
)
def test_unusable_review_file_is_reported(repo: Repo, old: str | None, new: str, error: str) -> None:
    """A broken frontmatter or a vanished commit stops the scripts instead of miscounting."""
    assert repo.review().returncode == 0
    path = repo.root / FIRST
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(old or repo.git("rev-parse", "HEAD"), new, 1), encoding="utf-8", newline="\n")
    broken = path.read_bytes()
    result = repo.run("review_status.sh")
    assert (result.returncode, result.stdout) == (1, "")
    assert error in result.stderr and FIRST in result.stderr

    repo.commit("app.txt", "two\n", "Fix two")
    result = repo.review()
    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert error in result.stderr and FIRST in result.stderr
    assert repo.prompt() == ""
    assert path.read_bytes() == broken


@pytest.mark.parametrize("text", ["", "mine\n", "---\ntitle: note\n---\n\nText\n"])
def test_unrelated_file_with_the_name_of_a_review_is_reported(repo: Repo, text: str) -> None:
    """The name alone makes a file a review, even when a valid review has a higher number."""
    assert repo.review().returncode == 0
    (repo.root / FIRST).rename(repo.root / SECOND)
    repo.write(FIRST, text)
    result = repo.run("review_status.sh")
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == f"error: {INVALID}: {FIRST}\n"


def test_directory_with_the_name_of_a_review_is_reported(repo: Repo) -> None:
    """Something that is no file is not passed over either."""
    (repo.root / FIRST).mkdir(parents=True)
    result = repo.run("review_status.sh")
    assert (result.returncode, result.stderr) == (1, f"error: cannot read the review file: {FIRST}\n")


def test_line_feed_in_a_name_makes_no_review(repo: Repo) -> None:
    """A committed name with a line feed is one name, not several."""
    blob = repo.git("rev-parse", "HEAD:app.txt")
    tree = f"100644 blob {blob}\tnotes\nreview-99.md\0".encode()
    for name in ("a", "feature", "reviews", "docs"):
        created = subprocess.run(["git", "mktree", "-z"], cwd=repo.root, env=repo.environment(), check=True,
                                 input=tree, capture_output=True).stdout.decode().strip()
        tree = f"040000 tree {created}\t{name}\0".encode()
    root = subprocess.run(["git", "mktree", "-z"], cwd=repo.root, env=repo.environment(), check=True,
                          input=tree + f"100644 blob {blob}\tapp.txt\0".encode(),
                          capture_output=True).stdout.decode().strip()
    # Only the commit has the name: not every file system allows it.
    commit = repo.git("commit-tree", root, "-p", "HEAD", "-m", "Odd name")
    repo.git("update-ref", "refs/heads/feature/a", commit)
    assert repo.status()["review-count"] == "0/3"


def link(path: Path, target: Path) -> None:
    """Create a symbolic link, or skip the test where that is not allowed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symbolic links are not allowed here")


def test_linked_review_file_is_reported(repo: Repo) -> None:
    """A link is not followed, even to a file that reads as a review."""
    assert repo.review().returncode == 0
    outside = repo.files / "outside.md"
    (repo.root / FIRST).rename(outside)
    link(repo.root / FIRST, outside)
    result = repo.run("review_status.sh")
    assert (result.returncode, result.stderr) == (1, f"error: cannot read the review file: {FIRST}\n")


def test_linked_directory_is_refused(repo: Repo) -> None:
    """Nothing is written through a link, whether it is there before the launch or appears during the review."""
    outside = repo.files / "outside"
    outside.mkdir()
    link(repo.files / "probe", outside)
    error = "error: the review directory goes through a symbolic link or git's own directory: docs/reviews/feature/a"
    result = repo.review(action=f"MSYS=winsymlinks:nativestrict ln -s '{outside.as_posix()}' docs")
    assert (result.returncode, result.stdout) == (1, failure("other"))
    assert error in result.stderr and "`app.txt:1` is wrong." in result.stderr
    repo.commit_all("Commit the link")
    result = repo.review()
    assert (result.returncode, result.stdout) == (1, failure("not-started"))
    assert error in result.stderr
    assert repo.prompt() == ""
    assert list(outside.iterdir()) == []


def test_review_left_out_of_the_working_tree_is_reported(repo: Repo) -> None:
    """A sparse checkout without the committed reviews does not reset the count."""
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.commit("app.txt", "two\n", "Fix two")
    repo.git("sparse-checkout", "set", "--no-cone", "/app.txt")
    assert not (repo.root / FIRST).exists() and repo.git("status", "--porcelain") == ""
    for result, stdout in ((repo.run("review_status.sh"), ""), (repo.review(), failure("not-started"))):
        assert (result.returncode, result.stdout) == (1, stdout)
        assert f"error: cannot read the review file: {FIRST}\n" in result.stderr


def test_other_names_are_not_reviews(repo: Repo) -> None:
    """Files with other names are left alone."""
    for name in ("review-01.md", "review-1.txt", "review-a.md", "notes.md"):
        repo.write(f"docs/reviews/feature/a/{name}", "x\n")
    assert repo.status()["review-count"] == "0/3"


def test_settings_change_directory_language_and_base(repo: Repo) -> None:
    """The personal settings apply to both scripts; --base wins over BASE_BRANCH."""
    repo.git("branch", "-m", "main", "trunk")
    repo.configure("local-cross-review", "REVIEW_DIR=notes/review log\nREVIEW_LANGUAGE=English\nBASE_BRANCH=trunk\n")
    result = repo.review()
    assert result.returncode == 0, result.stderr
    assert "review-saved: notes/review log/feature/a/review-1.md\n" in result.stdout
    assert "':(exclude)notes/review log'" in repo.prompt()
    assert "Write the review in English." in repo.prompt()
    assert repo.status()["review-unreviewed-changes"] == "no"
    assert repo.run("review_status.sh", "--base", "main").returncode == 1


@pytest.mark.parametrize(
    "value", ["/abs", "C:/abs", "../out", "docs/../out", ".", "docs/", "a\\b", "a*", "a'b", "[a]"]
)
def test_invalid_review_dir(repo: Repo, value: str) -> None:
    """REVIEW_DIR must be a plain path inside the repository."""
    repo.configure("local-cross-review", f"REVIEW_DIR={value}\n")
    result = repo.run("review_status.sh")
    assert result.returncode == 1
    assert "error: REVIEW_DIR must be a relative path inside the repository" in result.stderr


@pytest.mark.parametrize("value", [".git", "docs/.GIT/x", "git~1"])
def test_directory_of_git_is_refused(repo: Repo, value: str) -> None:
    """Reviews are never written where git cannot track them, whatever the name and git's settings are."""
    repo.git("config", "core.protectNTFS", "false")
    repo.configure("local-cross-review", f"REVIEW_DIR={value}\n")
    for result, stdout in ((repo.review(), failure("not-started")), (repo.run("review_status.sh"), "")):
        assert (result.returncode, result.stdout) == (1, stdout)
        assert result.stderr == f"error: git cannot track files in the review directory: {value}/feature/a\n"
    assert repo.prompt() == ""
    assert list((repo.files / "temp").iterdir()) == []


def test_any_short_name_of_the_git_directory_is_refused(repo: Repo) -> None:
    """On Windows, .git gets another short name when git~1 is taken; git itself does not refuse that one."""
    (repo.root / ".git").rename(repo.files / "moved")
    (repo.root / "git~1").mkdir()
    (repo.files / "moved").rename(repo.root / ".git")
    if not (repo.root / "git~2" / "HEAD").exists():
        pytest.skip("this file system gives no short names")
    repo.configure("local-cross-review", "REVIEW_DIR=git~2\n")
    for result, stdout in ((repo.review(), failure("not-started")), (repo.run("review_status.sh"), "")):
        assert (result.returncode, result.stdout) == (1, stdout)
        assert "or git's own directory: git~2/feature/a\n" in result.stderr
    assert repo.prompt() == ""


@pytest.mark.parametrize(
    ("text", "error"),
    [("UNKNOWN=1\n", "config.local.conf: line 1: unknown key: UNKNOWN"),
     ("MAX_REVIEWS=0\n", "MAX_REVIEWS must be an integer"),
     ("BASE_BRANCH=\n", "config.local.conf: line 1: empty value for BASE_BRANCH"),
     ("CODEX_EFFORT=\n", "config.local.conf: line 1: empty value for CODEX_EFFORT"),
     ("CODEX_SANDBOX=read-only\n", "config.local.conf: line 1: unknown key: CODEX_SANDBOX")],
)
def test_invalid_settings(repo: Repo, text: str, error: str) -> None:
    """Invalid settings stop both scripts before a reviewer runs."""
    repo.configure("local-cross-review", text)
    for result in (repo.review(), repo.run("review_status.sh")):
        assert result.returncode == 1
        assert f"error: {error}" in result.stderr
    assert repo.prompt() == ""


def test_local_config_is_ignored_by_git() -> None:
    """The personal settings file never shows up as a change."""
    result = subprocess.run(["git", "-C", str(SKILL_DIR), "check-ignore", "-q", "config.local.conf"], check=False)
    assert result.returncode == 0


def test_docs_name_the_failure_lines_and_every_kind() -> None:
    """SKILL.md and the options reference explain the output lines and the kinds the script can print."""
    for path in (SKILL_DIR / "SKILL.md", SKILL_DIR / "references" / "options.md"):
        text = path.read_text(encoding="utf-8")
        for name in ("review-failure:", "review-next:", *(f"`{kind}`" for kind in NEXT_STEPS)):
            assert name in text, (path.name, name)
