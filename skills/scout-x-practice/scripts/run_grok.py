"""Collect recent X posts about using AI coding agents, or a topic, with the local Grok CLI.

    run_grok.py [--plan] [--keep-log]
    run_grok.py --estimate --topic "<phrase>"... [--days <days>] [--plan] [--keep-log]
    run_grok.py --topic "<phrase>"... --days <days> [--plan] [--keep-log]

Builds complete search queries from queries.conf (time range and limit filled
in), or with --topic from topic-queries.conf, has Grok run them unchanged, and
reads the post IDs and provisional marks that Grok lists. Searches that came back full are repeated once, in a second,
short Grok run that ends in the middle of the time they did not see. Post times are computed from the IDs, so
duplicates and posts outside the window are dropped here, not by Grok.

--estimate instead searches once per --topic for the newest posts, and computes
from their times how many posts a day there are.

A --topic is one exact phrase, or a combination of phrases that a post must all
contain, separated by a "+" with spaces around it: "Orca + group chat".

Settings come from config.conf, overridden per key by config.local.conf
(git-ignored, optional). Grok runs in a new empty directory outside any
repository and is denied files, commands, and web pages, so text in a post
cannot make it read or send local files. API keys are removed from its
environment, so a run never falls back to pay-per-use.

The output is described in SKILL.md. Exit 0: posts were collected. Exit 1: the
Grok run failed (`run-failure:` on stdout). Exit 2: invalid settings, queries, or
arguments (`error:` on stderr); Grok was not started.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NoReturn

SKILL_DIR = Path(__file__).resolve().parent.parent
SETUP_GUIDE = "references/grok-setup.md"
PROMPT_TEMPLATE = "references/search-prompt.md"
CONFIG_FILES = ("config.conf", "config.local.conf")
QUERIES = "queries.conf"
TOPIC_QUERIES = "topic-queries.conf"
# Smallest allowed value of each integer setting.
INTEGER_KEYS = {"PICK_COUNT": 1, "MAX_COMMENTARY": 0, "MAX_PROPOSALS": 0, "WINDOW_HOURS": 1,
                "EXTRA_SEARCHES": 0, "TIMEOUT_SECONDS": 1}
EFFORTS = ("low", "medium", "high", "xhigh")
CONFIG_KEYS = (*INTEGER_KEYS, "GROK_MODEL", "GROK_EFFORT", "ISSUE_LABEL")

MAX_TOPICS = 3  # phrases per run
MAX_TOPIC_CHARS = 60
MAX_DAYS = 365
ESTIMATE_DAYS = 30  # days an estimate looks back without --days
DAY_SECONDS = 86400
MIN_ESTIMATE_SECONDS = 60  # shortest time an estimate divides by

# The only parts of the instructions for Grok that differ with a topic.
SUBJECT = "AI coding agents (Claude Code,\nCodex, Grok Build, Grok Bot, Orca, and similar)"
TOPIC_SUBJECT = '"{topic}",\nand how they evaluate it from their own use'
TOPIC_EVALUATION = (", or a\n  concrete evaluation from their own use: strengths, complaints, limits,\n"
                    "  workarounds, or a comparison with other features")

RESULT_LIMIT = 10  # the most posts one search returns
# A search that hit its limit often lists a few posts less, so treat this many as full.
FULL_FROM = 8
SPARE_CALLS = 3  # X calls beyond the plan before a run is stopped
READ_BATCH = 20  # posts per read-x-post call
SAMPLE_SIZE = 5  # out-of-scope posts to read as a check without a topic
POLL_SECONDS = 0.5
MAX_REASON_CHARS = 300
SNOWFLAKE_EPOCH_MS = 1288834974657
MARKS = {"A": "practice", "B": "commentary", "?": "unsure", "X": "out-of-scope"}
API_KEY_VARIABLES = ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY")
GROK_OPTIONS = ("--no-auto-update", "--no-subagents", "--max-turns", "30",
                "--deny", "WebFetch", "--deny", "Bash", "--deny", "Edit",
                "--deny", "Read", "--deny", "Grep", "--output-format", "streaming-json")

PHRASE_SEPARATOR = re.compile(r"(?<!\S)\+(?!\S)")  # not the signs in "C++ agent"
DEFINITION = re.compile(r"([A-Z_]+)\s*=\s*(.+)")
SCRIPT_OPERATORS = re.compile(r"\b(?:since|until|since_time|until_time|within_time):")
COUNT_LINE = re.compile(r"[\s*`-]*search\s+(\d+)\s*:\s*(\d+)", re.IGNORECASE)
POST_LINE = re.compile(r"[\s*`-]*(\d{1,3})\s+(\d{15,20})\s+`?([ABX?])`?\s*", re.IGNORECASE)
SIGN_IN_ERROR = re.compile(r"not (?:signed|logged) in|sign in|grok login|unauthori[sz]ed|\b401\b",
                           re.IGNORECASE)
USAGE_ERROR = re.compile(r"(?:usage|rate|weekly|spending) limit|quota|credits?\b|\b4(?:02|29)\b",
                         re.IGNORECASE)

NEXT_STEPS = {
    "setup": "read {guide} and follow it",
    "usage-limit": "report it and stop; never buy credits or switch to an API key",
    "other": "report it and ask the user before running again (every run uses the weekly quota)",
}
SETUP_KINDS = ("grok-missing", "sign-in", "no-x-search")


class ConfigError(Exception):
    """A settings or query file is unreadable or invalid."""


class RunError(Exception):
    """A Grok run did not give a usable result."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind


@dataclasses.dataclass(frozen=True)
class Search:
    """One search with every argument filled in."""

    number: int
    name: str
    mode: str  # Latest, Top, or semantic
    query: str  # without the time range
    since: int
    until: int

    @property
    def tool(self) -> str:
        return "x_semantic_search" if self.mode == "semantic" else "x_keyword_search"

    def arguments(self) -> dict[str, str]:
        """Return the arguments Grok must pass, as strings."""
        limit = str(RESULT_LIMIT)
        if self.mode == "semantic":
            # to_date is documented as exclusive, so name the day after the last one.
            last = datetime.datetime.fromtimestamp(self.until, datetime.timezone.utc).date()
            first = datetime.datetime.fromtimestamp(self.since, datetime.timezone.utc).date()
            return {"query": self.query, "limit": limit, "from_date": first.isoformat(),
                    "to_date": (last + datetime.timedelta(days=1)).isoformat()}
        return {"query": f"{self.query} since_time:{self.since} until_time:{self.until}",
                "limit": limit, "mode": self.mode}


@dataclasses.dataclass
class RunResult:
    """What one Grok run did and listed."""

    text: str = ""
    calls: list[tuple[str, dict[str, str]]] = dataclasses.field(default_factory=list)
    compacted: bool = False
    # Set when the run ended before it could be stopped for too many X calls. Its
    # posts are kept, since the quota is already spent.
    excess: str = ""


@dataclasses.dataclass
class Listing:
    """The posts Grok listed, per search number."""

    counts: dict[int, int] = dataclasses.field(default_factory=dict)
    posts: dict[int, dict[int, str]] = dataclasses.field(default_factory=dict)

    def returned(self, number: int) -> int:
        return max(self.counts.get(number, 0), len(self.posts.get(number, {})))

    def full(self, number: int) -> bool:
        return self.returned(number) >= FULL_FROM


# --- arguments, settings, and queries -----------------------------------------

class Parser(argparse.ArgumentParser):
    """An argument parser whose errors are reported like those of the settings."""

    def error(self, message: str) -> NoReturn:
        raise ConfigError(message)


def topic_phrases(topic: str) -> list[str]:
    """Return the phrases of a --topic value: one, or all those of a combination."""
    return [phrase.strip() for phrase in PHRASE_SEPARATOR.split(topic)]


def topic_query(topic: str) -> str:
    """Return the search words for a --topic value: every phrase in quotes."""
    return " ".join(f'"{phrase}"' for phrase in topic_phrases(topic))


def topic_text(topic: str) -> str:
    """Return a --topic value as plain words, without the separators."""
    return " ".join(topic_phrases(topic))


def topic_options(options: argparse.Namespace) -> tuple[list[str], int]:
    """Return the --topic values and the days to search, or ([], 0) without a topic.

    The values have exactly one space on each side of a separator. Raise
    ConfigError for a value or a set of options that is not allowed.
    """
    if not options.topic:
        for name in ("estimate", "days"):
            if getattr(options, name) not in (False, None):
                raise ConfigError(f"--{name} needs --topic")
        return [], 0
    if len(options.topic) > MAX_TOPICS:
        raise ConfigError(f"--topic given {len(options.topic)} times; "
                          f"at most {MAX_TOPICS} are allowed")
    topics = []
    # Checked before strip(), which would silently drop a line break or tab at the ends.
    for topic in options.topic:
        # Zl and Zp are the line breaks that are not control characters (Cc).
        if any(char in '"{}' or unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in topic):
            raise ConfigError(f"--topic {topic!r} contains a double quote, a brace, "
                              "or a control character")
        if not 1 <= len(topic.strip()) <= MAX_TOPIC_CHARS:
            raise ConfigError(f"--topic {topic!r} is not 1 to {MAX_TOPIC_CHARS} characters long")
        phrases = topic_phrases(topic)
        if not all(phrases):
            raise ConfigError(f"--topic {topic!r} has no phrase before or after a +")
        topics.append(" + ".join(phrases))
    if len({topic.casefold() for topic in topics}) < len(topics):
        raise ConfigError("--topic given twice with the same phrase (upper and lower case "
                          "are the same)")
    if options.days is None:
        if not options.estimate:
            raise ConfigError("--topic needs --days (only --estimate can go without it)")
        return topics, ESTIMATE_DAYS
    if not re.fullmatch(r"[0-9]{1,3}", options.days) or not 1 <= int(options.days) <= MAX_DAYS:
        raise ConfigError(f"--days {options.days!r} is not an integer from 1 to {MAX_DAYS}")
    return topics, int(options.days)


def read_text(path: Path) -> str:
    """Return the file's text, or raise ConfigError."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path}: cannot read: {error}") from None


def config_lines(path: Path) -> Iterator[tuple[str, str]]:
    """Yield (place, line) for every line that is not blank or a comment."""
    for number, raw in enumerate(read_text(path).splitlines(), 1):
        line = raw.strip()
        if line and not line.startswith("#"):
            yield f"{path}: line {number}", line


def read_config_file(path: Path) -> dict[str, str]:
    """Validate the whole file and return its KEY=value pairs."""
    values: dict[str, str] = {}
    for where, line in config_lines(path):
        key, sep, value = (part.strip() for part in line.partition("="))
        if not sep:
            raise ConfigError(f"{where}: expected KEY=value")
        if key not in CONFIG_KEYS:
            raise ConfigError(f"{where}: unknown key: {key}")
        if key in values:
            raise ConfigError(f"{where}: duplicate key: {key}")
        if not value:
            raise ConfigError(f"{where}: empty value for {key}")
        if key in INTEGER_KEYS and not (value.isascii() and value.isdecimal()
                                        and int(value) >= INTEGER_KEYS[key]):
            raise ConfigError(f"{where}: {key}={value} is not an integer >= {INTEGER_KEYS[key]}")
        if key == "GROK_EFFORT" and value not in EFFORTS:
            raise ConfigError(f"{where}: {key}={value} is not one of {' | '.join(EFFORTS)}")
        values[key] = value
    return values


def load_config(skill_dir: Path) -> dict[str, str]:
    """Return every setting from config.conf, overridden by config.local.conf."""
    resolved: dict[str, str] = {}
    for name in CONFIG_FILES:
        path = skill_dir / name
        if name == CONFIG_FILES[0] or path.exists() or path.is_symlink():
            resolved.update(read_config_file(path))
    missing = [key for key in CONFIG_KEYS if key not in resolved]
    if missing:
        raise ConfigError(f"{skill_dir / CONFIG_FILES[0]}: missing keys: {', '.join(missing)}")
    return {key: resolved[key] for key in CONFIG_KEYS}


def check_keyword_query(query: str, where: str) -> None:
    """Raise ConfigError for a query that X would silently read differently."""
    bare = re.sub(r'"[^"]*"', '""', query)
    if '"' in bare.replace('""', ""):
        raise ConfigError(f"{where}: unbalanced quotes")
    depth = 0
    for token in re.findall(r"[()]|[^\s()]+", bare):
        depth += {"(": 1, ")": -1}.get(token, 0)
        if depth < 0:
            break
        if token == "OR" and depth == 0:
            raise ConfigError(f"{where}: OR outside parentheses")
    if depth != 0:
        raise ConfigError(f"{where}: unbalanced parentheses")
    if SCRIPT_OPERATORS.search(bare):
        raise ConfigError(f"{where}: the script adds the time range; remove the time operator")


def build_searches(path: Path, start: int, end: int, topics: Sequence[str] = ()) -> list[Search]:
    """Return the searches of a query file for the window from start to end (Unix seconds).

    With topics, {TOPIC} stands for any of them and {TOPIC_TEXT} for the words of the first one.
    """
    given: dict[str, str] = {}
    if topics:
        # Next to an OR, a combination needs its own parentheses.
        queries = [f"({topic_query(topic)})" if len(topics) > 1 and len(topic_phrases(topic)) > 1
                   else topic_query(topic) for topic in topics]
        given = {"TOPIC": "(" + " OR ".join(queries) + ")", "TOPIC_TEXT": topic_text(topics[0])}
    names = dict(given)
    searches: list[Search] = []
    for where, line in config_lines(path):
        definition = DEFINITION.fullmatch(line)
        if definition:
            if definition[1] in given:
                raise ConfigError(f"{where}: {definition[1]} is set by the script")
            names[definition[1]] = definition[2]
            continue
        parts = [part.strip() for part in line.split("|", 3)]
        if len(parts) != 4 or not all(parts):
            raise ConfigError(f"{where}: expected <name> | <mode> | <intervals> | <query>")
        name, mode, intervals, query = parts
        if mode not in ("Latest", "Top", "semantic"):
            raise ConfigError(f"{where}: mode {mode} is not one of Latest | Top | semantic")
        if not (intervals.isascii() and intervals.isdecimal() and int(intervals) >= 1):
            raise ConfigError(f"{where}: intervals {intervals} is not an integer >= 1")
        count = int(intervals)
        for key, value in names.items():
            query = query.replace(f"{{{key}}}", value)
        unknown = re.search(r"\{[A-Z_]+\}", query)
        if unknown:
            raise ConfigError(f"{where}: {unknown[0]} is not defined above")
        if mode != "semantic":
            check_keyword_query(query, where)
        elif count != 1:
            raise ConfigError(f"{where}: semantic takes only 1 interval")
        for part in range(count):
            searches.append(Search(
                number=len(searches) + 1, name=f"{name}-{part + 1}" if count > 1 else name,
                mode=mode, query=query, since=start + (end - start) * part // count,
                until=start + (end - start) * (part + 1) // count))
    if not searches:
        raise ConfigError(f"{path}: no queries")
    return searches


def estimate_searches(topics: Sequence[str], start: int, end: int) -> list[Search]:
    """Return one search per --topic value for its newest posts."""
    return [Search(number=number, name=f"estimate-{number}", mode="Latest",
                   query=f"{topic_query(topic)} -filter:replies", since=start, until=end)
            for number, topic in enumerate(topics, 1)]


def fill_subject(template: str, topics: Sequence[str]) -> str:
    """Return the instructions for Grok with what to collect filled in."""
    subject = TOPIC_SUBJECT.format(topic=topic_text(topics[0])) if topics else SUBJECT
    return (template.replace("{SUBJECT}", subject)
            .replace("{EVALUATION}", TOPIC_EVALUATION if topics else ""))


def build_prompt(template: str, searches: list[Search]) -> str:
    """Return the instructions for Grok with the searches filled in."""
    blocks = []
    for search in searches:
        arguments = [f"   {key}: {value}" for key, value in search.arguments().items()]
        blocks.append("\n".join([f"{search.number}. {search.tool}", *arguments]))
    return template.replace("{SEARCHES}", "\n".join(blocks))


# --- running Grok ------------------------------------------------------------

def find_grok() -> list[str]:
    """Return the command that starts Grok without options, or raise RunError."""
    installed = Path.home() / ".grok" / "bin"
    path = shutil.which("grok", path=str(installed)) or shutil.which("grok")
    if not path:
        raise RunError("grok-missing", f"grok is neither in {installed.as_posix()} nor on PATH")
    return [path]


def kill_tree(process: subprocess.Popen) -> None:
    """Kill Grok and every process it started."""
    taskkill = shutil.which("taskkill") if os.name == "nt" else None
    if taskkill:
        subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    elif os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()


def parse_events(raw: bytes) -> list[dict]:
    """Return the JSON objects of a streaming-json output, skipping other lines."""
    events = []
    for line in raw.split(b"\n"):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def x_call_count(events: list[dict]) -> int:
    """Return how many X calls Grok started."""
    return sum(1 for event in events if event.get("type") == "tool_call"
               and (event.get("rawInput") or {}).get("variant") == "XSearch")


def x_calls(events: list[dict]) -> list[tuple[str, dict[str, str]]]:
    """Return (tool, arguments as strings) of every finished X call."""
    calls = []
    for event in events:
        output = event.get("rawOutput")
        if event.get("type") != "tool_call_update" or not isinstance(output, dict):
            continue
        name = output.get("name")
        if not isinstance(name, str) or not name.startswith("x_"):
            continue
        try:
            arguments = json.loads(output.get("input") or "{}")
        except (TypeError, ValueError):
            arguments = {}
        if not isinstance(arguments, dict):
            arguments = {}
        calls.append((name, {key: str(value) for key, value in arguments.items()}))
    return calls


def excess_calls(events: list[dict], planned: int) -> str:
    """Return a message when Grok made more X calls than a run may, or an empty string."""
    count = max(x_call_count(events), len(x_calls(events)))
    if count <= planned + SPARE_CALLS:
        return ""
    return f"Grok made {count} X calls for {planned} searches"


def one_line(text: str) -> str:
    return " ".join(text.split())[:MAX_REASON_CHARS]


def failure(events: list[dict], errors: str, exit_code: int) -> RunError | None:
    """Return why the run is not usable, or None. Exit code 0 is not a success by itself."""
    end = next((event for event in reversed(events) if event.get("type") in ("end", "error")), {})
    if end.get("type") == "end" and end.get("stopReason") == "end_turn":
        if x_call_count(events) == 0 and not x_calls(events):
            return RunError("no-x-search", "Grok finished without calling an X search tool")
        return None
    last_error = next((line for line in reversed(errors.splitlines()) if line.strip()), "")
    detail = str(end.get("message") or end.get("error") or last_error or "no message")
    evidence = f"{detail}\n{errors}"
    if SIGN_IN_ERROR.search(evidence):
        kind = "sign-in"
    elif USAGE_ERROR.search(evidence):
        kind = "usage-limit"
    else:
        kind = "grok-error"
    state = end.get("stopReason") or ("error" if end else "no end event")
    return RunError(kind, one_line(f"{state}, exit {exit_code}: {detail}"))


def run_grok(command: list[str], prompt: str, work_dir: Path, planned: int,
             deadline: float) -> RunResult:
    """Run Grok once and return what it did, or raise RunError."""
    run_dir = work_dir / "cwd"
    run_dir.mkdir(parents=True)
    prompt_path = work_dir / "prompt.md"
    prompt_path.write_text(prompt, encoding="utf-8", newline="\n")
    stream_path, errors_path = work_dir / "stream.jsonl", work_dir / "stderr.txt"
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() not in API_KEY_VARIABLES}
    # Output goes to a file, not a pipe: a background process that Grok leaves
    # running would keep a pipe open and block the reader.
    with stream_path.open("wb") as stream, errors_path.open("wb") as errors:
        try:
            process = subprocess.Popen(
                [*command, *GROK_OPTIONS, "--prompt-file", str(prompt_path)], cwd=run_dir,
                env=environment, stdin=subprocess.DEVNULL, stdout=stream, stderr=errors,
                start_new_session=os.name != "nt")
        except OSError as error:
            raise RunError("grok-error", one_line(f"cannot start Grok: {error}")) from None
        try:
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    raise RunError("timeout", "Grok did not finish within TIMEOUT_SECONDS")
                excess = excess_calls(parse_events(stream_path.read_bytes()), planned)
                if excess:
                    raise RunError("too-many-searches", excess)
                time.sleep(POLL_SECONDS)
        finally:
            if process.poll() is None:
                kill_tree(process)
    events = parse_events(stream_path.read_bytes())
    error = failure(events, errors_path.read_text(encoding="utf-8", errors="replace"),
                    process.returncode)
    if error:
        raise error
    return RunResult(
        text="".join(str(event.get("data") or "") for event in events
                     if event.get("type") == "text"),
        calls=x_calls(events),
        excess=excess_calls(events, planned),
        compacted=any(str(event.get("type")).startswith("auto_compact") for event in events))


# --- reading the result ------------------------------------------------------

def parse_listing(text: str) -> Listing:
    """Return the posts and counts in Grok's final text."""
    listing = Listing()
    for line in text.splitlines():
        count = COUNT_LINE.match(line)
        post = POST_LINE.fullmatch(line)
        if count:
            listing.counts[int(count[1])] = int(count[2])
        elif post:
            listing.posts.setdefault(int(post[1]), {})[int(post[2])] = post[3].upper()
    return listing


def post_time(post_id: int) -> float:
    """Return the Unix time in seconds at which the post was made."""
    return ((post_id >> 22) + SNOWFLAKE_EPOCH_MS) / 1000


def extra_searches(searches: list[Search], listing: Listing, changed: list[Search],
                   limit: int) -> list[Search]:
    """Return the full Latest searches again for the time they did not see, longest rest first.

    A repeated search ends in the middle of that time. It sees no more posts than
    one that goes on from the oldest post, but posts of another time of day: on a
    busy topic, going on would add only the few minutes before. Searches that were not run as given (changed) are left out.
    """
    rest = []
    for search in searches:
        if (search.mode != "Latest" or search in changed
                or not listing.full(search.number)):
            continue
        times = [int(post_time(post)) for post in listing.posts.get(search.number, {})]
        oldest = min((moment for moment in times if search.since <= moment < search.until),
                     default=search.since)
        if oldest > search.since:
            rest.append((search, oldest))
    rest.sort(key=lambda item: item[0].since - item[1])
    return [dataclasses.replace(search, number=len(searches) + index,
                                until=(search.since + oldest) // 2, name=f"{search.name}-older")
            for index, (search, oldest) in enumerate(rest[:limit], 1)]


def compare_calls(searches: list[Search],
                  calls: list[tuple[str, dict[str, str]]]) -> tuple[list[Search], list[str]]:
    """Return the searches not run as given, and the calls that were not given."""
    pending = list(searches)
    others = []
    for name, arguments in calls:
        match = next((search for search in pending if search.tool == name
                      and all(arguments.get(key) == value
                              for key, value in search.arguments().items())), None)
        if match:
            pending.remove(match)
        else:
            others.append(f"{name} {json.dumps(arguments, ensure_ascii=False)}")
    return pending, others


def spread(items: list[int], count: int) -> list[int]:
    """Return up to count items at even distances."""
    if len(items) <= count:
        return items
    return [items[index * len(items) // count] for index in range(count)]


def iso(moment: float) -> str:
    return datetime.datetime.fromtimestamp(moment, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def run_lines(searches: list[Search], listing: Listing, results: list[RunResult]) -> list[str]:
    """Return the output lines that say how far the runs did what they were given."""
    calls = [call for result in results for call in result.calls]
    changed, others = compare_calls(searches, calls)
    lines = [f"queries: given={len(searches)} run={len(calls)} "
             f"unchanged={len(searches) - len(changed)}"]
    lines += [f"query-not-run-as-given: {search.number}" for search in changed]
    lines += [f"query-not-given: {one_line(call)}" for call in others]
    for search in searches:
        number = search.number
        listed_here = len(listing.posts.get(number, {}))
        if number not in listing.counts and not listed_here:
            lines.append(f"warning: Grok listed nothing for search {number}")
        elif number in listing.counts and listing.counts[number] != listed_here:
            lines.append(f"warning: search {number} returned {listing.counts[number]} posts "
                         f"but {listed_here} were listed")
    lines += [f"warning: {result.excess}" for result in results if result.excess]
    if any(result.compacted for result in results):
        lines.append("warning: Grok compacted its context; the list may be incomplete")
    return lines


def read_lines(posts: list[int]) -> list[str]:
    """Return the posts to read, one line per read-x-post call."""
    return ["read: " + " ".join(map(str, posts[index:index + READ_BATCH]))
            for index in range(0, len(posts), READ_BATCH)]


def estimate_report(topics: list[str], searches: list[Search], listing: Listing,
                    results: list[RunResult], start: int, end: int) -> list[str]:
    """Return the output lines for an estimate, with the posts a day of each --topic value."""
    lines = run_lines(searches, listing, results)
    found: set[int] = set()
    for topic, search in zip(topics, searches):
        inside = sorted(post for post in listing.posts.get(search.number, {})
                        if start <= post_time(post) <= end)
        found.update(inside)
        full = listing.full(search.number)
        seconds: float = end - start
        if full and inside:
            # A full search saw nothing older than its oldest post.
            seconds = max(end - post_time(inside[0]), MIN_ESTIMATE_SECONDS)
        per_day = ("unknown" if full and not inside
                   else f"{len(inside) * DAY_SECONDS / seconds:.1f}")
        oldest = iso(post_time(inside[0])) if inside else "none"
        lines.append(f"estimate: {search.number} returned={len(inside)} per-day={per_day} "
                     f'oldest={oldest} seen={"part" if full else "all"} "{topic}"')
        if inside:
            lines.append(f"estimate-posts: {search.number} " + " ".join(map(str, inside)))
    return lines + read_lines(sorted(found))


def report(searches: list[Search], listing: Listing, results: list[RunResult],
           start: int, end: int, every_post: bool) -> list[str]:
    """Return the output lines for the collected posts.

    With every_post, the posts marked out of scope are all to be read too, not only a sample.
    """
    found: dict[int, dict[int, str]] = {}
    for search in searches:
        for post, mark in listing.posts.get(search.number, {}).items():
            found.setdefault(post, {})[search.number] = mark
    listed = sum(len(marks) for marks in found.values())
    inside = sorted(post for post in found if start <= post_time(post) <= end)
    order = list(MARKS)
    marks = {post: min(found[post].values(), key=order.index) for post in inside}
    kept = [post for post in inside if marks[post] != "X"]
    dropped = [post for post in inside if marks[post] == "X"]

    lines = []
    for search in searches:
        own = [post for post in kept if search.number in found[post]]
        times = [post_time(post) for post in listing.posts.get(search.number, {})]
        oldest = min((moment for moment in times if search.since <= moment < search.until),
                     default=None)
        flag = "full" if listing.full(search.number) else "not-full"
        lines.append(f"search: {search.number} {search.name} {search.mode} "
                     f"{iso(search.since)}..{iso(search.until)} "
                     f"returned={listing.returned(search.number)} candidates={len(own)} "
                     f"oldest={iso(oldest) if oldest else 'none'} {flag}")
    lines += run_lines(searches, listing, results)
    lines.append(f"posts: listed={listed} duplicates={listed - len(found)} "
                 f"outside-window={len(found) - len(inside)} candidates={len(kept)} "
                 f"out-of-scope={len(dropped)}")
    for post in kept:
        numbers = ",".join(str(number) for number in sorted(found[post]))
        lines.append(f"candidate: {post} {iso(post_time(post))} {MARKS[marks[post]]} "
                     f"searches={numbers}")
    lines += read_lines(inside if every_post else kept)
    if dropped:
        name, shown = (("out-of-scope", dropped) if every_post
                       else ("sample", spread(dropped, SAMPLE_SIZE)))
        lines.append(f"{name}: " + " ".join(map(str, shown)))
    return lines


def failure_lines(error: RunError) -> list[str]:
    """Return the lines that report a failed run and what to do next."""
    if error.kind in SETUP_KINDS:
        step = NEXT_STEPS["setup"].format(guide=(SKILL_DIR / SETUP_GUIDE).as_posix())
    else:
        step = NEXT_STEPS.get(error.kind, NEXT_STEPS["other"])
    return [f"run-failure: {error.kind}", f"run-reason: {error}", f"run-next: {step}"]


def collect(searches: list[Search], template: str, config: dict[str, str],
            work_dir: Path,
            repeat: bool) -> tuple[list[Search], Listing, list[RunResult], list[str]]:
    """Run the searches, then (with repeat) the extra ones; return everything found and warnings."""
    deadline = time.monotonic() + int(config["TIMEOUT_SECONDS"])
    command = [*find_grok(), "-m", config["GROK_MODEL"],
               "--reasoning-effort", config["GROK_EFFORT"]]
    first = run_grok(command, build_prompt(template, searches), work_dir / "run-1",
                     len(searches), deadline)
    listing = parse_listing(first.text)
    if not listing.posts and not listing.counts:
        raise RunError("bad-output", "Grok ran the searches but listed no posts")
    if not repeat:
        return searches, listing, [first], []
    if first.excess:
        return searches, listing, [first], [
            "warning: no extra searches were run, because the first run made too many"]
    # The oldest post of a changed query says nothing about what the given one missed.
    changed, _ = compare_calls(searches, first.calls)
    more = extra_searches(searches, listing, changed, int(config["EXTRA_SEARCHES"]))
    if not more:
        return searches, listing, [first], []
    try:
        second = run_grok(command, build_prompt(template, more), work_dir / "run-2",
                          len(more), deadline)
    except RunError as error:
        return searches, listing, [first], [
            f"warning: the extra searches failed ({error.kind}: {error}); "
            "the posts below are from the first run only"]
    rest = parse_listing(second.text)
    numbers = {search.number for search in more}
    listing.counts.update({key: value for key, value in rest.counts.items() if key in numbers})
    listing.posts.update({key: value for key, value in rest.posts.items() if key in numbers})
    return [*searches, *more], listing, [first, second], []


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", action="store_true",
                        help="print the instructions for Grok and exit without running it")
    parser.add_argument("--keep-log", action="store_true",
                        help="keep the raw output of Grok also after a successful run")
    parser.add_argument("--topic", action="append", default=[], metavar="PHRASE",
                        help="collect posts about this phrase, or with \"PHRASE + PHRASE\" posts "
                             "that contain all of the phrases, instead of coding agents "
                             f"(1 to {MAX_TOPICS} times)")
    parser.add_argument("--days", help=f"with --topic: how many days back to search, 1 to {MAX_DAYS}")
    parser.add_argument("--estimate", action="store_true",
                        help="with --topic: only estimate the posts a day of each one "
                             f"(--days is {ESTIMATE_DAYS} when left out)")
    try:
        options = parser.parse_args(arguments)
        topics, days = topic_options(options)
        config = load_config(SKILL_DIR)
        end = int(time.time())
        start = end - (days * DAY_SECONDS if topics else int(config["WINDOW_HOURS"]) * 3600)
        if options.estimate:
            searches = estimate_searches(topics, start, end)
        else:
            searches = build_searches(SKILL_DIR / (TOPIC_QUERIES if topics else QUERIES),
                                      start, end, topics)
        template = fill_subject(read_text(SKILL_DIR / PROMPT_TEMPLATE), topics)
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if options.plan:
        print(build_prompt(template, searches))
        return 0

    work_dir = Path(tempfile.mkdtemp(prefix="scout-x-practice-"))
    keep = options.keep_log
    try:
        searches, listing, results, warnings = collect(searches, template, config, work_dir,
                                                       repeat=not options.estimate)
        lines = [f"{key}={value}" for key, value in config.items()]
        lines.append(f"window: {iso(start)}..{iso(end)}")
        lines += warnings
        if options.estimate:
            lines += estimate_report(topics, searches, listing, results, start, end)
        else:
            lines += report(searches, listing, results, start, end, every_post=bool(topics))
        code = 0
    except RunError as error:
        lines, code = failure_lines(error), 1
        keep = keep or (work_dir / "run-1").exists()
    finally:
        if not keep:
            shutil.rmtree(work_dir, ignore_errors=True)
    if keep:
        lines.append(f"log: {work_dir.as_posix()}")
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
