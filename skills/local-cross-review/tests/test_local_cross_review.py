"""Tests for the local-cross-review scripts, using real git and fake codex/claude commands.

Run with: uv run --no-project --with pytest -m pytest skills/local-cross-review/tests
"""

from __future__ import annotations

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
export -f gh fake_reviewer claude codex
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
            exit_code: int = 0, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        """Run a script of the skill with a fake reviewer returning the review."""
        (self.files / "review").write_text(review, encoding="utf-8", newline="\n")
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
                "FAKE_ACTION": action, "FAKE_LOG": log, "FAKE_EXIT_CODE": str(exit_code),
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


FIRST = "docs/reviews/feature/a/review-1.md"
SECOND = "docs/reviews/feature/a/review-2.md"


@pytest.mark.parametrize(
    ("author", "header"),
    [("claude", "reviewer: codex\nmodel: gpt-6.2-sol\neffort: high\n"),
     ("codex", "reviewer: claude\nmodel: opus\neffort: medium\n")],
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
    assert "belongs to none of the commits" not in prompt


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


def test_commit_list_judges_merges_by_what_they_bring_in(repo: Repo) -> None:
    """A merge of review files alone is not listed; a merge of code is, with its commits."""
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
    assert subjects == ["Commit on code", "Merge code", "Fix two"]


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
    assert result.returncode == 1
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


def test_rereview_after_merging_the_base(repo: Repo) -> None:
    """Commits taken in from the base are not listed, and the prompt rules their changes out."""
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("other.txt", "x\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    repo.git("merge", "-q", "-m", "Sync with main", "main")
    repo.commit("app.txt", "two\n", "Fix two")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    assert "review-count: 2/3\n" in result.stdout
    prompt = repo.prompt()
    assert "a change that belongs to none of the commits listed" in prompt
    assert "the changes made in the merge itself (conflict resolutions and any other edit)" in prompt
    assert "<merge-changes commit=" not in prompt
    assert "Unrelated on main" not in prompt
    assert "Fix two" in prompt


def test_edits_made_in_a_merge_are_shown(repo: Repo) -> None:
    """An edit made while merging the base is shown apart from what the base brought in."""
    repo.commit("config.txt", "feature value\n", "Set the config")
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("config.txt", "base value\n", "Config on main")
    repo.commit("other.txt", "from main\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    # A conflict in config.txt, resolved to exactly the base's side.
    repo.git("merge", "-q", "-s", "ort", "-X", "theirs", "--no-commit", "--no-ff", "main")
    repo.write("app.txt", "base\n")
    repo.commit_all("Sync with main")
    repo.commit("extra.txt", "x\n", "Add extra")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    changes = repo.prompt().split("\n<merge-changes commit=", 1)[1].split("</merge-changes>", 1)[0]
    assert "-one\n+base\n" in changes, "an edit that equals one parent"
    assert "config.txt" in changes
    assert "other.txt" not in changes and "docs/reviews" not in changes


def test_merge_that_drops_the_base_changes_is_shown(repo: Repo) -> None:
    """A merge that keeps only the branch's side is shown, though it changes no file of the branch."""
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("other.txt", "from main\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    repo.git("merge", "-q", "-s", "ours", "-m", "Sync with main", "main")
    repo.commit("extra.txt", "x\n", "Add extra")

    result = repo.review()
    assert result.returncode == 0, result.stderr
    prompt = repo.prompt()
    assert "and is in none of its merge-changes tags, is out of scope" in prompt
    changes = prompt.split("\n<merge-changes commit=", 1)[1].split("</merge-changes>", 1)[0]
    assert "-from main\n" in changes


def test_merge_of_three_parents_is_marked_unknown(repo: Repo) -> None:
    """Edits made in a merge git cannot redo stay in scope, though git show prints none of them."""
    repo.git("switch", "-q", "-c", "side")
    repo.commit("side.txt", "side\n", "Add side")
    repo.git("switch", "-q", "feature/a")
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("other.txt", "from main\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    repo.commit("own.txt", "own\n", "Add own")
    repo.git("merge", "-q", "--no-commit", "--no-ff", "main", "side")
    repo.write("app.txt", "base\n")
    repo.commit_all("Sync with main and side")
    merge = repo.git("rev-parse", "HEAD")
    assert len(repo.git("rev-list", "--parents", "-n", "1", merge).split()) == 4
    assert repo.git("show", "--cc", "--format=", merge) == ""

    result = repo.review()
    assert result.returncode == 0, result.stderr
    prompt = repo.prompt()
    short = repo.git("rev-parse", "--short", merge)
    assert f'<merge-changes commit="{short}" unknown="more than two parents">' in prompt
    assert "For a tag marked unknown, find them yourself" in prompt


def test_rebased_branch_uses_the_previous_commit(repo: Repo) -> None:
    """A reviewed commit that a rebase replaced still bounds the re-review while git has it."""
    reviewed = repo.git("rev-parse", "HEAD")
    assert repo.review().returncode == 0
    repo.commit_all("Record the review")
    repo.git("switch", "-q", "main")
    repo.commit("other.txt", "x\n", "Unrelated on main")
    repo.git("switch", "-q", "feature/a")
    repo.git("rebase", "-q", "main")

    assert repo.review().returncode == 0
    assert f"git diff {reviewed}.." in repo.prompt()


def test_limit_and_extra_review(repo: Repo) -> None:
    """The limit stops a review; --extra-review runs only at the limit."""
    repo.configure("local-cross-review", "MAX_REVIEWS=1\n")
    result = repo.review("--extra-review")
    assert result.returncode == 1
    assert "has 0 of 1 reviews" in result.stderr

    assert repo.review().returncode == 0
    repo.commit("app.txt", "two\n", "Fix two")
    result = repo.review()
    assert result.returncode == 1
    assert "already has 1 reviews; the maximum is 1" in result.stderr
    assert repo.prompt() == ""
    result = repo.review("--extra-review")
    assert result.returncode == 0, result.stderr
    assert "review-count: 2/1\n" in result.stdout

    # The user can approve another one: each use of the option runs one review.
    repo.commit("app.txt", "three\n", "Fix three")
    assert "the maximum is 1" in repo.review().stderr
    assert "review-count: 3/1\n" in repo.review("--extra-review").stdout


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

    assert (result.returncode, result.stdout) == (1, "")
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
    assert (result.returncode, result.stdout, result.stderr) == (1, "", f"error: {error}\n")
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
    assert (result.returncode, result.stdout) == (1, "")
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
    assert repo.status()["review-count"] == "0/3"


def test_failed_reviewer_keeps_its_status(repo: Repo) -> None:
    """The reviewer's exit status is returned and nothing is saved."""
    result = repo.review(exit_code=3)
    assert (result.returncode, result.stdout) == (3, "")
    assert "exited with status 3" in result.stderr
    assert not (repo.root / "docs").exists()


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
    """A file already at the next path moves the review to the following number."""
    result = repo.review(action=f"mkdir -p docs/reviews/feature/a; echo mine >{FIRST}")
    assert result.returncode == 0, result.stderr
    assert f"review-saved: {SECOND}\n" in result.stdout
    assert "review-count: 1/3\n" in result.stdout
    assert (repo.root / FIRST).read_text(encoding="utf-8") == "mine\n"
    status = repo.status()
    assert (status["review-count"], status["review-latest"]) == ("1/3", SECOND)


@pytest.mark.parametrize(
    "text",
    ["", "mine\n", "---\ntitle: note\n---\n\nText\n",
     "# Note\n\nreviewer: x\nmodel: x\nreviewed_commit: example\nmust: 1\n",
     "```yaml\nreviewer: x\nmodel: x\nreviewed_commit: example\nmust: 1\n```\n",
     "---\ntitle: note\n---\nreviewer: x\nmodel: x\nreviewed_commit: example\n"],
)
def test_other_files_are_not_reviews(repo: Repo, text: str) -> None:
    """Only the start of a file tells a review; the text after it does not matter."""
    assert repo.review().returncode == 0
    repo.write(SECOND, text)
    status = repo.status()
    assert (status["review-count"], status["review-latest"]) == ("1/3", FIRST)


def test_ignored_new_number_keeps_the_review_text(repo: Repo) -> None:
    """When the next free number is ignored by git, nothing is saved and the text goes to stderr."""
    repo.commit(".gitignore", "review-2.md\n", "ignore")
    result = repo.review(action=f"mkdir -p docs/reviews/feature/a; echo mine >{FIRST}")
    assert (result.returncode, result.stdout) == (1, "")
    assert f"error: the review file would be ignored by git: {SECOND}" in result.stderr
    assert "`app.txt:1` is wrong." in result.stderr
    assert not (repo.root / SECOND).exists()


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


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [("must: 1\n", "must: many\n", "invalid frontmatter in the review file"),
     ("reviewed_commit: ", "reviewed_commit: x", "invalid frontmatter in the review file"),
     ("---\n", "", "invalid frontmatter in the review file"),
     ("---\n", "--\n", "invalid frontmatter in the review file"),
     ("---\n", "\n---\n", "invalid frontmatter in the review file"),
     ("---\nreviewer: codex\n", "reviewer: codex\n\n", "invalid frontmatter in the review file"),
     ("---\nreviewer: codex\n", "reviewer: codex\n# x\n", "invalid frontmatter in the review file"),
     ("reviewed_commit: ", "commit: ", "invalid frontmatter in the review file"),
     (None, "0" * 40, "no longer exists")],
)
def test_unusable_review_file_is_reported(repo: Repo, old: str | None, new: str, error: str) -> None:
    """A broken frontmatter or a vanished commit stops the scripts instead of miscounting."""
    assert repo.review().returncode == 0
    path = repo.root / FIRST
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(old or repo.git("rev-parse", "HEAD"), new, 1), encoding="utf-8", newline="\n")
    result = repo.run("review_status.sh")
    assert (result.returncode, result.stdout) == (1, "")
    assert error in result.stderr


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


@pytest.mark.parametrize(
    ("text", "error"),
    [("UNKNOWN=1\n", "config.local.conf: line 1: unknown key: UNKNOWN"),
     ("MAX_REVIEWS=0\n", "MAX_REVIEWS must be an integer"),
     ("BASE_BRANCH=\n", "config.local.conf: line 1: empty value for BASE_BRANCH")],
)
def test_invalid_settings(repo: Repo, text: str, error: str) -> None:
    """Invalid settings stop both scripts."""
    repo.configure("local-cross-review", text)
    for result in (repo.review(), repo.run("review_status.sh")):
        assert result.returncode == 1
        assert f"error: {error}" in result.stderr


def test_local_config_is_ignored_by_git() -> None:
    """The personal settings file never shows up as a change."""
    result = subprocess.run(["git", "-C", str(SKILL_DIR), "check-ignore", "-q", "config.local.conf"], check=False)
    assert result.returncode == 0
