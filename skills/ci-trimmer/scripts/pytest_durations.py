#!/usr/bin/env python3
"""Sum pytest `--durations` output by phase, by file, and by test.

Reads the output of pytest run with `--durations=0 --durations-min=0` from one
or more files and adds up every `<seconds>s <setup|call|teardown> <nodeid>`
line (the same node id in several files, e.g. shards, adds up). Output
(exit 0), seconds with one decimal:

    total: seconds=<s> setup=<s> call=<s> teardown=<s> tests=<n>
    file: <path>	seconds=<s>	tests=<n>	avg=<s>
    test: <nodeid>	seconds=<s>

`file:` lines (the part of the node id before `::`) come longest total first,
`test:` lines (setup + call + teardown of one node id) longest first, ties by
name; each list keeps the first `--top` entries (default 20). A file that
cannot be read, or no duration line in any file, prints `error: <reason>` on
stderr and exits 1.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

DURATION_LINE = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s+(setup|call|teardown)\s+(\S.*?)\s*$")
PHASES = ("setup", "call", "teardown")


class DurationsError(Exception):
    """The input cannot be read or holds no duration line."""


def parse(texts: list[str]) -> dict[str, dict[str, float]]:
    """Return {nodeid: {phase: seconds}} from pytest --durations output."""
    tests: dict[str, dict[str, float]] = defaultdict(lambda: dict.fromkeys(PHASES, 0.0))
    for text in texts:
        for line in text.splitlines():
            match = DURATION_LINE.match(line)
            if match:
                seconds, phase, nodeid = match.groups()
                tests[nodeid][phase] += float(seconds)
    return dict(tests)


def summarize(tests: dict[str, dict[str, float]], top: int) -> list[str]:
    """Return the output lines for the parsed durations."""
    phase_totals = {phase: sum(t[phase] for t in tests.values()) for phase in PHASES}
    per_test = {nodeid: sum(phases.values()) for nodeid, phases in tests.items()}
    files: dict[str, list[float]] = defaultdict(list)
    for nodeid, seconds in per_test.items():
        files[nodeid.split("::", 1)[0]].append(seconds)
    lines = [f"total: seconds={sum(per_test.values()):.1f} "
             + " ".join(f"{phase}={phase_totals[phase]:.1f}" for phase in PHASES)
             + f" tests={len(tests)}"]
    ranked_files = sorted(files.items(), key=lambda item: (-sum(item[1]), item[0]))
    for path, durations in ranked_files[:top]:
        total = sum(durations)
        lines.append(f"file: {path}\tseconds={total:.1f}\ttests={len(durations)}"
                     f"\tavg={total / len(durations):.1f}")
    ranked_tests = sorted(per_test.items(), key=lambda item: (-item[1], item[0]))
    for nodeid, seconds in ranked_tests[:top]:
        lines.append(f"test: {nodeid}\tseconds={seconds:.1f}")
    return lines


def read_inputs(paths: list[str]) -> list[str]:
    """Return the text of each file, or raise DurationsError."""
    texts = []
    for path in paths:
        try:
            texts.append(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError as error:
            raise DurationsError(f"cannot read {path}: {error}") from None
    return texts


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be an integer >= 1")
    return number


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--top", type=_positive, default=20,
                        help="entries per list (default 20)")
    parser.add_argument("files", nargs="+", help="pytest output files")
    args = parser.parse_args(argv)
    try:
        tests = parse(read_inputs(args.files))
        if not tests:
            raise DurationsError("no `<seconds>s <setup|call|teardown> <nodeid>` line found; "
                                 "run pytest with --durations=0 --durations-min=0")
    except DurationsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("\n".join(summarize(tests, args.top)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
