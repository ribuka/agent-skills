"""Tests for ci-trimmer's pytest_durations.py (sum pytest --durations output).

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "pytest_durations.py"

spec = importlib.util.spec_from_file_location("ci_trimmer_pytest_durations", SCRIPT)
pytest_durations = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pytest_durations)

SHARD_1 = """\
============================= slowest durations ==============================
3.00s call     tests/test_slow.py::test_big
1.00s setup    tests/test_slow.py::test_big
0.50s teardown tests/test_slow.py::test_big
2.00s call     tests/test_fast.py::test_a[param one]
0.20s setup    tests/test_fast.py::test_a[param one]
(3 durations < 0.005s hidden.  Use -vv to show these durations.)
========================= 3 passed in 7.00s =========================
"""

SHARD_2 = """\
1.60s call     tests/test_fast.py::test_b
0.50s call     tests/test_slow.py::test_small
"""


def _run(tmp_path: Path, capsys: pytest.CaptureFixture, *args: str,
         texts: tuple[str, ...] = (SHARD_1, SHARD_2)) -> tuple[int, list[str], str]:
    paths = []
    for index, text in enumerate(texts):
        path = tmp_path / f"shard{index}.txt"
        path.write_text(text, encoding="utf-8")
        paths.append(str(path))
    code = pytest_durations.main([*args, *paths])
    out, err = capsys.readouterr()
    return code, out.splitlines(), err


def test_totals_by_phase_file_and_test(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    code, lines, err = _run(tmp_path, capsys)
    assert code == 0, err
    assert lines == [
        "total: seconds=8.8 setup=1.2 call=7.1 teardown=0.5 tests=4",
        "file: tests/test_slow.py\tseconds=5.0\ttests=2\tavg=2.5",
        "file: tests/test_fast.py\tseconds=3.8\ttests=2\tavg=1.9",
        "test: tests/test_slow.py::test_big\tseconds=4.5",
        "test: tests/test_fast.py::test_a[param one]\tseconds=2.2",
        "test: tests/test_fast.py::test_b\tseconds=1.6",
        "test: tests/test_slow.py::test_small\tseconds=0.5",
    ]


def test_top_limits_each_list(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    code, lines, err = _run(tmp_path, capsys, "--top", "1")
    assert code == 0, err
    assert [line.split("\t")[0] for line in lines] == [
        lines[0], "file: tests/test_slow.py", "test: tests/test_slow.py::test_big"]


def test_same_test_in_several_files_adds_up(tmp_path: Path,
                                            capsys: pytest.CaptureFixture) -> None:
    code, lines, err = _run(tmp_path, capsys,
                            texts=("1.00s call t.py::x\n", "2.00s call t.py::x\n"))
    assert code == 0, err
    assert lines[0] == "total: seconds=3.0 setup=0.0 call=3.0 teardown=0.0 tests=1"


def test_no_duration_line_is_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    code, lines, err = _run(tmp_path, capsys, texts=("===== 3 passed in 1.00s =====\n",))
    assert (code, lines) == (1, [])
    assert err.startswith("error: no ")


def test_unreadable_file_is_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    code = pytest_durations.main([str(tmp_path / "missing.txt")])
    out, err = capsys.readouterr()
    assert (code, out) == (1, "")
    assert err.startswith("error: cannot read ")
