"""Tests of the commands Merge preparation uses to tell a clean rebase from a content change.

The commands are read from references/worker-merge-preparation.md and run in a
temporary repository.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Callable

import pytest

MERGE_PREPARATION_MD = (Path(__file__).resolve().parents[1]
                        / "references" / "worker-merge-preparation.md")
COMMAND = re.compile(r"^\s*(git (?:merge-base|merge-tree|rev-parse) .+)$", re.M)
GIT = shutil.which("git") or "git"


class Repo:
    """A repository with a reviewed branch commit and a `main` that can move on."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.env = {**os.environ, "HOME": str(path), "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        self.git("init", "-q", "-b", "main")
        self.commit("shared.txt", b"one\ntwo\nthree\n")
        self.publish_main()
        self.git("switch", "-q", "-c", "feature")
        self.commit("shared.txt", b"one\ntwo\nfeature\n")
        self.commit("image.bin", b"\x00\x01feature")
        self.reviewed = self.head()

    def run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run([GIT, *args], cwd=self.path, env=self.env, capture_output=True,
                              text=True, encoding="utf-8")

    def git(self, *args: str) -> str:
        result = self.run(list(args))
        assert result.returncode == 0, (args, result.stdout, result.stderr)
        return result.stdout.strip()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def commit(self, name: str, content: bytes, *options: str) -> None:
        (self.path / name).write_bytes(content)
        self.git("add", name)
        self.git("commit", "-q", "-m", name, *options)

    def publish_main(self) -> None:
        self.git("update-ref", "refs/remotes/origin/main", "main")

    def move_main(self, name: str, content: bytes) -> None:
        self.git("switch", "-q", "main")
        self.commit(name, content)
        self.publish_main()
        self.git("switch", "-q", "feature")

    def clean_rebase(self, name: str) -> None:
        self.move_main(name, b"main\n")
        self.git("rebase", "-q", "origin/main")

    def same_content(self, old: str) -> bool:
        """Run the documented commands and judge them as the document says."""
        commands = COMMAND.findall(MERGE_PREPARATION_MD.read_text(encoding="utf-8"))
        assert [command.split()[1] for command in commands] == [
            "merge-base", "merge-tree", "rev-parse"]
        values = {"<new>": self.head(), "<old>": old}
        outputs = []
        for command in commands:
            args = shlex.split(command)[1:]
            for name, value in values.items():
                args = [arg.replace(name, value) for arg in args]
            result = self.run(args)
            if result.returncode != 0:
                return False
            outputs.append(result.stdout.strip())
            values.setdefault("<base>", outputs[0])
        return outputs[1] == outputs[2]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def two_clean_rebases(repo: Repo) -> str:
    repo.clean_rebase("a.txt")
    repo.clean_rebase("b.txt")
    return repo.reviewed


def added_commit(repo: Repo) -> str:
    repo.clean_rebase("a.txt")
    repo.commit("new.txt", b"new\n")
    return repo.reviewed


def amended_binary(repo: Repo) -> str:
    repo.clean_rebase("a.txt")
    repo.commit("image.bin", b"\x00\x02feature", "--amend")
    return repo.reviewed


def merge_with_an_extra_file(repo: Repo) -> str:
    repo.move_main("a.txt", b"main\n")
    repo.git("merge", "-q", "--no-ff", "--no-commit", "origin/main")
    repo.commit("extra.txt", b"extra\n")
    assert len(repo.git("rev-list", "--parents", "-1", "HEAD").split()) == 3
    return repo.reviewed


def resolved_conflict(repo: Repo) -> str:
    repo.move_main("shared.txt", b"one\ntwo\nmain\n")
    assert repo.run(["rebase", "-q", "origin/main"]).returncode != 0
    (repo.path / "shared.txt").write_bytes(b"one\ntwo\nmain\nfeature\n")
    repo.git("add", "shared.txt")
    repo.git("-c", "core.editor=true", "rebase", "--continue")
    return repo.reviewed


def missing_reviewed_commit(repo: Repo) -> str:
    repo.clean_rebase("a.txt")
    return "1" * 40


@pytest.mark.parametrize(("change", "same"), [
    (two_clean_rebases, True),
    (added_commit, False),
    (amended_binary, False),
    (merge_with_an_extra_file, False),
    (resolved_conflict, False),
    (missing_reviewed_commit, False),
])
def test_only_clean_rebases_keep_the_reviewed_content(
        repo: Repo, change: Callable[[Repo], str], same: bool) -> None:
    old = change(repo)
    assert repo.head() != repo.reviewed
    assert repo.same_content(old) is same
