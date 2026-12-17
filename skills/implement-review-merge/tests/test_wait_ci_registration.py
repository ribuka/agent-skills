"""Exercise registration with a stub gh and a deterministic monotonic clock."""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
HEAD = "a" * 40
GH = "C:/shim/gh.cmd"


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("wait_ci_registration", SCRIPTS / "wait_ci_registration.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SKILL_DIR", tmp_path)
    shutil.copy2(SCRIPTS.parent / "config.conf", tmp_path / "config.conf")
    monkeypatch.setattr(mod.shutil, "which", lambda name: GH if name == "gh" else None)
    clock = [0.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setattr(mod.time, "sleep", sleep)
    return mod


@pytest.mark.parametrize("responses,timeout,code,calls", [
    ([(HEAD, [{}])], 300, 0, 1),
    ([("b" * 40, [{}]), (HEAD, []), (HEAD, [{}])], 90, 0, 3),
    ([(HEAD, None)], 6, 2, 2),
    ([(HEAD, [])], 10, 2, 2),
    ([(HEAD, [])], 60, 2, 12),
])
def test_registration(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    responses: list[tuple[str, list[dict[str, object]] | None]], timeout: int, code: int, calls: int,
) -> None:
    seen = []

    def gh(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        assert cmd == [GH, "pr", "view", "135", "--json", "headRefOid,statusCheckRollup"]
        assert kwargs["timeout"] > 0
        head, checks = responses[min(len(seen), len(responses) - 1)]
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({
            "headRefOid": head, "statusCheckRollup": checks}), "")

    monkeypatch.setattr(module.subprocess, "run", gh)
    assert module.wait_for_registration(135, HEAD, timeout) == code
    assert len(seen) == calls
    expected = (f"ci-registration: registered {HEAD}" if code == 0 else
                f"ci-registration: timeout after {timeout}s (head {HEAD})")
    assert capsys.readouterr().out.strip() == expected


def test_unregistered_head_is_checked_again_after_5_seconds(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock_at_calls = []

    def gh(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        clock_at_calls.append(module.time.monotonic())
        checks = [{}] if len(clock_at_calls) > 1 else []
        return subprocess.CompletedProcess(cmd, 0, json.dumps({
            "headRefOid": HEAD, "statusCheckRollup": checks}), "")

    monkeypatch.setattr(module.subprocess, "run", gh)
    assert module.wait_for_registration(135, HEAD, 300) == 0
    assert clock_at_calls == [0.0, 5.0]


@pytest.mark.parametrize("failure", ["exit", "missing", "json", "shape", "checks"])
def test_gh_errors(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    def gh(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        if failure == "missing":
            raise FileNotFoundError("gh missing")
        stdout = {"exit": "", "json": "{", "shape": "[]",
                  "checks": json.dumps({"headRefOid": HEAD, "statusCheckRollup": {}})}[failure]
        return subprocess.CompletedProcess(cmd, 1 if failure == "exit" else 0, stdout, "denied")

    monkeypatch.setattr(module.subprocess, "run", gh)
    assert module.main(["--pr", "135", "--head", HEAD]) == 1
    assert capsys.readouterr().out.startswith("error: ")


def test_gh_not_found(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("missing gh must not invoke subprocess.run")

    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    assert module.main(["--pr", "135", "--head", HEAD]) == 1
    assert capsys.readouterr().out.strip() == "error: gh: command not found"


def test_gh_cannot_exceed_registration_deadline(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def gh(cmd: list[str], **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(module.subprocess, "run", gh)
    assert module.main(["--pr", "135", "--head", HEAD]) == 2
    assert "timeout after 300s" in capsys.readouterr().out


@pytest.mark.parametrize("value,expected", [(None, 300), ("1", 1), ("45", 45),
                                           ("0", None), ("-1", None), ("abc", None),
                                           ("1.5", None)])
def test_timeout_config(
    module: ModuleType, tmp_path: Path, value: str | None, expected: int | None,
) -> None:
    if value is not None:
        (tmp_path / "config.local.conf").write_text(
            f"CI_REGISTRATION_TIMEOUT_SECONDS={value}", encoding="utf-8")
    if expected is None:
        with pytest.raises(ValueError, match="config.local.conf: line 1: .*positive integer"):
            module.read_config(tmp_path)
    else:
        assert module.read_config(tmp_path)["CI_REGISTRATION_TIMEOUT_SECONDS"] == expected


@pytest.mark.parametrize("config", ["UNKNOWN=true", "CI_REGISTRATION_TIMEOUT_SECONDS=0",
                                   "SYNC_LOCAL_MAIN_AFTER_MERGE=no"])
def test_invalid_config_prevents_gh(
    module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], config: str,
) -> None:
    (tmp_path / "config.local.conf").write_text(config, encoding="utf-8")

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("invalid config must not invoke gh")

    monkeypatch.setattr(module.subprocess, "run", forbidden)
    assert module.main(["--pr", "135", "--head", HEAD]) == 1
    assert capsys.readouterr().out.startswith("error: ")


@pytest.mark.parametrize("given", ["A" * 40, "aAbB" * 10])
def test_head_is_normalized_to_lowercase(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    given: str,
) -> None:
    calls = []

    def gh(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({
            "headRefOid": given.lower(), "statusCheckRollup": [{}]}), "")

    monkeypatch.setattr(module.subprocess, "run", gh)
    assert module.main(["--pr", "135", "--head", given]) == 0
    assert len(calls) == 1
    assert capsys.readouterr().out.strip() == f"ci-registration: registered {given.lower()}"


def test_checks_on_another_head_do_not_register(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def gh(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(cmd, 0, json.dumps({
            "headRefOid": "b" * 40, "statusCheckRollup": [{}]}), "")

    monkeypatch.setattr(module.subprocess, "run", gh)
    (module.SKILL_DIR / "config.local.conf").write_text(
        "CI_REGISTRATION_TIMEOUT_SECONDS=60", encoding="utf-8")
    assert module.main(["--pr", "135", "--head", "A" * 40]) == 2
    assert capsys.readouterr().out.strip() == f"ci-registration: timeout after 60s (head {HEAD})"


@pytest.mark.parametrize("argv", [
    [], ["--pr", "135"], ["--head", HEAD], ["--pr", "135", "--head", HEAD, "--extra"],
    ["--pr", "135", "--head"], ["--pr", "--head", HEAD], ["--pr", "abc", "--head", HEAD],
    ["--pr", "0", "--head", HEAD], ["--pr", "-1", "--head", HEAD],
    ["--pr", "135", "--head", "a" * 39], ["--pr", "135", "--head", "a" * 41],
    ["--pr", "135", "--head", "g" * 40],
])
def test_invalid_arguments_return_1_without_config_or_gh(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("invalid arguments must not read config or invoke gh")

    monkeypatch.setattr(module, "read_config", forbidden)
    monkeypatch.setattr(module.shutil, "which", forbidden)
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    assert module.main(argv) == 1
    out = capsys.readouterr()
    lines = out.out.splitlines()
    assert len(lines) == 1 and lines[0].startswith("error: ")
    assert out.err == ""


def test_help_exits_0(module: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        module.main(["--help"])
    assert exc.value.code == 0
    assert "--head" in capsys.readouterr().out
