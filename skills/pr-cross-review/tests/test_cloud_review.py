"""Tests for run_review.sh in a Claude Code cloud session, with a fake gh and a fake clock.

Run with: uv run --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
HEAD = "b" * 40
OTHER = "a" * 40
START = 1_000_000
TIMEOUT = 300
RUN_URL = "https://github.com/ribuka-ops/gh-bot-cloud/actions/runs/777"

# The fakes are files on PATH because cloud_review.sh runs gh through `timeout`.
# Every row of history, notices, and heads starts with the second it appears at.
FAKE_GH = r"""#!/usr/bin/env bash
now=$(($(cat "$FAKE/clock") - 1000000))
args="$*"
since() { awk -F '\t' -v now="$now" '$1 <= now' "$FAKE/$1" | cut -f 2-; }
if [ "$now" -ge "$FAIL_FROM" ] && [ "$now" -lt "$FAIL_TO" ]; then
    echo "gh: Bad Gateway (HTTP 502)" >&2
    exit 1
fi
case "$args" in
    "api --method POST repos/ribuka-ops/gh-bot-cloud/actions/workflows/review.yml/dispatches "*)
        printf '%s\n' "$args" >>"$FAKE/posts"
        request_id=${args#*request_id]=}
        case "$DISPATCH" in
            refused) printf '{"message":"Not Found"}'; echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;;
            lost) printf '{"message":"HTTP 404"}'; echo "gh: Bad Gateway (HTTP 502)" >&2; exit 1 ;;
        esac
        printf '%s\n' "${request_id%% *}" >"$FAKE/started"
        case "$DISPATCH" in
            lost-response) echo "error connecting to api.github.com" >&2; exit 1 ;;
            no-id) ;;
            *) echo 777 ;;
        esac
        ;;
    "api --method GET repos/{owner}/{repo} "*) echo owner/repo ;;
    "api --method GET repos/owner/repo/pulls/123 --jq .head.sha") since heads | tail -n 1 ;;
    "api --method GET repos/owner/repo/pulls/123 "*) echo "$PULL $(since heads | tail -n 1)" ;;
    "api --method GET --paginate repos/owner/repo/issues/123/comments "*request-id=*)
        request_id=${args#*request-id=}
        since notices | sed "s/@ID@/${request_id%% *}/; s/\\\\n/\n/g" | grep -q "request-id=${request_id%% *} " || exit 0
        since notices | sed "s/@ID@/${request_id%% *}/; s/\\\\n/\n/g"
        ;;
    "api --method GET --paginate repos/owner/repo/issues/123/comments "*) since history ;;
    "api --method GET repos/ribuka-ops/gh-bot-cloud/actions/workflows/review.yml/runs "*)
        printf 'list\n' >>"$FAKE/lists"
        if [ -f "$FAKE/started" ] && [[ "$args" == *"$(cat "$FAKE/started")"* ]]; then echo 777; fi
        ;;
    "api --method GET repos/ribuka-ops/gh-bot-cloud/actions/runs/777 "*) echo "$RELAY" ;;
    *) echo "unexpected call: $args" >&2; exit 99 ;;
esac
"""
FAKE_DATE = '#!/usr/bin/env bash\n[ "$*" = "+%s" ] && cat "$FAKE/clock"\n'
FAKE_SLEEP = r"""#!/usr/bin/env bash
# Fractions are the waits of the stopping script itself, in real time.
[[ "$1" != *.* ]] || exec /usr/bin/sleep "$1"
if [ -f "$FAKE/block" ]; then
    : >"$FAKE/blocked"
    exec /usr/bin/sleep 30
fi
echo $(($(cat "$FAKE/clock") + $1)) >"$FAKE/clock.new"
mv "$FAKE/clock.new" "$FAKE/clock"
"""


def find_bash() -> str:
    """Return an available Bash executable."""
    for candidate in (shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    pytest.skip("Bash is required to test review scripts")


class Cloud:
    """A cloud session with one pull request."""

    def __init__(self, root: Path) -> None:
        self.fake = root / "fake"
        self.checkout = root / "checkout"
        self.skill = root / "home" / ".agents" / "skills" / "pr-cross-review"
        fake_bin = self.fake / "bin"
        fake_bin.mkdir(parents=True)
        # run-reviewer is not installed: a cloud session must not need it.
        shutil.copytree(SKILL_DIR / "scripts", self.skill / "scripts")
        shutil.copy2(SKILL_DIR / "config.conf", self.skill / "config.conf")
        self.configure(f"CLOUD_REVIEW_TIMEOUT_SECONDS={TIMEOUT}\n")
        for name, text in (("gh", FAKE_GH), ("date", FAKE_DATE), ("sleep", FAKE_SLEEP)):
            (fake_bin / name).write_text(text, encoding="utf-8", newline="\n")
            (fake_bin / name).chmod(0o755)
        git = shutil.which("git")
        assert git is not None
        subprocess.run([git, "init", "-q", str(self.checkout)], check=True)
        self.set_clock(0)
        self.write("heads", f"0\t{HEAD}\n")
        self.write("history", "")
        self.write("notices", "")
        self.env = {"DISPATCH": "ok", "PULL": "open true", "RELAY": "completed success",
                    "FAIL_FROM": "0", "FAIL_TO": "0"}

    def write(self, name: str, text: str) -> None:
        (self.fake / name).write_text(text, encoding="utf-8", newline="\n")

    def configure(self, text: str) -> None:
        (self.skill / "config.local.conf").write_text(text, encoding="utf-8", newline="\n")

    def set_clock(self, seconds: int) -> None:
        self.write("clock", f"{START + seconds}\n")

    def now(self) -> int:
        return int((self.fake / "clock").read_text(encoding="utf-8")) - START

    def reviews(self, *rows: tuple[int, int, str, str, str]) -> None:
        """Set the reviews: (appears at, comment ID, commit, agent, findings)."""
        self.write("history", "".join(
            f"{at}\t{number}\t{comment_url(number)}\t{sha}\t{agent}\t{findings}\n"
            for at, number, sha, agent, findings in rows
        ))

    def notice(self, at: int, exit_code: int | str, *lines: str, request_id: str = "@ID@") -> None:
        """Have the other side report a failure, in the form of the real comment (PR #409)."""
        body = ["Codex のレビューは完了しませんでした（[実行の記録](https://example.com)）。", "", "```text", *lines,
                "```", "", f"<!-- codex-review-cloud: request-id={request_id} exit={exit_code} -->"]
        self.write("notices", f"{at}\t" + r"\n".join(body) + "\n")

    def command(self, *args: str) -> tuple[list[str], dict[str, str]]:
        script = (self.skill / "scripts" / "run_review.sh").as_posix()
        environment = {**os.environ, **self.env, "CLAUDE_CODE_REMOTE": "true", "FAKE": self.fake.as_posix(),
                       "FAKE_BIN": (self.fake / "bin").as_posix(), "HOME": self.skill.parents[2].as_posix()}
        setup = 'if command -v cygpath >/dev/null; then FAKE_BIN=$(cygpath -u "$FAKE_BIN"); fi; PATH="$FAKE_BIN:$PATH"; '
        return [find_bash(), "-c", setup + 'exec bash "$0" "$@"', script, "123", *args], environment

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        command, environment = self.command(*(args or ("--author", "claude")))
        return subprocess.run(command, cwd=self.checkout, env=environment, capture_output=True, text=True,
                              encoding="utf-8", timeout=100)

    def posts(self) -> list[str]:
        path = self.fake / "posts"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def saved(self) -> Path:
        return self.checkout / ".git" / "pr-cross-review" / "pr-123.request"


def comment_url(number: int) -> str:
    return f"https://github.com/owner/repo/pull/123#issuecomment-{number}"


def assert_failed(result: subprocess.CompletedProcess[str], status: int, kind: str) -> None:
    """Check the exit status and that stdout has only the two lines of that failure."""
    lines = result.stdout.splitlines()
    assert (result.returncode, lines[:1]) == (status, [f"review-failure: {kind}"]), result.stdout + result.stderr
    assert len(lines) == 2 and lines[1].startswith("review-next: ")
    assert "error:" in result.stderr


@pytest.fixture
def cloud(tmp_path: Path) -> Cloud:
    return Cloud(tmp_path)


def test_posted_review_is_reported_like_a_local_one(cloud: Cloud) -> None:
    """Only a new Codex review of the requested head is the result; the request has the documented inputs."""
    cloud.reviews((0, 1, OTHER, "Codex", "must=1 optional=0"), (20, 2, HEAD, "Claude", "must=9 optional=9"),
                  (40, 3, OTHER, "Codex", "must=8 optional=8"), (70, 4, HEAD, "Codex", "must=0 optional=2"))
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"review-posted: {comment_url(4)}", "review-count: 4/3", "review-findings: must=0 optional=2"]
    assert len(cloud.posts()) == 1
    assert re.search(
        r" -f ref=main -F return_run_details=true -f inputs\[request_id\]=[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
        r" -f inputs\[repo\]=owner/repo -f inputs\[pr\]=123 -f inputs\[extra_review\]=false --jq ", cloud.posts()[0])
    assert not cloud.saved().exists()


def test_earlier_review_of_the_same_head_is_not_the_result(cloud: Cloud) -> None:
    """A re-review without a new commit: only the comment ID tells the two reviews apart."""
    cloud.reviews((0, 1, HEAD, "Codex", "must=1 optional=0"), (30, 2, HEAD, "Codex", "must=0 optional=0"))
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"review-posted: {comment_url(2)}", "review-count: 2/3", "review-findings: must=0 optional=0"]


def test_review_of_the_head_pushed_meanwhile_is_the_result(cloud: Cloud) -> None:
    """The reviewer takes the head at its own start, which can be newer than the request."""
    cloud.write("heads", f"0\t{HEAD}\n30\t{OTHER}\n")
    cloud.reviews((60, 5, OTHER, "Codex", "must=1 optional=0"))
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert f"review-posted: {comment_url(5)}\n" in result.stdout


def test_review_without_counts_is_another_failure(cloud: Cloud) -> None:
    cloud.reviews((15, 5, HEAD, "Codex", "unknown"))
    assert_failed(cloud.run(), 1, "other")


def test_extra_review_is_passed_on_only_beyond_the_limit(cloud: Cloud) -> None:
    """The checks before the request are those of a local run."""
    rejected = cloud.run("--author", "claude", "--extra-review")
    assert_failed(rejected, 1, "not-started")
    old = [(0, number, OTHER, "Codex", "must=1 optional=0") for number in (1, 2, 3)]
    cloud.reviews(*old, (15, 4, HEAD, "Codex", "must=0 optional=0"))
    assert_failed(cloud.run(), 1, "not-started")
    assert cloud.posts() == []

    result = cloud.run("--extra-review", "--author", "claude")
    assert result.returncode == 0, result.stderr
    assert "review-count: 4/3\n" in result.stdout
    assert "inputs[extra_review]=true" in cloud.posts()[0]


@pytest.mark.parametrize(
    ("exit_code", "lines", "status", "kind"),
    [
        (1, ("error: PR #123 already has 3 cross-reviews", "review-failure: not-started", "review-next: x"),
         1, "not-started"),
        (1, ("error: no comment", "review-failure: not-posted", "review-next: x"), 1, "not-posted"),
        (124, ("error: timed out", "review-failure: other", "review-next: x"), 124, "other"),
        (1, ("error: レビューを始める前の準備で失敗しました",), 1, "other"),
        (2, ("review-failure: brand-new",), 2, "other"),
        (0, ("error: x",), 1, "other"),
        (999, ("error: x",), 1, "other"),
        (75, ("error: x", "reviewer-quota-exhausted: codex"), 1, "other"),
    ],
)
def test_failure_notice_gives_the_same_failure(
    cloud: Cloud, exit_code: int, lines: tuple[str, ...], status: int, kind: str
) -> None:
    cloud.notice(30, exit_code, *lines)
    result = cloud.run()

    assert_failed(result, status, kind)
    assert "review-next: x" not in result.stdout
    for line in lines:
        assert (line in result.stderr) == line.startswith("error:")
    assert not cloud.saved().exists()


def test_exhausted_quota_is_reported_with_its_three_lines(cloud: Cloud) -> None:
    lines = ("reviewer-quota-exhausted: codex", "reviewer-quota-detected-at: 2027-01-02T03:04:05+09:00",
             "reviewer-quota-reset: 4:05 AM")
    cloud.notice(30, 75, *lines)
    result = cloud.run()

    assert result.returncode == 75, result.stderr
    assert result.stdout.splitlines() == list(lines)


def test_no_result_ends_at_the_deadline(cloud: Cloud) -> None:
    """The notice of another request is not this one's result."""
    cloud.notice(30, 1, "error: x", "review-failure: not-posted", request_id="0" * 8)
    result = cloud.run()

    assert_failed(result, 124, "other")
    assert cloud.now() == TIMEOUT
    assert RUN_URL in result.stderr and "review_status.sh" in result.stderr
    assert not cloud.saved().exists()


def test_failed_relay_ends_the_wait(cloud: Cloud) -> None:
    cloud.env["RELAY"] = "completed failure"
    result = cloud.run()

    assert_failed(result, 1, "other")
    assert RUN_URL in result.stderr
    assert cloud.now() == 0


def test_failed_lookups_are_retried_and_then_given_up(cloud: Cloud) -> None:
    """Nine failures in a row are survived; after ten, the saved request can still be continued."""
    cloud.configure("CLOUD_REVIEW_TIMEOUT_SECONDS=900\n")
    cloud.env.update(FAIL_FROM="15", FAIL_TO="150")
    cloud.reviews((15, 5, HEAD, "Codex", "must=0 optional=0"))
    assert cloud.run().returncode == 0
    assert cloud.now() == 150

    cloud.set_clock(0)
    cloud.reviews((160, 5, HEAD, "Codex", "must=0 optional=0"))
    cloud.env["FAIL_TO"] = "155"
    assert_failed(cloud.run(), 2, "other")
    assert cloud.saved().exists()
    cloud.set_clock(165)
    assert cloud.run().returncode == 0
    assert len(cloud.posts()) == 2


def test_refused_request_is_not_started(cloud: Cloud) -> None:
    cloud.env["DISPATCH"] = "refused"
    result = cloud.run()

    assert_failed(result, 1, "not-started")
    assert "HTTP 404" in result.stderr
    assert cloud.now() == 0 and len(cloud.posts()) == 1 and not cloud.saved().exists()


@pytest.mark.parametrize("dispatch", ["lost-response", "no-id"])
def test_started_relay_is_found_when_the_response_is_lost(cloud: Cloud, dispatch: str) -> None:
    cloud.env["DISPATCH"] = dispatch
    cloud.reviews((60, 5, HEAD, "Codex", "must=0 optional=0"))
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert len(cloud.posts()) == 1
    assert len((cloud.fake / "lists").read_text(encoding="utf-8").splitlines()) == 1


def test_lost_request_is_not_started_and_not_sent_again(cloud: Cloud) -> None:
    cloud.env["DISPATCH"] = "lost"
    assert_failed(cloud.run(), 1, "not-started")
    assert cloud.now() == 120 and len(cloud.posts()) == 1 and not cloud.saved().exists()


def stop_while_waiting(cloud: Cloud) -> None:
    """Run the script until it waits for the next lookup, and end it with TERM."""
    (cloud.fake / "block").touch()
    command, environment = cloud.command("--author", "claude")
    # Windows cannot send TERM to a Bash process from Python, so Bash does it.
    command[2] = command[2].replace("exec bash", "bash") + (
        ' & script=$!; for _ in $(seq 300); do [ -f "$FAKE/blocked" ] && break; /usr/bin/sleep 0.1; done;'
        ' kill -TERM "$script"; wait "$script"; echo "status: $?"')
    started = time.monotonic()
    result = subprocess.run(command, cwd=cloud.checkout, env=environment, capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.stdout == "status: 143\n", result.stdout + result.stderr
    assert time.monotonic() - started < 28, "the waiting sleep outlived the script"
    (cloud.fake / "block").unlink()


def test_stopped_wait_is_continued_without_a_second_request(cloud: Cloud) -> None:
    """A review posted in between is still the result, although the head then counts as reviewed."""
    stop_while_waiting(cloud)
    cloud.reviews((30, 5, HEAD, "Codex", "must=0 optional=0"))
    cloud.set_clock(200)
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert "already requested" in result.stderr
    assert len(cloud.posts()) == 1


def save_request(cloud: Cloud, **changes: str) -> None:
    """Write the record of an earlier request, which this run could continue without the changes."""
    saved = {"request_id": "0" * 8 + "-0000-0000-0000-" + "0" * 12, "run_id": "777", "started_at": str(START),
             "head": HEAD, "extra_review": "false", "known_ids": "", **changes}
    cloud.saved().parent.mkdir()
    cloud.saved().write_text("".join(f"{key}={value}\n" for key, value in saved.items()), encoding="utf-8",
                             newline="\n")


def test_request_that_does_not_fit_is_dropped_before_the_checks(cloud: Cloud) -> None:
    """It must not be continued later when the head comes back, even if no new request was made."""
    save_request(cloud, head=OTHER)
    cloud.reviews(*((0, number, OTHER, "Codex", "must=1 optional=0") for number in (1, 2, 3)))

    assert_failed(cloud.run(), 1, "not-started")
    assert cloud.posts() == [] and not cloud.saved().exists()


@pytest.mark.parametrize("change", ["head", "extra", "expired", "broken"])
def test_request_that_does_not_fit_is_replaced(cloud: Cloud, change: str) -> None:
    save_request(cloud, **{"head": {"head": OTHER}, "extra": {"extra_review": "true"},
                           "broken": {"request_id": "$(x)"}}.get(change, {}))
    now = TIMEOUT if change == "expired" else 10
    cloud.set_clock(now)
    cloud.reviews((now + 15, 5, HEAD, "Codex", "must=0 optional=0"))
    result = cloud.run()

    assert result.returncode == 0, result.stderr
    assert len(cloud.posts()) == 1


@pytest.mark.parametrize(
    "args",
    [
        ("--extra-review",), ("--author",), ("--author", "codex"),
        *(("--author", "claude", *extra) for extra in (
            ("--reviewer", "codex"), ("--model", "x"), ("--effort", "high"), ("--timeout-seconds", "5"),
            ("--", "focus on tests"))),
    ],
)
def test_unavailable_options_are_rejected_before_github(cloud: Cloud, args: tuple[str, ...]) -> None:
    cloud.env.update(FAIL_TO="1")  # Any gh call would fail with another error.
    result = cloud.run(*args)

    assert_failed(result, 1, "not-started")
    assert args[2 if len(args) > 2 else 0] in result.stderr or "--author is required" in result.stderr
    assert "HTTP" not in result.stderr


@pytest.mark.parametrize(
    ("pull", "reason"), [("closed true", "not open"), ("open false", "fork")])
def test_refused_pull_request_is_not_requested(cloud: Cloud, pull: str, reason: str) -> None:
    cloud.env["PULL"] = pull
    result = cloud.run()

    assert_failed(result, 1, "not-started")
    assert reason in result.stderr
    assert cloud.posts() == []


@pytest.mark.parametrize("line", ["CLOUD_REVIEW_RELAY_REPO=https://x/y", "CLOUD_REVIEW_TIMEOUT_SECONDS=0"])
def test_invalid_settings_are_rejected(cloud: Cloud, line: str) -> None:
    cloud.configure(line + "\n")
    result = cloud.run()

    assert_failed(result, 1, "not-started")
    assert line.partition("=")[0] in result.stderr
