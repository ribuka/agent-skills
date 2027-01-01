"""Tests for link_skills.py with a temporary home and temporary skills."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "link_skills.py"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home without ~/.agents; skips where symbolic links cannot be created."""
    try:
        (tmp_path / "probe").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not allowed here")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The script with two skills, and one folder that is not a skill."""
    spec = importlib.util.spec_from_file_location("link_skills", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name in ("alpha", "beta"):
        write_skill(tmp_path / "clone" / name, name)
    (tmp_path / "clone" / "notes").mkdir()
    monkeypatch.setattr(mod, "SKILLS_DIR", tmp_path / "clone")
    return mod


def write_skill(path: Path, text: str) -> None:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(text, encoding="utf-8")


def test_links_every_skill_and_a_second_run_changes_nothing(
        home: Path, module: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert module.main() == 0
    assert capsys.readouterr().out.splitlines() == ["linked: alpha", "linked: beta"]
    installed = home / ".agents" / "skills"
    assert sorted(path.name for path in installed.iterdir()) == ["alpha", "beta"]
    assert (installed / "alpha" / "SKILL.md").read_text(encoding="utf-8") == "alpha"
    assert (installed / "alpha").resolve() == (tmp_path / "clone" / "alpha").resolve()
    before = {path.name: os.readlink(path) for path in installed.iterdir()}

    assert module.main() == 0
    assert capsys.readouterr().out.splitlines() == ["ok: alpha", "ok: beta"]
    assert {path.name: os.readlink(path) for path in installed.iterdir()} == before


def test_keeps_an_existing_folder_and_a_link_to_another_place(
        home: Path, module: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    installed = home / ".agents" / "skills"
    write_skill(installed / "alpha", "my own")
    write_skill(tmp_path / "elsewhere", "other checkout")
    (installed / "beta").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    assert module.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        f"kept: alpha ({(installed / 'alpha').resolve()})", f"kept: beta ({(tmp_path / 'elsewhere').resolve()})"]
    assert not (installed / "alpha").is_symlink()
    assert (installed / "alpha" / "SKILL.md").read_text(encoding="utf-8") == "my own"
    assert (installed / "beta" / "SKILL.md").read_text(encoding="utf-8") == "other checkout"


def test_reports_a_broken_link_without_changing_it_and_links_the_rest(
        home: Path, module: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    installed = home / ".agents" / "skills"
    installed.mkdir(parents=True)
    (installed / "alpha").symlink_to(tmp_path / "gone", target_is_directory=True)
    before = os.readlink(installed / "alpha")
    assert module.main() == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("error: alpha: cannot read ") and lines[1:] == ["linked: beta"]
    assert os.readlink(installed / "alpha") == before


def test_reports_each_skill_when_the_folder_cannot_be_created(
        home: Path, module: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    (home / ".agents").write_text("a file", encoding="utf-8")
    assert module.main() == 1
    assert [line.split(":")[:2] for line in capsys.readouterr().out.splitlines()] == [
        ["error", " alpha"], ["error", " beta"]]


def test_the_repository_has_the_skills_this_script_links() -> None:
    assert (SCRIPT.parents[2] / "skills" / "implement-review-merge" / "SKILL.md").is_file()
