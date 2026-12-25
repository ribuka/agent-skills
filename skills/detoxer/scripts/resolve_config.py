#!/usr/bin/env python3
"""Resolve the detoxer settings and print them.

`config.conf` (tracked) holds every default; `config.local.conf` beside it
(git-ignored, optional) overrides single keys. Both files hold `KEY=value`
lines; blank lines and lines starting with `#` are skipped, key and value are
trimmed, and the value is taken literally. An unknown key, a duplicate key, an
empty value, a line without `=`, or an invalid value is an error naming the
file and line, except for SCAN_WINDOW_DAYS, whose empty value means no
window (JSON null).

Output (exit 0): one `KEY=value` line per setting, in a fixed order, or with
--json an object {KEY: {"value": ..., "source": <file path>}}. Without --json,
when IMPLEMENT_FILED_ISSUES is true, one more line follows:
`IMPLEMENT_GUIDE=<absolute path>`, the reference file (`/`-separated) on how to
implement with the chosen IMPLEMENT_WITH. It is not a config key. Exit 1 with
`error: ...` on stderr when a file is unreadable or invalid.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

INTEGER_KEYS = ("MAX_ISSUES_PER_RUN", "SCAN_WINDOW_DAYS")
EMPTY_ALLOWED_KEYS = ("SCAN_WINDOW_DAYS",)
BOOLEAN_KEYS = ("CONFIRM_BEFORE_PUBLISH", "IMPLEMENT_FILED_ISSUES")
CHOICE_KEYS = {
    "IMPLEMENT_WITH": ("new-session", "orca"),
}
CONFIG_KEYS = ("MAX_ISSUES_PER_RUN", "SCAN_WINDOW_DAYS", "ISSUE_LABEL",
               "CONFIRM_BEFORE_PUBLISH", "IMPLEMENT_FILED_ISSUES", "IMPLEMENT_WITH")
CONFIG_FILES = ("config.conf", "config.local.conf")
SKILL_DIR = Path(__file__).resolve().parent.parent
REFERENCES_DIR = SKILL_DIR / "references"


class ConfigError(Exception):
    """A config file is unreadable or invalid."""


def _check_value(key: str, value: str, where: str) -> None:
    """Raise ConfigError when the value does not fit the key's type."""
    if key in INTEGER_KEYS and not (value.isascii() and value.isdecimal() and int(value) >= 1):
        allowed = "an integer >= 1 or empty" if key in EMPTY_ALLOWED_KEYS else "an integer >= 1"
        raise ConfigError(f"{where}: {key}={value} is not {allowed}")
    if key in BOOLEAN_KEYS and value not in ("true", "false"):
        raise ConfigError(f"{where}: {key}={value} is not true or false")
    if key in CHOICE_KEYS and value not in CHOICE_KEYS[key]:
        raise ConfigError(f"{where}: {key}={value} is not one of {' | '.join(CHOICE_KEYS[key])}")


def read_config_file(path: Path) -> dict[str, str]:
    """Validate the whole file and return its KEY=value pairs."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path}: cannot read: {error}") from None
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        where = f"{path}: line {number}"
        if not sep:
            raise ConfigError(f"{where}: expected KEY=value")
        if key not in CONFIG_KEYS:
            raise ConfigError(f"{where}: unknown key: {key}")
        if key in values:
            raise ConfigError(f"{where}: duplicate key: {key}")
        if not value and key not in EMPTY_ALLOWED_KEYS:
            raise ConfigError(f"{where}: empty value for {key}")
        if value:
            _check_value(key, value, where)
        values[key] = value
    return values


def load_config(skill_dir: Path) -> dict[str, tuple[str, str]]:
    """Return {KEY: (value, source path)} from config.conf, then config.local.conf."""
    resolved: dict[str, tuple[str, str]] = {}
    for name in CONFIG_FILES:
        path = skill_dir / name
        if name != CONFIG_FILES[0] and not (path.exists() or path.is_symlink()):
            continue
        for key, value in read_config_file(path).items():
            resolved[key] = (value, str(path))
    missing = [key for key in CONFIG_KEYS if key not in resolved]
    if missing:
        raise ConfigError(f"{skill_dir / CONFIG_FILES[0]}: missing keys: {', '.join(missing)}")
    return {key: resolved[key] for key in CONFIG_KEYS}


def _typed(key: str, value: str) -> bool | int | str | None:
    """Convert a validated value to its JSON type."""
    if key in EMPTY_ALLOWED_KEYS and not value:
        return None
    if key in INTEGER_KEYS:
        return int(value)
    if key in BOOLEAN_KEYS:
        return value == "true"
    return value


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="emit JSON with each value's source")
    opts = parser.parse_args()
    try:
        resolved = load_config(SKILL_DIR)
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if opts.json:
        print(json.dumps({key: {"value": _typed(key, value), "source": source}
                          for key, (value, source) in resolved.items()},
                         ensure_ascii=False, indent=2))
    else:
        for key, (value, _source) in resolved.items():
            print(f"{key}={value}")
        if resolved["IMPLEMENT_FILED_ISSUES"][0] == "true":
            guide = REFERENCES_DIR / f"implement-{resolved['IMPLEMENT_WITH'][0]}.md"
            print(f"IMPLEMENT_GUIDE={guide.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
