"""Tests for the run-reviewer scripts, using fake codex/claude/copilot commands.

Run with: uv run --no-project --with pytest -m pytest skills/run-reviewer/tests
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
REVIEWERS = ["claude", "codex"]
AUTHOR_FOR = {"claude": "codex", "codex": "claude", "copilot": "copilot"}
COPILOT_ARGUMENTS = "--output-format json --no-ask-user --disable-builtin-mcps"
CODEX_DISABLED_FEATURES = (
    "--disable memories --disable plugins --disable apps --disable computer_use "
    "--disable browser_use --disable image_generation -c mcp_servers={}"
)

HARNESS = r"""
fake_reviewer() {
    local message_file=""
    local previous=""
    local arg
    for arg in "$@"; do
        [ "$previous" = "--output-last-message" ] && message_file=$arg
        previous=$arg
    done
    {
        printf 'args: %s\n' "$*"
        printf 'env: in-progress=%s caller=%s cwd=%s\n' "$RUN_REVIEWER_IN_PROGRESS" "$FAKE_CALLER" "$(basename "$PWD")"
        printf 'prompt: %s\n' "$(cat)"
    } >"$FAKE_CAPTURE_FILE"
    [ -f "$FAKE_STDERR_FILE" ] && cat "$FAKE_STDERR_FILE" >&2
    [ -f "$FAKE_STDOUT_FILE" ] && cat "$FAKE_STDOUT_FILE"
    if [ -n "$message_file" ] && [ -f "$FAKE_MESSAGE_FILE" ]; then
        cat "$FAKE_MESSAGE_FILE" >"$message_file"
    fi
    sleep "$FAKE_DELAY"
    return "$FAKE_EXIT_CODE"
}
claude() { fake_reviewer "$@"; }
codex() { fake_reviewer "$@"; }
copilot() { fake_reviewer "$@"; }
export -f fake_reviewer claude codex copilot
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


@pytest.fixture
def skill(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the skill, so a user's config.local.conf cannot affect the tests."""
    skill_dir = tmp_path_factory.mktemp("skill")
    shutil.copytree(SKILL_DIR / "scripts", skill_dir / "scripts")
    shutil.copy2(SKILL_DIR / "config.conf", skill_dir / "config.conf")
    return skill_dir


def write_local_config(skill: Path, text: str, newline: str = "\n") -> None:
    """Write the personal settings file of the skill copy."""
    (skill / "config.local.conf").write_text(text, encoding="utf-8", newline=newline)


def run(
    skill: Path,
    tmp_path: Path,
    *arguments: str,
    script: str = "run_reviewer.sh",
    stdout: str | None = None,
    stderr: str | None = None,
    message: str | None = None,
    exit_code: int = 0,
    delay: float = 0,
    environment: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a script with fake reviewers that print and return what the test sets."""
    for name, text in (("stdout", stdout), ("stderr", stderr), ("message", message)):
        if text is not None:
            (tmp_path / f"fake-{name}").write_text(text, encoding="utf-8", newline="\n")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "FAKE_CAPTURE_FILE": (tmp_path / "capture").as_posix(),
        "FAKE_STDOUT_FILE": (tmp_path / "fake-stdout").as_posix(),
        "FAKE_STDERR_FILE": (tmp_path / "fake-stderr").as_posix(),
        "FAKE_MESSAGE_FILE": (tmp_path / "fake-message").as_posix(),
        "FAKE_EXIT_CODE": str(exit_code),
        "FAKE_DELAY": str(delay),
        "FAKE_CALLER": "kept",
        "TMPDIR": temp_dir.as_posix(),
    }
    env.pop("RUN_REVIEWER_IN_PROGRESS", None)
    env.update(environment or {})
    return subprocess.run(
        [find_bash(), "-c", HARNESS, "harness", (skill / "scripts" / script).as_posix(), *arguments],
        cwd=tmp_path, env=env, check=False, capture_output=True, text=True, encoding="utf-8",
    )


def launch(skill: Path, tmp_path: Path, reviewer: str, *arguments: str, **options: object) -> subprocess.CompletedProcess[str]:
    """Launch a reviewer with a prompt file, through the default for its author."""
    (tmp_path / "prompt.txt").write_text("PROMPT-TEXT\n", encoding="utf-8", newline="\n")
    return run(skill, tmp_path, "--author", AUTHOR_FOR[reviewer], "--prompt-file", "prompt.txt", *arguments, **options)


def captured(tmp_path: Path) -> str:
    """Return what the fake reviewer received, or an empty string when it did not run."""
    path = tmp_path / "capture"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def final_message(reviewer: str, text: str) -> dict[str, str]:
    """Return the fake output that carries a final message: a file for Codex, stdout for Claude."""
    return {"message": text} if reviewer == "codex" else {"stdout": text}


def copilot_events(*contents: str) -> str:
    """Return Copilot's JSONL output with one `assistant.message` event for each content."""
    events: list[dict[str, object]] = [{"type": "session.start", "data": {"content": "not a message"}}]
    for content in contents:
        events.append({"type": "assistant.message_delta", "data": {"deltaContent": content}})
        events.append({"type": "assistant.message", "data": {"messageId": "m", "content": content, "toolRequests": []}})
    events.append({"type": "result", "exitCode": 0})
    return "".join(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n" for event in events)


def reviewer_error(reviewer: str, message: str) -> str:
    """Format an error message the way each reviewer CLI ends its log."""
    if reviewer == "codex":
        return (
            '{"type":"item.completed","item":{"type":"agent_message"}}\n'
            f'{{"type":"turn.failed","error":{{"message":"{message}"}}}}\n'
        )
    return f"{message}\n"


# --check, --author, --reviewer, and settings


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (("--author", "claude"), "reviewer: codex\nmodel: gpt-6.2-sol\neffort: high\nsandbox: workspace-write\n"),
        (("--author", "codex"), "reviewer: claude\nmodel: opus\neffort: medium\n"),
        (("--author", "claude", "--reviewer", "claude"), "reviewer: claude\nmodel: opus\neffort: medium\n"),
        (("--author", "codex", "--reviewer", "codex", "--model", "m", "--effort", "low", "--sandbox", "read-only"),
         "reviewer: codex\nmodel: m\neffort: low\nsandbox: read-only\n"),
        (("--author", "copilot"), "reviewer: copilot\nmodel: default\neffort: default\n"),
        (("--author", "claude", "--reviewer", "copilot", "--model", "m", "--effort", "low"),
         "reviewer: copilot\nmodel: m\neffort: low\n"),
    ],
)
def test_check_prints_effective_values(
    skill: Path, tmp_path: Path, arguments: tuple[str, ...], expected: str
) -> None:
    """--check reports the defaults or the arguments, and launches nothing."""
    result = run(skill, tmp_path, *arguments, "--check")

    assert (result.returncode, result.stdout, result.stderr) == (0, expected, "")
    assert captured(tmp_path) == ""


def test_local_config_changes_the_default_reviewer(skill: Path, tmp_path: Path) -> None:
    """The reviewer of an author is a setting, and --reviewer wins over it."""
    write_local_config(skill, "REVIEWER_FOR_CLAUDE=claude\nCLAUDE_MODEL=local\n", newline="\r\n")

    result = run(skill, tmp_path, "--author", "claude", "--check")
    assert result.stdout == "reviewer: claude\nmodel: local\neffort: medium\n"
    result = run(skill, tmp_path, "--author", "claude", "--reviewer", "codex", "--check")
    assert result.stdout.startswith("reviewer: codex\n")


@pytest.mark.parametrize(
    ("author", "setting", "reviewer"),
    [("copilot", "REVIEWER_FOR_COPILOT=claude\n", "claude"), ("claude", "REVIEWER_FOR_CLAUDE=copilot\n", "copilot"),
     ("codex", "REVIEWER_FOR_CODEX=copilot\n", "copilot")],
)
def test_copilot_as_configured_author_and_reviewer(
    skill: Path, tmp_path: Path, author: str, setting: str, reviewer: str
) -> None:
    """Copilot can ask any agent for a review and be the reviewer of any agent."""
    write_local_config(skill, setting)
    result = run(skill, tmp_path, "--author", author, "--check")

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"reviewer: {reviewer}\n")


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (("--check",), "--author is required"),
        (("--author", "gemini", "--check"), "--author must be one of: claude codex copilot; got: gemini"),
        (("--author", "claude", "--reviewer", "gemini", "--check"),
         "--reviewer must be one of: claude codex copilot; got: gemini"),
        (("--author", "claude", "--check", "--bogus"), "unknown option: --bogus"),
        (("--author",), "--author requires a value"),
        (("--author", "claude", "--check", "--permission-mode", "plan"),
         "--permission-mode is not supported by the codex reviewer"),
        (("--author", "codex", "--check", "--sandbox", "read-only"), "--sandbox is not supported by the claude reviewer"),
        (("--author", "codex", "--check", "--approve-for-me"),
         "--approve-for-me is not supported by the claude reviewer"),
        *(
            (("--author", "copilot", "--check", *option), f"{option[0]} is not supported by the copilot reviewer")
            for option in (("--sandbox", "read-only"), ("--network-access", "false"), ("--approve-for-me",),
                           ("--timeout-seconds", "1"), ("--heartbeat-timeout-seconds", "1"))
        ),
        *(
            (("--author", "copilot", *mode, "--permission-mode", "plan"),
             "copilot permission mode must be one of: allow-all assisted; got: plan")
            for mode in (("--check",), ("--prompt-file", "prompt.txt"))
        ),
        (("--author", "claude", "--check", "--timeout-seconds", "0"), "timeout seconds must be a positive integer, got: 0"),
        (("--author", "claude", "--check", "--log-file", "x"),
         "--check cannot be combined with --prompt-file, --output-file, or --log-file"),
        (("--author", "claude"), "--prompt-file is required"),
        (("--author", "claude", "--prompt-file", "missing"), "cannot read the prompt file: missing"),
    ],
)
def test_invalid_arguments(skill: Path, tmp_path: Path, arguments: tuple[str, ...], error: str) -> None:
    """Invalid arguments exit 1 before the reviewer starts."""
    result = run(skill, tmp_path, *arguments)

    assert (result.returncode, result.stdout, result.stderr) == (1, "", f"error: {error}\n")
    assert captured(tmp_path) == ""


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("UNKNOWN_KEY=1\n", "config.local.conf: line 1: unknown key: UNKNOWN_KEY"),
        ("# ok\nCODEX_MODEL=a\nCODEX_MODEL=b\n", "config.local.conf: line 3: duplicate key: CODEX_MODEL"),
        ("CLAUDE_MODEL=  \n", "config.local.conf: line 1: empty value for CLAUDE_MODEL"),
        ("CLAUDE_MODEL\n", "config.local.conf: line 1: expected KEY=value"),
        ("REVIEWER_FOR_CODEX=gemini\n", "REVIEWER_FOR_CODEX must be one of: claude codex copilot; got: gemini"),
        ("REVIEWER_FOR_COPILOT=gemini\n", "REVIEWER_FOR_COPILOT must be one of: claude codex copilot; got: gemini"),
    ],
)
def test_invalid_settings(skill: Path, tmp_path: Path, text: str, reason: str) -> None:
    """Both settings files are validated whole, whichever reviewer is used."""
    write_local_config(skill, text)
    result = run(skill, tmp_path, "--author", "claude", "--check")

    assert (result.returncode, result.stdout, result.stderr) == (1, "", f"error: {reason}\n")


def test_local_config_is_ignored_by_git() -> None:
    """The personal settings file never shows up as a change."""
    result = subprocess.run(
        ["git", "-C", str(SKILL_DIR), "check-ignore", "-q", "config.local.conf"], check=False,
    )
    assert result.returncode == 0


@pytest.mark.parametrize("author", ["claude", "copilot"])
@pytest.mark.parametrize("arguments", [("--check",), ("--prompt-file", "prompt.txt")])
def test_nested_launch_is_rejected(skill: Path, tmp_path: Path, arguments: tuple[str, ...], author: str) -> None:
    """A reviewer cannot launch another reviewer."""
    (tmp_path / "prompt.txt").write_text("x", encoding="utf-8")
    result = run(skill, tmp_path, "--author", author, *arguments, environment={"RUN_REVIEWER_IN_PROGRESS": "1"})

    assert result.returncode == 1
    assert "nested review launch is not allowed" in result.stderr
    assert captured(tmp_path) == ""


@pytest.mark.parametrize(("author", "reviewer"), [("claude", "codex"), ("copilot", "copilot")])
def test_missing_cli_is_reported(skill: Path, tmp_path: Path, author: str, reviewer: str) -> None:
    """--check fails when the reviewer's CLI is not installed."""
    tools = find_bash()
    result = subprocess.run(
        [tools, "-c", 'command() { [ "$*" = "-v $MISSING" ] && return 1; builtin command "$@"; }; export -f command; bash "$@"',
         "harness", (skill / "scripts" / "run_reviewer.sh").as_posix(), "--author", author, "--check"],
        cwd=tmp_path, check=False, capture_output=True, text=True, encoding="utf-8",
        env={**{key: value for key, value in os.environ.items() if key != "RUN_REVIEWER_IN_PROGRESS"}, "MISSING": reviewer},
    )
    assert (result.returncode, result.stderr) == (1, f"error: {reviewer} command not found in PATH\n")


# Launch


@pytest.mark.parametrize(
    ("reviewer", "arguments", "expected"),
    [
        ("codex", (), "exec --json --model gpt-6.2-sol -c model_reasoning_effort=high --sandbox workspace-write "
                      f"-c sandbox_workspace_write.network_access=true {CODEX_DISABLED_FEATURES} -"),
        ("codex", ("--sandbox", "read-only", "--approve-for-me"),
         "exec --json --model gpt-6.2-sol -c model_reasoning_effort=high --sandbox read-only --approve-for-me "
         f"{CODEX_DISABLED_FEATURES} -"),
        ("codex", ("--network-access", "false", "--model", "m", "--effort", "low"),
         "exec --json --model m -c model_reasoning_effort=low --sandbox workspace-write "
         f"-c sandbox_workspace_write.network_access=false {CODEX_DISABLED_FEATURES} -"),
        ("claude", (), "-p --model opus --effort medium --permission-mode bypassPermissions"),
        ("claude", ("--permission-mode", "plan", "--effort", "max"), "-p --model opus --effort max --permission-mode plan"),
        ("copilot", (), f"{COPILOT_ARGUMENTS} --allow-all"),
        ("copilot", ("--permission-mode", "assisted", "--model", "default", "--effort", "default"),
         f"{COPILOT_ARGUMENTS} --assisted-approval"),
        ("copilot", ("--model", "m", "--effort", "high"), f"{COPILOT_ARGUMENTS} --allow-all --model m --effort high"),
    ],
)
def test_launch_arguments_prompt_and_environment(
    skill: Path, tmp_path: Path, reviewer: str, arguments: tuple[str, ...], expected: str
) -> None:
    """The reviewer gets its arguments, the prompt on stdin, the caller's environment, and the nested-launch mark."""
    result = launch(skill, tmp_path, reviewer, *arguments, stdout="REVIEWER-OUTPUT\n")

    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert "REVIEWER-OUTPUT" not in result.stderr
    assert captured(tmp_path) == (
        f"args: {expected}\nenv: in-progress=1 caller=kept cwd={tmp_path.name}\nprompt: PROMPT-TEXT\n"
    )
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_output_file_receives_only_the_final_message(skill: Path, tmp_path: Path, reviewer: str) -> None:
    """On success the final message replaces the output file; stderr stays in the log."""
    (tmp_path / "out.md").write_text("old", encoding="utf-8")
    result = launch(skill, tmp_path, reviewer, "--output-file", "out.md", "--log-file", "log",
                    stderr="NOISE\n", **final_message(reviewer, "FINAL\nMESSAGE\n"))

    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert (tmp_path / "out.md").read_text(encoding="utf-8") == "FINAL\nMESSAGE\n"
    assert "NOISE" in (tmp_path / "log").read_text(encoding="utf-8")
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("existing", [None, "old"])
@pytest.mark.parametrize("failure", ["empty", "exit"])
@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_output_file_is_untouched_on_failure(
    skill: Path, tmp_path: Path, reviewer: str, failure: str, existing: str | None
) -> None:
    """A blank final message or a failed reviewer neither creates nor changes the output file."""
    output = tmp_path / "out.md"
    if existing is not None:
        output.write_text(existing, encoding="utf-8")
    message = " \n" if failure == "empty" else "PARTIAL\n"
    result = launch(skill, tmp_path, reviewer, "--output-file", "out.md",
                    exit_code=0 if failure == "empty" else 3, **final_message(reviewer, message))

    assert result.returncode == (1 if failure == "empty" else 3)
    expected = "returned no final message" if failure == "empty" else "exited with status 3"
    assert expected in result.stderr
    assert (output.read_text(encoding="utf-8") if output.exists() else None) == existing


@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_failed_reviewer_dumps_a_bounded_log(skill: Path, tmp_path: Path, reviewer: str) -> None:
    """The log dump keeps the last 40 lines, each cut to 300 characters, and --log-file keeps the whole log."""
    lines = [f"line-{index:02d} " + "x" * 1000 for index in range(50)] + ["short-final-line"]
    result = launch(skill, tmp_path, reviewer, "--log-file", "log", stdout="\n".join(lines) + "\n", exit_code=3)

    assert (result.returncode, result.stdout) == (3, "")
    dump = result.stderr.split("(each cut to 300 chars) ----\n", 1)[1].split("---- end of ", 1)[0].splitlines()
    assert len(dump) == 40
    assert dump[0] == f"{lines[11][:300]}... [truncated {len(lines[11]) - 300} chars]"
    assert dump[-1] == "short-final-line"
    assert (tmp_path / "log").read_text(encoding="utf-8").splitlines() == lines


def test_copilot_settings_reach_the_launch(skill: Path, tmp_path: Path) -> None:
    """The Copilot keys set the launch arguments."""
    write_local_config(skill, "COPILOT_MODEL=m\nCOPILOT_EFFORT=low\nCOPILOT_PERMISSION_MODE=assisted\n")
    result = launch(skill, tmp_path, "copilot")

    assert result.returncode == 0, result.stderr
    assert captured(tmp_path).startswith(f"args: {COPILOT_ARGUMENTS} --assisted-approval --model m --effort low\n")


@pytest.mark.parametrize("ensure_ascii", [False, True])
def test_copilot_final_message_is_decoded(skill: Path, tmp_path: Path, ensure_ascii: bool) -> None:
    """Only the last message reaches the output file, as the text it stands for; the log keeps both streams."""
    text = 'Line "one"\n\ttab \\ back\\nslash C:\\new\\u0041 100%s\n日本語 é 😀 {"content":"x"}\n\nreview-findings: must=0 optional=1'
    output = copilot_events("I will look at the diff.", text)
    if ensure_ascii:
        output = "".join(json.dumps(json.loads(line), separators=(",", ":")) + "\n" for line in output.splitlines())
    result = launch(skill, tmp_path, "copilot", "--output-file", "out.md", "--log-file", "log",
                    stderr="NOISE\n", stdout=output)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert (tmp_path / "out.md").read_bytes().decode("utf-8") == text
    assert (tmp_path / "log").read_text(encoding="utf-8") == f"NOISE\n---- reviewer stdout ----\n{output}"
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("last", [
    '{"type": "assistant.message", "data": {"content": "OK"}}',
    '{ "data" : { "toolRequests" : [ { "content" : "no" , "a" : [ "no" ] } ] , "content" : "OK" , "x" : { "content" : "no" } } , "content" : "no" , "type" : "assistant.message" }',
    '{"type"\r:\r"assistant.message"\r,"data"\t:\t{"content"\r:"OK"}\r}\r',
    r'{"\u0074ype":"assistant\u002emessage","d\u0061ta":{"con\u0074ent":"\u004fK"}}',
    # Not a message, though it names one.
    copilot_events("OK").splitlines()[2] + '\n{"type":"tool.result","data":{"content":"no","kind":"assistant.message"}}',
])
def test_copilot_event_layout_does_not_matter(skill: Path, tmp_path: Path, last: str) -> None:
    """Spaces, the key order, and the same key elsewhere do not change which text is the final message."""
    result = launch(skill, tmp_path, "copilot", "--output-file", "out.md",
                    stdout=copilot_events("Interim remark.") + last + "\n")

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "out.md").read_bytes() == b"OK"


@pytest.mark.parametrize("reviewer", ["claude", "copilot"])
def test_interrupted_reviewer_leaves_both_streams_in_the_log(skill: Path, tmp_path: Path, reviewer: str) -> None:
    """Stopping the script keeps what the reviewer has printed so far, and leaves no temporary file."""
    script = tmp_path / "interrupt.sh"
    script.write_text('''
bash "$@" &
pid=$!
for ((i = 0; i < 150; i++)); do
    grep -qs PARTIAL "$TMPDIR"/* && break
    sleep 0.1
done
kill -TERM "$pid"
wait "$pid"
''', encoding="utf-8", newline="\n")
    (tmp_path / "prompt.txt").write_text("x", encoding="utf-8")
    result = run(skill, tmp_path, (skill / "scripts" / "run_reviewer.sh").as_posix(), "--author", AUTHOR_FOR[reviewer],
                 "--prompt-file", "prompt.txt", "--output-file", "out.md", "--log-file", "log",
                 script=script.as_posix(), stderr="NOISE\n", stdout="PARTIAL\n", delay=60)

    assert result.returncode == 143, result.stderr
    assert (tmp_path / "log").read_text(encoding="utf-8") == "NOISE\n---- reviewer stdout ----\nPARTIAL\n"
    assert not (tmp_path / "out.md").exists()
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("moment", ["wc() { kill -TERM 0; command wc \"$@\"; }; export -f wc",
                                    "tail() { kill -TERM 0; command tail \"$@\"; }; export -f tail",
                                    "HALFWAY=1", "HALFWAY="], ids=["start", "marker", "halfway", "end"])
@pytest.mark.parametrize("reviewer", ["claude", "copilot"])
def test_stop_while_the_log_is_completed(skill: Path, tmp_path: Path, reviewer: str, moment: str) -> None:
    """A stop of the process group while stdout is added to the log neither repeats nor drops it."""
    script = tmp_path / "stop.sh"
    script.write_text(moment + '''
cat() {
    if [ "${1-}" != "--" ] || [ -z "${HALFWAY+set}" ]; then command cat "$@"; return; fi
    if [ -z "$HALFWAY" ]; then command cat "$@"; kill -TERM 0; return; fi
    command cat "$@" | bash -c 'IFS= read -r line; echo "$line"; kill -TERM 0; sleep 0.2; command cat'
}
export HALFWAY; [ "${HALFWAY+set}" ] || unset HALFWAY
export -f cat
set -m
bash "$@" &
wait "$!"
''', encoding="utf-8", newline="\n")
    (tmp_path / "prompt.txt").write_text("x", encoding="utf-8")
    result = run(skill, tmp_path, (skill / "scripts" / "run_reviewer.sh").as_posix(), "--author", AUTHOR_FOR[reviewer],
                 "--prompt-file", "prompt.txt", "--output-file", "out.md", "--log-file", "-log",
                 script=script.as_posix(), stderr="NOISE\n", stdout="ONE\nTWO\n")

    assert result.returncode == 143, result.stderr
    assert (tmp_path / "-log").read_text(encoding="utf-8") == "NOISE\n---- reviewer stdout ----\nONE\nTWO\n"
    assert not (tmp_path / "out.md").exists()
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize("output", [copilot_events(), copilot_events("Interim remark.", ""), "plain text\n", ""])
def test_copilot_without_a_final_message(skill: Path, tmp_path: Path, output: str) -> None:
    """Without a message, or when the last one is empty, the output file stays as it was."""
    (tmp_path / "out.md").write_text("old", encoding="utf-8")
    result = launch(skill, tmp_path, "copilot", "--output-file", "out.md", stdout=output)

    assert (result.returncode, result.stdout) == (1, "")
    assert "error: the reviewer returned no final message\n" in result.stderr
    assert (tmp_path / "out.md").read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_copilot_failure_is_never_a_usage_limit(skill: Path, tmp_path: Path, stream: str) -> None:
    """Copilot's own exit status is returned with the log tail, whatever the message says."""
    message = "You've hit your usage limit, resets 10:10am"
    result = launch(skill, tmp_path, "copilot", "--output-file", "out.md", "--log-file", "log",
                    exit_code=3, **{stream: f"{message}\n"})

    assert (result.returncode, result.stdout) == (3, "")
    assert result.stderr.startswith("error: copilot exited with status 3\n")
    assert message in result.stderr
    assert not (tmp_path / "out.md").exists()
    result = run(skill, tmp_path, "copilot", "log", script="diagnose_log.sh")
    assert (result.returncode, result.stdout) == (0, "")
    assert message in result.stderr


def test_codex_exit_is_noticed_within_a_second(skill: Path, tmp_path: Path) -> None:
    """A reviewer still running at the first check is noticed soon after it exits, not after 10 seconds."""
    started = time.monotonic()
    result = launch(skill, tmp_path, "codex", delay=1)
    elapsed = time.monotonic() - started

    assert result.returncode == 0, result.stderr
    assert elapsed < 6, f"took {elapsed:.1f}s"


@pytest.mark.parametrize(
    ("option", "status", "message"),
    [("--timeout-seconds", 124, "exceeded the hard timeout of 1s"),
     ("--heartbeat-timeout-seconds", 125, "no progress in codex log for 1s")],
)
def test_codex_timeouts(skill: Path, tmp_path: Path, option: str, status: int, message: str) -> None:
    """A run past a limit is killed, with its own exit code."""
    started = time.monotonic()
    result = launch(skill, tmp_path, "codex", option, "1", "--output-file", "out.md", delay=90)

    assert result.returncode == status
    assert message in result.stderr
    assert time.monotonic() - started < 60
    assert not (tmp_path / "out.md").exists()


# Usage limit

QUOTA_MESSAGES = {
    "claude": ("You've hit your session limit \u00b7 resets 10:10am (Asia/Tokyo)", "resets 10:10am (Asia/Tokyo)"),
    "codex": ("You've hit your usage limit. Upgrade to Pro or try again at 10:10 AM.", "try again at 10:10 AM"),
}
DETECTED_AT = re.compile(r"^reviewer-quota-detected-at: 20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4}$")


@pytest.mark.parametrize("with_output_file", [False, True])
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_usage_limit_is_reported(
    skill: Path, tmp_path: Path, reviewer: str, stream: str, with_output_file: bool
) -> None:
    """A reviewer stopped by its usage limit exits 75 with the reset time, whichever stream says so."""
    message, reset = QUOTA_MESSAGES[reviewer]
    arguments = ("--output-file", "out.md") if with_output_file else ()
    result = launch(skill, tmp_path, reviewer, *arguments, exit_code=1, **{stream: reviewer_error(reviewer, message)})

    assert result.returncode == 75
    lines = result.stdout.splitlines()
    assert lines[0] == f"reviewer-quota-exhausted: {reviewer}"
    assert DETECTED_AT.match(lines[1])
    assert lines[2:] == [f"reviewer-quota-reset: {reset}"]
    assert "usage limit was reached" in result.stderr


@pytest.mark.parametrize("quota_stream", ["stdout", "stderr"])
def test_long_other_stream_does_not_hide_the_usage_limit(skill: Path, tmp_path: Path, quota_stream: str) -> None:
    """With --output-file, Claude's usage limit is found in either stream, also from the kept log."""
    other_stream = "stderr" if quota_stream == "stdout" else "stdout"
    streams = {quota_stream: "Usage limit reached. Please try again later.", other_stream: "partial\n" * 60}
    result = launch(skill, tmp_path, "claude", "--output-file", "out.md", "--log-file", "log", exit_code=1, **streams)

    assert result.returncode == 75
    assert "reviewer-quota-exhausted: claude\n" in result.stdout
    dump = result.stderr.split("(each cut to 300 chars) ----\n", 1)[1].split("---- end of ", 1)[0]
    assert "Usage limit reached." in dump
    assert dump.count("partial\n") == 40
    assert not (tmp_path / "out.md").exists()
    assert run(skill, tmp_path, "claude", "log", script="diagnose_log.sh").returncode == 75


@pytest.mark.parametrize(
    ("message", "reset"),
    [("Claude AI usage limit reached|1760580600", r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4}"),
     ("Usage limit reached. Please try again later.", "unknown")],
)
def test_usage_limit_reset_forms(skill: Path, tmp_path: Path, message: str, reset: str) -> None:
    """An epoch becomes an ISO 8601 local time; a message without a time gives `unknown`."""
    result = launch(skill, tmp_path, "claude", stdout=message + "\n", exit_code=1)

    assert result.returncode == 75
    assert re.search(rf"^reviewer-quota-reset: {reset}$", result.stdout, re.M)


@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_quoted_usage_limit_text_is_ignored(skill: Path, tmp_path: Path, reviewer: str) -> None:
    """Such wording outside the reviewer's final error is not a usage-limit stop."""
    if reviewer == "codex":
        output = '{"type":"item.completed","item":{"text":"usage limit reached, resets 10am"}}\n'
    else:
        output = "usage limit reached, resets 10am\n" + "other output\n" * 5
    result = launch(skill, tmp_path, reviewer, stdout=output, exit_code=3)

    assert (result.returncode, result.stdout) == (3, "")


@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_diagnose_log(skill: Path, tmp_path: Path, reviewer: str) -> None:
    """diagnose_log.sh dumps the log and tells a usage-limit stop from an ordinary log."""
    message, reset = QUOTA_MESSAGES[reviewer]
    log = tmp_path / "log"
    log.write_text(reviewer_error(reviewer, message), encoding="utf-8", newline="\n")
    result = run(skill, tmp_path, reviewer, "log", script="diagnose_log.sh")
    assert result.returncode == 75
    assert f"reviewer-quota-reset: {reset}\n" in result.stdout
    assert "---- last 40 lines of " in result.stderr

    log.write_text("ORDINARY\n", encoding="utf-8", newline="\n")
    result = run(skill, tmp_path, reviewer, "log", script="diagnose_log.sh")
    assert (result.returncode, result.stdout) == (0, "")
    assert "ORDINARY" in result.stderr


@pytest.mark.parametrize("arguments", [(), ("codex",), ("gemini", "log"), ("codex", "missing")])
def test_diagnose_log_rejects_invalid_arguments(skill: Path, tmp_path: Path, arguments: tuple[str, ...]) -> None:
    """Wrong arguments and an unreadable log exit 1."""
    (tmp_path / "log").write_text("x", encoding="utf-8")
    result = run(skill, tmp_path, *arguments, script="diagnose_log.sh")

    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr.startswith("error: ")


# Documents


def test_documented_options_exist_in_the_script() -> None:
    """Every option the documents name is parsed by run_reviewer.sh."""
    script = (SKILL_DIR / "scripts" / "run_reviewer.sh").read_text(encoding="utf-8")
    parser = script.split("while [", 1)[1].split("\ndone\n", 1)[0]
    documents = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8") + "".join(
        line for line in (SKILL_DIR / "references" / "options.md").read_text(encoding="utf-8").splitlines(True)
        if line.startswith("| `--")
    )
    options = set(re.findall(r"`?(--[a-z][a-z-]+)", documents))
    assert options
    assert [option for option in sorted(options) if option not in parser] == []
