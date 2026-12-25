"""Tests for lookback's resolve_config.py (config.conf overridden by config.local.conf).

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "resolve_config.py"

spec = importlib.util.spec_from_file_location("lookback_resolve_config", SCRIPT)
resolve_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolve_config)


@pytest.fixture
def skill_dir(tmp_path: Path) -> Path:
    """A copy of the tracked config.conf with no config.local.conf."""
    shutil.copy(SKILL_DIR / "config.conf", tmp_path / "config.conf")
    return tmp_path


def _write_local(skill_dir: Path, text: str) -> None:
    (skill_dir / "config.local.conf").write_text(text, encoding="utf-8")


def _values(skill_dir: Path) -> dict[str, str]:
    return {key: value for key, (value, _src) in resolve_config.load_config(skill_dir).items()}


def test_tracked_defaults(skill_dir: Path) -> None:
    assert _values(skill_dir) == {
        "MAX_SESSIONS": "10",
        "MAX_PARALLEL_READERS": "4",
        "MAX_ISSUES_PER_RUN": "3",
        "ISSUE_LABEL": "lookback",
        "CONFIRM_BEFORE_PUBLISH": "true",
        "IMPLEMENT_FILED_ISSUES": "false",
        "IMPLEMENT_WITH": "new-session",
    }


def test_local_overrides_single_keys(skill_dir: Path) -> None:
    _write_local(skill_dir, "# mine\n\n IMPLEMENT_FILED_ISSUES = true \nIMPLEMENT_WITH=orca\nMAX_PARALLEL_READERS=8\n")
    resolved = resolve_config.load_config(skill_dir)
    assert resolved["IMPLEMENT_FILED_ISSUES"] == ("true", str(skill_dir / "config.local.conf"))
    assert resolved["IMPLEMENT_WITH"] == ("orca", str(skill_dir / "config.local.conf"))
    assert resolved["MAX_PARALLEL_READERS"] == ("8", str(skill_dir / "config.local.conf"))
    assert resolved["CONFIRM_BEFORE_PUBLISH"] == ("true", str(skill_dir / "config.conf"))


@pytest.mark.parametrize(("text", "message"), [
    ("UNKNOWN=1\n", "unknown key: UNKNOWN"),
    ("IMPLEMENT_WITH=orca\nIMPLEMENT_WITH=orca\n", "duplicate key"),
    ("IMPLEMENT_WITH=\n", "empty value for IMPLEMENT_WITH"),
    ("IMPLEMENT_FILED_ISSUES\n", "expected KEY=value"),
    ("IMPLEMENT_FILED_ISSUES=yes\n", "is not true or false"),
    ("IMPLEMENT_WITH=foo\n", "IMPLEMENT_WITH=foo is not one of new-session | orca"),
    ("MAX_SESSIONS=0\n", "is not an integer >= 1"),
    ("MAX_PARALLEL_READERS=0\n", "is not an integer >= 1"),
])
def test_invalid_local_file_is_an_error_naming_file_and_line(
        skill_dir: Path, text: str, message: str) -> None:
    _write_local(skill_dir, text)
    with pytest.raises(resolve_config.ConfigError) as error:
        resolve_config.load_config(skill_dir)
    assert "config.local.conf: line" in str(error.value)
    assert message in str(error.value)


def _run_main(monkeypatch: pytest.MonkeyPatch, skill_dir: Path, *args: str) -> int:
    monkeypatch.setattr(resolve_config, "SKILL_DIR", skill_dir)
    monkeypatch.setattr(sys, "argv", ["resolve_config.py", *args])
    return resolve_config.main()


def test_main_prints_key_value_lines(skill_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    assert _run_main(monkeypatch, skill_dir) == 0
    assert capsys.readouterr().out.splitlines() == [
        "MAX_SESSIONS=10",
        "MAX_PARALLEL_READERS=4",
        "MAX_ISSUES_PER_RUN=3",
        "ISSUE_LABEL=lookback",
        "CONFIRM_BEFORE_PUBLISH=true",
        "IMPLEMENT_FILED_ISSUES=false",
        "IMPLEMENT_WITH=new-session",
    ]


def test_main_invalid_value_is_exit_1(skill_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    _write_local(skill_dir, "IMPLEMENT_WITH=foo\n")
    assert _run_main(monkeypatch, skill_dir) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert "IMPLEMENT_WITH=foo" in captured.err


def test_main_json_has_typed_values(skill_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    _write_local(skill_dir, "IMPLEMENT_FILED_ISSUES=true\n")
    assert _run_main(monkeypatch, skill_dir, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["IMPLEMENT_FILED_ISSUES"] == {"value": True,
                                              "source": str(skill_dir / "config.local.conf")}
    assert data["IMPLEMENT_WITH"]["value"] == "new-session"


@pytest.mark.parametrize("implement_with", ["new-session", "orca"])
def test_main_prints_the_guide_of_the_chosen_implementation(
        skill_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        implement_with: str) -> None:
    _write_local(skill_dir, f"IMPLEMENT_FILED_ISSUES=true\nIMPLEMENT_WITH={implement_with}\n")
    assert _run_main(monkeypatch, skill_dir) == 0
    lines = capsys.readouterr().out.splitlines()
    guide = SKILL_DIR / "references" / f"implement-{implement_with}.md"
    assert guide.is_file()
    assert [line for line in lines if line.startswith("IMPLEMENT_GUIDE=")] \
        == [f"IMPLEMENT_GUIDE={guide.as_posix()}"]
    assert lines[-1].startswith("IMPLEMENT_GUIDE=")


@pytest.mark.parametrize("implement_with", ["new-session", "orca"])
def test_main_prints_no_guide_when_not_implementing(
        skill_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        implement_with: str) -> None:
    _write_local(skill_dir, f"IMPLEMENT_FILED_ISSUES=false\nIMPLEMENT_WITH={implement_with}\n")
    assert _run_main(monkeypatch, skill_dir) == 0
    assert "IMPLEMENT_GUIDE" not in capsys.readouterr().out


def test_json_leaves_out_the_guide(skill_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    _write_local(skill_dir, "IMPLEMENT_FILED_ISSUES=true\n")
    assert _run_main(monkeypatch, skill_dir, "--json") == 0
    assert set(json.loads(capsys.readouterr().out)) == set(resolve_config.CONFIG_KEYS)


def test_guide_is_not_a_config_key(skill_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    _write_local(skill_dir, "IMPLEMENT_FILED_ISSUES=true\nIMPLEMENT_GUIDE=/tmp/guide.md\n")
    assert _run_main(monkeypatch, skill_dir) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown key: IMPLEMENT_GUIDE" in captured.err
