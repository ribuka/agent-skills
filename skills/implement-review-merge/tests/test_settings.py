"""Tests that config.conf holds the defaults and config.local.conf overrides single keys."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def config(tmp_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("irm_config", SKILL_DIR / "scripts" / "config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    shutil.copy2(SKILL_DIR / "config.conf", tmp_path / "config.conf")
    return mod


def test_shipped_config_sets_every_key(config: ModuleType) -> None:
    assert set(config.read_config(SKILL_DIR)) == set(config.CONFIG_KEYS)


def test_without_local_config_uses_config_conf(config: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "config.conf").write_text(
        "SYNC_LOCAL_MAIN_AFTER_MERGE=false\nAUTO_START_OVER_ON_REVIEW_LIMIT=true\nCI_REGISTRATION_TIMEOUT_SECONDS=42\n"
        "CI_TIMEOUT_SECONDS=43\n"
        "UNATTENDED_TIMEOUT_SECONDS=60\nUNATTENDED_CLAUDE_PERMISSION_MODE=acceptEdits\n"
        "UNATTENDED_CODEX_SANDBOX=workspace-write\n", encoding="utf-8")
    assert config.read_config(tmp_path) == {
        "SYNC_LOCAL_MAIN_AFTER_MERGE": False, "AUTO_START_OVER_ON_REVIEW_LIMIT": True,
        "CI_REGISTRATION_TIMEOUT_SECONDS": 42, "CI_TIMEOUT_SECONDS": 43,
        "UNATTENDED_TIMEOUT_SECONDS": 60, "UNATTENDED_CLAUDE_PERMISSION_MODE": "acceptEdits",
        "UNATTENDED_CODEX_SANDBOX": "workspace-write"}


def test_shipped_unattended_defaults(config: ModuleType) -> None:
    values = config.read_config(SKILL_DIR)
    assert values["UNATTENDED_TIMEOUT_SECONDS"] == 7200
    assert values["UNATTENDED_CLAUDE_PERMISSION_MODE"] == "bypassPermissions"
    assert values["UNATTENDED_CODEX_SANDBOX"] == "danger-full-access"


def test_auto_start_over_is_off_by_default_and_can_be_turned_on(config: ModuleType, tmp_path: Path) -> None:
    assert config.read_config(SKILL_DIR)["AUTO_START_OVER_ON_REVIEW_LIMIT"] is False
    (tmp_path / "config.local.conf").write_text("AUTO_START_OVER_ON_REVIEW_LIMIT=true\n", encoding="utf-8")
    assert config.read_config(tmp_path)["AUTO_START_OVER_ON_REVIEW_LIMIT"] is True


def test_local_config_overrides_one_key(config: ModuleType, tmp_path: Path) -> None:
    shipped = config.read_config(tmp_path)
    (tmp_path / "config.local.conf").write_text(
        "# personal\n\n  CI_REGISTRATION_TIMEOUT_SECONDS = 7 \n", encoding="utf-8")
    assert config.read_config(tmp_path) == {**shipped, "CI_REGISTRATION_TIMEOUT_SECONDS": 7}


@pytest.mark.parametrize("name", ["config.conf", "config.local.conf"])
@pytest.mark.parametrize("content,line,problem", [
    ("UNKNOWN=1\n", 1, "unknown key: UNKNOWN"),
    ("CI_REGISTRATION_TIMEOUT_SECONDS=5\nCI_REGISTRATION_TIMEOUT_SECONDS=6\n", 2,
     "duplicate key: CI_REGISTRATION_TIMEOUT_SECONDS"),
    ("# c\nCI_REGISTRATION_TIMEOUT_SECONDS=\n", 2,
     "empty value for CI_REGISTRATION_TIMEOUT_SECONDS"),
    ("no equals sign\n", 1, "expected KEY=value"),
    ("AUTO_START_OVER_ON_REVIEW_LIMIT=yes\n", 1, "AUTO_START_OVER_ON_REVIEW_LIMIT must be true or false"),
    ("UNATTENDED_TIMEOUT_SECONDS=0\n", 1, "UNATTENDED_TIMEOUT_SECONDS must be a positive integer"),
    ("UNATTENDED_CLAUDE_PERMISSION_MODE=foo\n", 1, "UNATTENDED_CLAUDE_PERMISSION_MODE must be one "
     "of acceptEdits | auto | bypassPermissions | dontAsk"),
    ("UNATTENDED_CODEX_SANDBOX=foo\n", 1,
     "UNATTENDED_CODEX_SANDBOX must be one of workspace-write | danger-full-access"),
])
def test_invalid_lines_name_file_and_line(config: ModuleType, tmp_path: Path, name: str,
                                          content: str, line: int, problem: str) -> None:
    (tmp_path / name).write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        config.read_config(tmp_path)
    assert str(error.value) == f"{tmp_path / name}: line {line}: {problem}"


def test_missing_key_in_config_conf_is_an_error(config: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "config.conf").write_text("SYNC_LOCAL_MAIN_AFTER_MERGE=true\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing keys: AUTO_START_OVER_ON_REVIEW_LIMIT, CI_REGISTRATION_TIMEOUT_SECONDS"):
        config.read_config(tmp_path)


def test_missing_config_conf_is_an_error(config: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "config.conf").unlink()
    with pytest.raises(ValueError, match="cannot read"):
        config.read_config(tmp_path)
