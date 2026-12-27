"""Check run-reviewer and local-cross-review with the real Codex and Claude CLIs.

Copies the two skills of this working tree into a temporary HOME, and lets each
reviewer review a throwaway git repository twice (a first review and a re-review).
Prints lines to paste into a pull request. Windows only.

Usage:
  uv run --no-project .agents/scripts/verify_review.py [--reviewer <codex|claude>] [--keep]

Exit codes: 0 all passed, 1 a failed preparation or case, 75 no failure but a
case stopped by the reviewer's usage limit, 130 stopped by Ctrl+C.
See .agents/docs/verify.md for when to run it and what to do with the result.
"""

import argparse
import ctypes
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ("run-reviewer", "local-cross-review")
# Each reviewer, and the agent named as the author of the reviewed code.
AUTHORS = {"codex": "claude", "claude": "codex"}
CASES = ("first-review", "re-review")
CASE_TIMEOUT_SECONDS = 300
GIT_TIMEOUT_SECONDS = 60
TAIL_LINES = 40
EXIT_UNVERIFIED = 75
EXIT_INTERRUPTED = 130

CALC_MAIN = '''def mean(values: list[float]) -> float:
    """Return the mean of values, or 0.0 for an empty list."""
    if not values:
        return 0.0
    return sum(values) / len(values)
'''
CALC_BROKEN = '''def mean(values: list[float]) -> float:
    """Return the mean of values, or 0.0 for an empty list."""
    return sum(values) / len(values)
'''
# Restores the behavior of main in other words: a branch without any difference
# from main is refused as having nothing to review.
CALC_FIXED = '''def mean(values: list[float]) -> float:
    """Return the mean of values, or 0.0 for an empty list."""
    if len(values) == 0:
        return 0.0
    return sum(values) / len(values)
'''


class PreparationError(Exception):
    """The check cannot start; the message says why."""


class Interrupted(Exception):
    """Ctrl+C was pressed, so no further command may start."""


@dataclass
class Tools:
    """The resolved external commands."""

    git: str
    bash: str


@dataclass
class Workspace:
    """The files of one reviewer."""

    reviewer: str
    home: Path
    repo: Path
    logs: Path

    @property
    def env(self) -> dict[str, str]:
        """The environment of child processes: only HOME differs from ours."""
        return {**os.environ, "HOME": str(self.home)}


@dataclass
class CaseResult:
    """How one case ended."""

    name: str
    status: str
    seconds: int = 0
    reason: str = ""

    def line(self) -> str:
        """Return the line for the pull request."""
        if self.status == "skipped":
            return f"case: {self.name} skipped"
        reason = f": {self.reason}" if self.reason else ""
        return f"case: {self.name} {self.status} {self.seconds}s{reason}"


class ProcessTree:
    """A command whose descendants can all be stopped, through a Windows job object.

    `taskkill /T` follows parent process IDs, which Git Bash breaks when a forked
    process replaces itself; every descendant stays in the job.
    """

    CREATE_SUSPENDED = 0x00000004

    def __init__(self, command: list[str], cwd: Path, env: dict[str, str] | None,
                 stdout: int | IO[bytes], stderr: int | IO[bytes]) -> None:
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        self._kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self._kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

        self._job = self._kernel32.CreateJobObjectW(None, None)
        if not self._job:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # Suspended, so that it cannot start a child before it is in the job.
            self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                                            stderr=stderr, creationflags=self.CREATE_SUSPENDED)
            handle = int(self.process._handle)
            if not self._kernel32.AssignProcessToJobObject(self._job, handle):
                error = ctypes.WinError(ctypes.get_last_error())
                self.process.kill()
                raise error
            if ntdll.NtResumeProcess(handle) != 0:
                self.process.kill()
                raise OSError("cannot resume the started process")
        except BaseException:
            self.close()
            raise

    def stop(self) -> None:
        """Kill the command and all its descendants."""
        if self._job:
            self._kernel32.TerminateJobObject(self._job, 1)

    def close(self) -> None:
        """Release the job; processes still in it go on."""
        if self._job:
            self._kernel32.CloseHandle(self._job)
            self._job = None


class Runner:
    """Starts every external command and stops all of them on Ctrl+C."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: list[ProcessTree] = []
        self.interrupted = False

    def run(self, command: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None,
            stdout: int | IO[bytes] = subprocess.PIPE,
            stderr: int | IO[bytes] = subprocess.PIPE) -> subprocess.CompletedProcess[bytes]:
        """Run the command to its end; at the time limit, stop it and raise TimeoutExpired."""
        with self._lock:
            if self.interrupted:
                raise Interrupted
            tree = ProcessTree(command, cwd, env, stdout, stderr)
            self._running.append(tree)
        try:
            try:
                out, err = tree.process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                tree.stop()
                tree.process.communicate()
                raise
        finally:
            with self._lock:
                self._running.remove(tree)
                tree.close()
            if self.interrupted:
                raise Interrupted
        return subprocess.CompletedProcess(command, tree.process.returncode, out, err)

    def git(self, git: str, cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
        """Run git and return its stdout; raise CalledProcessError when it fails."""
        result = self.run([git, *args], cwd, GIT_TIMEOUT_SECONDS, env)
        result.check_returncode()
        return result.stdout.decode("utf-8", errors="replace")

    def interrupt(self) -> None:
        """Stop every running command and refuse to start more."""
        with self._lock:
            self.interrupted = True
            for tree in self._running:
                tree.stop()


def describe(error: Exception) -> str:
    """Return the error with what git printed."""
    if isinstance(error, subprocess.CalledProcessError):
        return f"{error}\n{(error.stderr or b'').decode('utf-8', errors='replace').strip()}"
    return str(error)


def find_tools(runner: Runner, reviewers: list[str]) -> Tools:
    """Resolve every command the check needs, or raise PreparationError."""
    if sys.platform != "win32":
        raise PreparationError("this check runs only on Windows")
    git = shutil.which("git")
    if not git:
        raise PreparationError("git not found in PATH")
    # <root>/mingw64/libexec/git-core. Not `which("bash")`, which can find the
    # bash.exe of WSL in System32.
    exec_path = Path(runner.git(git, ROOT, "--exec-path").strip())
    bash = shutil.which(str(exec_path.parents[2] / "bin" / "bash.exe")) if len(exec_path.parents) > 2 else None
    if not bash:
        raise PreparationError("bash of Git for Windows not found next to git")
    for reviewer in reviewers:
        if not shutil.which(reviewer):
            raise PreparationError(f"{reviewer} not found in PATH")
    return Tools(git, bash)


def create_run_dir() -> Path:
    """Create tmp/verify/<time>, with a number appended when it exists."""
    parent = ROOT / "tmp" / "verify"
    parent.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S")
    number = 1
    while True:
        path = parent / (name if number == 1 else f"{name}_{number}")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            number += 1


def write_calc(repo: Path, content: str) -> None:
    """Write the reviewed file."""
    (repo / "calc.py").write_text(content, encoding="utf-8", newline="\n")


def prepare_workspace(tools: Tools, runner: Runner, run_dir: Path, reviewer: str) -> Workspace:
    """Create the temporary HOME with the skills, and the repository to review."""
    base = run_dir / reviewer
    workspace = Workspace(reviewer, base / "home", base / "repo", base / "logs")
    for skill in SKILLS:
        shutil.copytree(ROOT / "skills" / skill, workspace.home / ".agents" / "skills" / skill,
                        ignore=shutil.ignore_patterns("config.local.conf", "tests"))
    workspace.repo.mkdir()
    workspace.logs.mkdir()

    def git(*args: str) -> None:
        runner.git(tools.git, workspace.repo, *args, env=workspace.env)

    # Without the template, whose sample hooks would only add files to clean up.
    git("init", "--quiet", "--initial-branch=main", "--template=")
    git("config", "user.name", "verify-review")
    git("config", "user.email", "verify-review@example.invalid")
    # The user's settings may sign every commit, which can ask for a passphrase.
    git("config", "commit.gpgSign", "false")
    write_calc(workspace.repo, CALC_MAIN)
    git("add", "calc.py")
    git("commit", "--quiet", "-m", "Add mean")
    git("switch", "--quiet", "-c", "feature")
    write_calc(workspace.repo, CALC_BROKEN)
    git("commit", "--quiet", "-am", "Simplify mean")
    return workspace


def read_frontmatter(path: Path) -> dict[str, str]:
    """Return the `key: value` lines between the first two `---` lines, or nothing when one is missing."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    fields: dict[str, str] = {}
    if lines[:1] == ["---"] and "---" in lines[1:]:
        for line in lines[1:lines.index("---", 1)]:
            key, _, value = line.partition(":")
            fields[key] = value.strip()
    return fields


def unmet_conditions(tools: Tools, runner: Runner, workspace: Workspace, number: int, stdout: Path) -> list[str]:
    """Return the pass conditions that review <number> does not meet, without absolute paths."""
    review = f"docs/reviews/feature/review-{number}.md"
    lines = stdout.read_text(encoding="utf-8", errors="replace").splitlines()
    unmet = [f"no line `{expected}`" for expected in (f"review-saved: {review}", f"review-count: {number}/3")
             if expected not in lines]
    if not any(re.fullmatch(r"review-findings: must=\d+ optional=\d+", line) for line in lines):
        unmet.append("no line `review-findings: must=<n> optional=<n>`")

    if (workspace.repo / review).is_file():
        fields = read_frontmatter(workspace.repo / review)
        if fields.get("reviewer") != workspace.reviewer:
            unmet.append(f"reviewer in {review} is not {workspace.reviewer}")
        head = runner.git(tools.git, workspace.repo, "rev-parse", "HEAD", env=workspace.env).strip()
        if fields.get("reviewed_commit") != head:
            unmet.append(f"reviewed_commit in {review} is not HEAD")
    else:
        unmet.append(f"{review} was not saved")

    status = runner.git(tools.git, workspace.repo, "status", "--porcelain", "--untracked-files=all", env=workspace.env)
    if status.splitlines() != [f"?? {review}"]:
        unmet.append(f"git status does not show {review} as the only change")
    return unmet


def commit_fix(tools: Tools, runner: Runner, workspace: Workspace) -> None:
    """Commit the fix together with the first review, as an author does before a re-review."""
    write_calc(workspace.repo, CALC_FIXED)
    runner.git(tools.git, workspace.repo, "add", "calc.py", "docs/reviews", env=workspace.env)
    runner.git(tools.git, workspace.repo, "commit", "--quiet", "-m", "Handle an empty list again", env=workspace.env)


def print_tails(name: str, *logs: Path) -> None:
    """Print the end of each log to stderr."""
    parts = []
    for log in logs:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
        parts.append("\n".join([f"---- {name}: last {TAIL_LINES} lines of {log.suffix[1:]} ----", *lines[-TAIL_LINES:]]))
    print("\n".join(parts), file=sys.stderr, flush=True)


def run_case(tools: Tools, runner: Runner, workspace: Workspace, number: int) -> CaseResult:
    """Run review <number> and judge it."""
    name = f"{workspace.reviewer}/{CASES[number - 1]}"
    stdout = workspace.logs / f"{CASES[number - 1]}.stdout"
    stderr = workspace.logs / f"{CASES[number - 1]}.stderr"
    script = workspace.home / ".agents" / "skills" / "local-cross-review" / "scripts" / "run_review.sh"
    command = [tools.bash, script.as_posix(), "--author", AUTHORS[workspace.reviewer],
               "--reviewer", workspace.reviewer, "--effort", "low"]
    start = time.monotonic()
    seconds = 0
    try:
        if number > 1:
            commit_fix(tools, runner, workspace)
        start = time.monotonic()
        with stdout.open("wb") as out, stderr.open("wb") as err:
            try:
                code = runner.run(command, workspace.repo, CASE_TIMEOUT_SECONDS, workspace.env, out, err).returncode
            except subprocess.TimeoutExpired:
                code = None
        seconds = round(time.monotonic() - start)
        if code == EXIT_UNVERIFIED:
            return CaseResult(name, "unverified", seconds, "the reviewer reached its usage limit")
        if code is None:
            reason = f"stopped at the time limit of {CASE_TIMEOUT_SECONDS}s"
        elif code != 0:
            reason = f"exit code {code}"
        else:
            reason = "; ".join(unmet_conditions(tools, runner, workspace, number, stdout))
    except (OSError, subprocess.SubprocessError) as error:
        # The details can hold absolute paths, which must not reach stdout.
        print(f"error: {name}: {describe(error)}", file=sys.stderr, flush=True)
        reason = "the check itself failed (see stderr)"
    if not reason:
        return CaseResult(name, "pass", seconds)
    print_tails(name, stdout, stderr)
    return CaseResult(name, "fail", seconds, reason)


def run_reviewer_cases(tools: Tools, runner: Runner, workspace: Workspace) -> list[CaseResult]:
    """Run the cases of one reviewer; the re-review needs a first review that passed."""
    first = run_case(tools, runner, workspace, 1)
    if first.status != "pass":
        return [first, CaseResult(f"{workspace.reviewer}/{CASES[1]}", "skipped")]
    return [first, run_case(tools, runner, workspace, 2)]


def remove_run_dir(run_dir: Path) -> None:
    """Remove the directory of this run, and tmp/verify when it is empty then."""

    def make_writable(function: Callable[..., object], path: str, _: BaseException) -> None:
        # Git makes its object files read-only, which Windows refuses to delete.
        os.chmod(path, stat.S_IWRITE)
        function(path)

    # A process that is just ending can still hold a file.
    for attempt in range(3):
        if attempt:
            time.sleep(1)
        try:
            shutil.rmtree(run_dir, onexc=make_writable)
            break
        except OSError as error:
            failure = error
    else:
        print(f"warning: cannot remove {run_dir}: {failure}", file=sys.stderr)
        return
    try:
        run_dir.parent.rmdir()
    except OSError:
        pass  # Another run is using it.


def verify(reviewers: list[str], runner: Runner, run_dirs: list[Path]) -> int:
    """Prepare and run all cases, print the result, and return the exit code.

    The directory of this run is added to run_dirs as soon as it exists.
    """
    try:
        tools = find_tools(runner, reviewers)
        # Such as GIT_DIR, which would point every git command at another repository.
        for name in runner.git(tools.git, ROOT, "rev-parse", "--local-env-vars").split():
            os.environ.pop(name, None)
        commit = runner.git(tools.git, ROOT, "rev-parse", "HEAD").strip()
        dirty = runner.git(tools.git, ROOT, "status", "--porcelain", "--untracked-files=all", "--",
                           *(f"skills/{skill}" for skill in SKILLS)).strip()
        run_dirs.append(create_run_dir())
        workspaces = [prepare_workspace(tools, runner, run_dirs[0], reviewer) for reviewer in reviewers]
    except (PreparationError, OSError, subprocess.SubprocessError) as error:
        print(f"error: {describe(error)}", file=sys.stderr)
        return 1

    with ThreadPoolExecutor() as executor:
        futures = [executor.submit(run_reviewer_cases, tools, runner, workspace) for workspace in workspaces]
    results = [result for future in futures for result in future.result()]

    print(f"verify-commit: {commit}{' [dirty]' if dirty else ''}")
    for result in results:
        print(result.line())
    statuses = {result.status for result in results}
    if "fail" in statuses:
        return 1
    return EXIT_UNVERIFIED if "unverified" in statuses else 0


def run_interruptibly(runner: Runner, function: Callable[[], int]) -> int:
    """Run the function in a thread; on Ctrl+C, stop its commands and let KeyboardInterrupt through."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(function)
        try:
            # A wait without a timeout would keep Ctrl+C from arriving on Windows.
            while wait([future], timeout=0.2).not_done:
                pass
        except KeyboardInterrupt:
            runner.interrupt()
            raise
    return future.result()


def main() -> int:
    """Run the check and clean up."""
    parser = argparse.ArgumentParser(description="Check run-reviewer and local-cross-review with the real CLIs.")
    parser.add_argument("--reviewer", choices=list(AUTHORS), help="check only this reviewer (default: both)")
    parser.add_argument("--keep", action="store_true", help="keep the working directory after a success")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    reviewers = [args.reviewer] if args.reviewer else list(AUTHORS)
    runner = Runner()
    run_dirs: list[Path] = []
    try:
        code = run_interruptibly(runner, lambda: verify(reviewers, runner, run_dirs))
        sys.stdout.flush()
        if code == 0 and not args.keep:
            remove_run_dir(run_dirs[0])
            return code
    except KeyboardInterrupt:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        print("error: interrupted", file=sys.stderr)
        code = EXIT_INTERRUPTED
    for run_dir in run_dirs:
        print(f"kept: {run_dir}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
