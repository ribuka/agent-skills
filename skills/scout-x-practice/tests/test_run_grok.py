"""Tests for scout-x-practice's run_grok.py with a fake Grok and made-up posts.

Run with: uv run --no-project --with pytest -m pytest <skill-dir>/tests
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "run_grok.py"
DOCS = (SKILL_DIR / "SKILL.md", *(SKILL_DIR / "references").glob("*.md"))
START, END = 1_800_000_000, 1_800_086_400  # 24 hours

spec = importlib.util.spec_from_file_location("run_grok", SCRIPT)
run_grok = importlib.util.module_from_spec(spec)
sys.modules["run_grok"] = run_grok  # dataclasses looks the module up
spec.loader.exec_module(run_grok)

# Plays back run-<n>.json: {"events": [...], "stderr": str, "exit": int, "hang": bool}
FAKE_GROK = '''
import json, os, sys, time
from pathlib import Path
here = Path(__file__).parent
number = len(list(here.glob("seen-*.json"))) + 1
prompt = Path(sys.argv[sys.argv.index("--prompt-file") + 1])
(here / f"seen-{number}.json").write_text(json.dumps({
    "args": sys.argv[1:], "prompt": prompt.read_text(encoding="utf-8"),
    "cwd": os.getcwd(), "cwd_files": os.listdir("."),
    "keys": [key for key in os.environ if "XAI_API_KEY" in key.upper()]}), encoding="utf-8")
run = json.loads((here / f"run-{number}.json").read_text(encoding="utf-8"))
print("not json")
for event in run["events"]:
    print(json.dumps(event), flush=True)
sys.stderr.write(run.get("stderr", ""))
sys.stderr.flush()
if run.get("hang"):
    time.sleep(60)
sys.exit(run.get("exit", 0))
'''


def post_id(moment: float, serial: int = 0) -> int:
    return ((int(moment * 1000) - run_grok.SNOWFLAKE_EPOCH_MS) << 22) + serial


def call_events(tool: str, arguments: dict[str, str]) -> list[dict]:
    return [
        {"type": "tool_call", "toolName": "X search:",
         "rawInput": {"variant": "XSearch", "backend": True}},
        {"type": "tool_call_update", "status": "completed",
         "rawOutput": {"name": tool, "input": json.dumps(arguments, ensure_ascii=False)}},
    ]


def good_run(searches: list, listing: str) -> dict:
    events = [event for search in searches
              for event in call_events(search.tool, search.arguments())]
    # The text arrives in small pieces that do not end at line breaks.
    events += [{"type": "text", "data": listing[index:index + 7]}
               for index in range(0, len(listing), 7)]
    return {"events": [*events, {"type": "end", "stopReason": "end_turn"}]}


def listing_text(posts: dict[int, list[tuple[int, str]]]) -> str:
    lines = []
    for number, marked in posts.items():
        lines.append(f"search {number}: {len(marked)}")
        lines += [f"{number} {post} {mark}" for post, mark in marked]
    return "\n".join(lines) + "\n"


class Fake:
    """A copy of the skill whose Grok plays back prepared runs."""

    def __init__(self, root: Path, grok: Path) -> None:
        self.root = root
        self.grok = grok

    def queries(self, text: str) -> list:
        (self.root / "queries.conf").write_text(text, encoding="utf-8")
        return run_grok.build_searches(self.root / "queries.conf", START, END)

    def local(self, text: str) -> None:
        (self.root / "config.local.conf").write_text(text, encoding="utf-8")

    def runs(self, *runs: dict) -> None:
        for number, run in enumerate(runs, 1):
            (self.grok / f"run-{number}.json").write_text(json.dumps(run), encoding="utf-8")

    def seen(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8"))
                for path in sorted(self.grok.glob("seen-*.json"))]


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    root, grok, temp = tmp_path / "skill", tmp_path / "grok", tmp_path / "temp"
    (root / "references").mkdir(parents=True)
    grok.mkdir()
    temp.mkdir()
    shutil.copy(SKILL_DIR / "config.conf", root)
    shutil.copy(SKILL_DIR / "topic-queries.conf", root)
    shutil.copy(SKILL_DIR / "references" / "search-prompt.md", root / "references")
    (grok / "grok.py").write_text(FAKE_GROK, encoding="utf-8")
    monkeypatch.setattr(run_grok, "SKILL_DIR", root)
    monkeypatch.setattr(run_grok, "find_grok", lambda: [sys.executable, str(grok / "grok.py")])
    monkeypatch.setattr(run_grok, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(run_grok.tempfile, "tempdir", str(temp))
    monkeypatch.setattr(run_grok.time, "time", lambda: END)
    return Fake(root, grok)


def output(capsys: pytest.CaptureFixture[str], code: int, *arguments: str) -> list[str]:
    assert run_grok.main(list(arguments)) == code
    return capsys.readouterr().out.splitlines()


def values(lines: list[str], key: str) -> list[str]:
    return [line[len(key) + 2:] for line in lines if line.startswith(f"{key}: ")]


# --- settings and queries ----------------------------------------------------

def test_tracked_settings_and_queries_are_valid() -> None:
    config = run_grok.load_config(SKILL_DIR)
    assert tuple(config) == run_grok.CONFIG_KEYS
    searches = run_grok.build_searches(SKILL_DIR / "queries.conf", START, END)
    assert [search.number for search in searches] == list(range(1, len(searches) + 1))
    assert len(searches) + int(config["EXTRA_SEARCHES"]) <= 12
    assert all("{" not in search.query for search in searches)


@pytest.mark.parametrize(("text", "message"), [
    ("UNKNOWN=1\n", "unknown key: UNKNOWN"),
    ("PICK_COUNT=2\nPICK_COUNT=2\n", "duplicate key"),
    ("PICK_COUNT\n", "expected KEY=value"),
    ("PICK_COUNT=\n", "empty value for PICK_COUNT"),
    ("PICK_COUNT=0\n", "is not an integer >= 1"),
    ("EXTRA_SEARCHES=-1\n", "is not an integer >= 0"),
    ("GROK_EFFORT=max\n", "is not one of low | medium | high | xhigh"),
])
def test_invalid_settings_stop_before_grok(fake: Fake, capsys: pytest.CaptureFixture[str],
                                           text: str, message: str) -> None:
    fake.local(text)
    assert run_grok.main([]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "config.local.conf: line" in captured.err and message in captured.err
    assert fake.seen() == []


@pytest.mark.parametrize(("line", "message"), [
    ("a | Latest | 1", "expected <name>"),
    ("a | Newest | 1 | x", "mode Newest"),
    ("a | Latest | 0 | x", "intervals 0"),
    ("a | semantic | 2 | x", "semantic takes only 1 interval"),
    ("a | Latest | 1 | {NAMES} x", "{NAMES} is not defined"),
    ("a | Latest | 1 | x OR y", "OR outside parentheses"),
    ('a | Latest | 1 | (x OR "y OR z") OR w', "OR outside parentheses"),
    ("a | Latest | 1 | (x OR y", "unbalanced parentheses"),
    ('a | Latest | 1 | "x', "unbalanced quotes"),
    ("a | Latest | 1 | x since:2027-01-01", "remove the time operator"),
    ("# nothing", "no queries"),
])
def test_invalid_queries_are_rejected(fake: Fake, line: str, message: str) -> None:
    with pytest.raises(run_grok.ConfigError, match=re.escape(message)):
        fake.queries(line + "\n")


def test_searches_are_complete(fake: Fake) -> None:
    searches = fake.queries('WHO = (a OR "b OR c")\n'
                            "split | Latest | 2 | {WHO} x\n"
                            "best | Top | 1 | y\n"
                            "sense | semantic | 1 | how people work: roles\n")
    middle = (START + END) // 2
    assert [(search.name, search.tool, search.arguments()) for search in searches] == [
        ("split-1", "x_keyword_search",
         {"query": f'(a OR "b OR c") x since_time:{START} until_time:{middle}',
          "limit": "10", "mode": "Latest"}),
        ("split-2", "x_keyword_search",
         {"query": f'(a OR "b OR c") x since_time:{middle} until_time:{END}',
          "limit": "10", "mode": "Latest"}),
        ("best", "x_keyword_search",
         {"query": f"y since_time:{START} until_time:{END}", "limit": "10", "mode": "Top"}),
        ("sense", "x_semantic_search",
         {"query": "how people work: roles", "limit": "10",
          "from_date": "2027-01-15", "to_date": "2027-01-17"}),
    ]


def test_plan_prints_the_prompt_without_running_grok(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Latest | 1 | x\n")
    printed = "\n".join(output(capsys, 0, "--plan"))
    assert searches[0].arguments()["query"] in printed
    assert "{SEARCHES}" not in printed
    assert fake.seen() == []


# --- a successful run --------------------------------------------------------

def test_collects_and_reports(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Latest | 2 | x\nb | Top | 1 | y\n")
    early, late = post_id(START + 60), post_id(END - 60)
    old, noise = post_id(START - 60), post_id(START + 120)
    fake.runs(good_run(searches, "Here is the list.\n" + listing_text({
        1: [(early, "?"), (noise, "X")], 2: [(late, "B")], 3: [(early, "A"), (old, "A")]})))
    lines = output(capsys, 0)
    assert "PICK_COUNT=3" in lines and "ISSUE_LABEL=scout-x-practice" in lines
    assert values(lines, "window") == ["2027-01-15T08:00Z..2027-01-16T08:00Z"]
    assert values(lines, "queries") == ["given=3 run=3 unchanged=3"]
    assert values(lines, "posts") == [
        "listed=5 duplicates=1 outside-window=1 candidates=2 out-of-scope=1"]
    # The most promising mark of a post wins, and the posts are in time order.
    assert values(lines, "candidate") == [
        f"{early} 2027-01-15T08:01Z practice searches=1,3",
        f"{late} 2027-01-16T07:59Z commentary searches=2"]
    assert values(lines, "read") == [f"{early} {late}"]
    assert values(lines, "sample") == [str(noise)]
    assert not values(lines, "warning") and not values(lines, "log")
    assert not list(Path(run_grok.tempfile.gettempdir()).iterdir())


def test_grok_starts_restricted_in_an_empty_directory(
        fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XAI_API_KEY", "paid")
    fake.local("GROK_MODEL=grok-next\nGROK_EFFORT=medium\n")
    fake.runs(good_run(fake.queries("a | Latest | 1 | x\n"), "search 1: 0\n"))
    output(capsys, 0)
    [seen] = fake.seen()
    arguments = seen["args"]
    denied = {arguments[index + 1] for index, value in enumerate(arguments) if value == "--deny"}
    assert denied == {"WebFetch", "Bash", "Edit", "Read", "Grep"}
    assert arguments[arguments.index("-m") + 1] == "grok-next"
    assert arguments[arguments.index("--reasoning-effort") + 1] == "medium"
    assert not {"--tools", "--permission-mode", "--allow", "--always-approve"} & set(arguments)
    assert seen["cwd_files"] == [] and seen["keys"] == []


def test_batches_and_sample_sizes(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Top | 1 | x\nb | Top | 1 | y\nc | Top | 1 | z\nd | Top | 1 | w\n")
    marks = {1: "A", 2: "?", 3: "B", 4: "X"}
    fake.runs(good_run(searches, listing_text({
        number: [(post_id(START + number * 100 + index), mark) for index in range(10)]
        for number, mark in marks.items()})))
    lines = output(capsys, 0)
    assert [len(value.split()) for value in values(lines, "read")] == [20, 10]
    [sample] = values(lines, "sample")
    assert len(set(sample.split())) == 5


def test_changed_queries_and_missing_posts_are_reported(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Latest | 1 | x\nb | Latest | 1 | y\nc | Latest | 1 | z\n")
    run = good_run(searches[:1], f"search 1: 4\n1 {post_id(START + 1)} A\nsearch 2: 0\n")
    changed = {**searches[1].arguments(), "query": "y"}
    run["events"] = [*call_events("x_keyword_search", changed), *run["events"]]
    fake.runs(run)
    lines = output(capsys, 0)
    assert values(lines, "queries") == ["given=3 run=2 unchanged=1"]
    assert values(lines, "query-not-run-as-given") == ["2", "3"]
    assert ['"query": "y"' in value for value in values(lines, "query-not-given")] == [True]
    assert values(lines, "warning") == ["search 1 returned 4 posts but 1 were listed",
                                        "Grok listed nothing for search 3"]


# --- extra searches ----------------------------------------------------------

def full(start: float) -> list[tuple[int, str]]:
    return [(post_id(start + index), "A") for index in range(10)]


def test_full_searches_are_repeated_from_the_middle_of_the_unseen_time(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    fake.local("EXTRA_SEARCHES=2\n")
    searches = fake.queries("a | Latest | 1 | x\nb | Latest | 1 | y\nc | Latest | 1 | z\n"
                            "top | Top | 1 | t\nd | Latest | 1 | w\n")
    first = {1: full(START + 1000), 2: full(START + 9000), 3: full(START + 5000),
             4: full(START + 20000), 5: full(START + 30000)[:7]}
    more = [run_grok.dataclasses.replace(searches[1], number=6, until=START + 4500),
            run_grok.dataclasses.replace(searches[2], number=7, until=START + 2500)]
    fake.runs(good_run(searches, listing_text(first)),
              good_run(more, listing_text({6: [(post_id(START + 5), "A")], 7: []})))
    lines = output(capsys, 0)
    # The longest uncovered time comes first; Top and searches below the limit do not count.
    assert more[0].arguments()["query"] in fake.seen()[1]["prompt"]
    assert more[1].arguments()["query"] in fake.seen()[1]["prompt"]
    assert values(lines, "queries") == ["given=7 run=7 unchanged=7"]
    assert [value.split()[1] for value in values(lines, "search") if value.endswith(" full")] == [
        "a", "b", "c", "top"]
    assert "oldest=2027-01-15T10:30Z full" in values(lines, "search")[1]
    assert f"{post_id(START + 5)} 2027-01-15T08:00Z practice searches=6" in values(lines, "candidate")


def test_changed_search_is_not_continued(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Latest | 1 | x\n")
    run = good_run([], listing_text({1: full(START + 1000)}))
    run["events"] = [*call_events("x_keyword_search", {**searches[0].arguments(), "query": "y"}),
                     *run["events"]]
    fake.runs(run)
    lines = output(capsys, 0)
    assert len(fake.seen()) == 1
    assert values(lines, "query-not-run-as-given") == ["1"]


def test_too_many_calls_seen_only_after_the_end_stop_the_extra_run(
        fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    searches = fake.queries("a | Latest | 1 | x\n")
    fake.runs(good_run(searches * 5, listing_text({1: full(START + 1000)})))
    # Grok is over before the first look at its calls.
    popen = run_grok.subprocess.Popen

    def finished(*args: object, **kwargs: object) -> object:
        process = popen(*args, **kwargs)
        process.wait()
        return process

    monkeypatch.setattr(run_grok.subprocess, "Popen", finished)
    lines = output(capsys, 0)
    assert len(fake.seen()) == 1
    assert len(values(lines, "candidate")) == 10
    assert values(lines, "warning") == [
        "no extra searches were run, because the first run made too many",
        "Grok made 5 X calls for 1 searches"]


def test_failed_extra_run_keeps_the_first_result(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = fake.queries("a | Latest | 1 | x\n")
    fake.runs(good_run(searches, listing_text({1: full(START + 1000)})),
              {"events": [{"type": "end", "stopReason": "cancelled"}]})
    lines = output(capsys, 0)
    assert len(values(lines, "candidate")) == 10
    assert ["extra searches failed" in value for value in values(lines, "warning")] == [True]


def test_no_extra_run_when_switched_off(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    fake.local("EXTRA_SEARCHES=0\n")
    fake.runs(good_run(fake.queries("a | Latest | 1 | x\n"), listing_text({1: full(START + 9)})))
    output(capsys, 0)
    assert len(fake.seen()) == 1


# --- a topic -----------------------------------------------------------------

DAY = 86400


@pytest.mark.parametrize(("phrases", "query"), [
    (["Claude Projects"], '("Claude Projects")'),
    ([" Claude Projects ", "Projects in Claude", "a | (b OR c"],
     '("Claude Projects" OR "Projects in Claude" OR "a | (b OR c")'),
    (["Claude Projects", "Orca  +  group chat"],
     '("Claude Projects" OR ("Orca" "group chat"))'),
])
def test_topic_searches_are_complete(fake: Fake, capsys: pytest.CaptureFixture[str],
                                     monkeypatch: pytest.MonkeyPatch, phrases: list[str],
                                     query: str) -> None:
    given: list = []
    build = run_grok.build_prompt
    monkeypatch.setattr(run_grok, "build_prompt",
                        lambda template, searches: given.extend(searches) or build(template, searches))
    output(capsys, 0, "--plan", "--days", "30",
           *(part for phrase in phrases for part in ("--topic", phrase)))
    start, query = END - 30 * DAY, f"{query} -filter:replies"

    def keyword(mode: str, since: int, until: int) -> tuple[str, dict[str, str]]:
        return "x_keyword_search", {"query": f"{query} since_time:{since} until_time:{until}",
                                    "limit": "10", "mode": mode}

    assert [(search.tool, search.arguments()) for search in given] == [
        keyword("Latest", start, start + 10 * DAY),
        keyword("Latest", start + 10 * DAY, start + 20 * DAY),
        keyword("Latest", start + 20 * DAY, END),
        keyword("Top", start, END),
        ("x_semantic_search", {
            "query": "a person who really used Claude Projects tells how they use it, what works, "
                     "what does not, its limits, and workarounds",
            "limit": "10", "from_date": "2026-12-17", "to_date": "2027-01-17"}),
    ]


@pytest.mark.parametrize(("topics", "main", "estimates"), [
    (["Orca + group chat"], '("Orca" "group chat")', ['"Orca" "group chat"']),
    (["Orca + group chat", "Orca bots"], '(("Orca" "group chat") OR "Orca bots")',
     ['"Orca" "group chat"', '"Orca bots"']),
    (["Orca bots"], '("Orca bots")', ['"Orca bots"']),
    ([" a  +  b c + d "], '("a" "b c" "d")', ['"a" "b c" "d"']),
    # A + that touches another character does not separate phrases.
    (["C++ agent"], '("C++ agent")', ['"C++ agent"']),
    (["Notepad++", "a +b", "a ++ b"], '("Notepad++" OR "a +b" OR "a ++ b")',
     ['"Notepad++"', '"a +b"', '"a ++ b"']),
    # Another order of the phrases is not a duplicate.
    (["a + b", "b + a"], '(("a" "b") OR ("b" "a"))', ['"a" "b"', '"b" "a"']),
])
def test_combined_phrases_in_queries(fake: Fake, capsys: pytest.CaptureFixture[str],
                                     topics: list[str], main: str, estimates: list[str]) -> None:
    given = [part for topic in topics for part in ("--topic", topic)]

    def queries(*arguments: str) -> list[str]:
        return [line.split("query: ", 1)[1].split(" -filter:replies since_time:")[0]
                for line in output(capsys, 0, "--plan", *given, *arguments)
                if line.startswith("   query: ") and "since_time:" in line]

    assert queries("--days", "7") == [main] * 4
    assert queries("--estimate") == estimates
    assert fake.seen() == []


def test_combination_is_plain_words_outside_the_keyword_queries(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    given = ["--topic", "Orca  +  group chat", "--topic", "Orca bots"]
    plan = "\n".join(output(capsys, 0, "--plan", *given, "--days", "7"))
    assert 'actually use "Orca group chat",' in plan
    assert "query: a person who really used Orca group chat tells" in plan
    assert " + " not in plan

    searches = run_grok.estimate_searches(["Orca + group chat", "Orca bots"], END - 30 * DAY, END)
    fake.runs(good_run(searches, "search 1: 0\nsearch 2: 0\n"))
    lines = output(capsys, 0, "--estimate", *given)
    assert values(lines, "queries") == ["given=2 run=2 unchanged=2"]
    assert [line.split("seen=all ")[1] for line in values(lines, "estimate")] == [
        '"Orca + group chat"', '"Orca bots"']
    assert 'actually use "Orca group chat",' in fake.seen()[0]["prompt"]


def test_topic_run_reports_like_a_normal_run(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    searches = run_grok.build_searches(fake.root / "topic-queries.conf", END - 7 * DAY, END, ["x"])
    older = run_grok.dataclasses.replace(
        searches[0], number=6, until=(2 * searches[0].since + 5000) // 2)
    fake.runs(good_run(searches, listing_text({
        1: full(END - 7 * DAY + 5000), 2: [], 3: [(post_id(END - 60), "X")], 4: [], 5: []})),
              good_run([older], "search 6: 0\n"))
    lines = output(capsys, 0, "--topic", "x", "--days", "7")
    assert values(lines, "window") == ["2027-01-09T08:00Z..2027-01-16T08:00Z"]
    assert values(lines, "queries") == ["given=6 run=6 unchanged=6"]
    assert len(values(lines, "search")) == 6 and len(values(lines, "candidate")) == 10
    marked_out = post_id(END - 60)
    assert values(lines, "read") == [
        " ".join(str(post) for post, _ in [*full(END - 7 * DAY + 5000), (marked_out, "X")])]
    assert values(lines, "out-of-scope") == [str(marked_out)]
    assert not any(values(lines, key) for key in ("sample", "estimate", "warning"))


def topic_lines(fake: Fake, capsys: pytest.CaptureFixture[str],
                posts: dict[int, list[tuple[int, str]]]) -> list[str]:
    """Return the output of a 7-day main search whose searches listed these posts."""
    fake.local("EXTRA_SEARCHES=0\n")
    searches = run_grok.build_searches(fake.root / "topic-queries.conf", END - 7 * DAY, END, ["x"])
    fake.runs(good_run(searches, listing_text(
        {search.number: posts.get(search.number, []) for search in searches})))
    return output(capsys, 0, "--topic", "x", "--days", "7")


def test_topic_run_reads_every_post_in_the_window(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    kept = [post_id(END - 5 * DAY + index * 1000) for index in range(15)]
    # Between the kept posts in time, and more than a sample or one line would hold.
    dropped = [post_id(END - 5 * DAY + index * 1000 + 500) for index in range(8)]
    outside = post_id(END - 8 * DAY)
    lines = topic_lines(fake, capsys, {
        1: [(post, "A") for post in reversed(kept[:8])],
        2: [(post, "?") for post in kept[8:]],
        3: [(post, "X") for post in reversed(dropped)],
        4: [(dropped[0], "X"), (outside, "X"), (kept[0], "B")]})
    read = [value.split() for value in values(lines, "read")]
    assert [len(line) for line in read] == [20, 3]
    assert [int(post) for line in read for post in line] == sorted([*kept, *dropped])
    assert values(lines, "out-of-scope") == [" ".join(map(str, dropped))]
    assert values(lines, "posts") == [
        "listed=26 duplicates=2 outside-window=1 candidates=15 out-of-scope=8"]
    assert [int(value.split()[0]) for value in values(lines, "candidate")] == kept
    assert not values(lines, "sample")


def test_topic_run_without_out_of_scope_posts(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    post, outside = post_id(END - DAY), post_id(END - 8 * DAY)
    lines = topic_lines(fake, capsys, {1: [(post, "A"), (outside, "X")]})
    assert values(lines, "read") == [str(post)]
    assert not values(lines, "out-of-scope") and not values(lines, "sample")


def test_topic_post_with_different_marks_is_a_candidate_read_once(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    both, dropped = post_id(END - 2 * DAY), post_id(END - DAY)
    lines = topic_lines(fake, capsys, {1: [(both, "X")], 3: [(dropped, "X")], 4: [(both, "A")]})
    assert values(lines, "candidate") == [f"{both} 2027-01-14T08:00Z practice searches=1,4"]
    assert values(lines, "out-of-scope") == [str(dropped)]
    assert values(lines, "read") == [f"{both} {dropped}"]


def test_estimate(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    phrases = ["busy", "quiet", "silent"]
    searches = run_grok.estimate_searches(phrases, END - 30 * DAY, END)
    assert [search.arguments() for search in searches] == [
        {"query": f'"{phrase}" -filter:replies since_time:{END - 30 * DAY} until_time:{END}',
         "limit": "10", "mode": "Latest"} for phrase in phrases]
    busy = [post_id(END - 2 * DAY + index * 60) for index in range(10)]
    quiet = [post_id(END - 20 * DAY), busy[3], post_id(END - 5 * DAY)]
    outside = post_id(END - 31 * DAY)
    fake.runs(good_run(searches, listing_text({
        1: [(post, "X" if post == busy[0] else "A") for post in reversed(busy)],
        2: [(post, "?") for post in [*quiet, outside]], 3: []})))
    lines = output(capsys, 0, "--estimate", *(part for phrase in phrases
                                              for part in ("--topic", phrase)))
    assert "PICK_COUNT=3" in lines
    assert values(lines, "window") == ["2026-12-17T08:00Z..2027-01-16T08:00Z"]
    assert values(lines, "queries") == ["given=3 run=3 unchanged=3"]
    assert values(lines, "estimate") == [
        '1 returned=10 per-day=5.0 oldest=2027-01-14T08:00Z seen=part "busy"',
        '2 returned=3 per-day=0.1 oldest=2026-12-27T08:00Z seen=all "quiet"',
        '3 returned=0 per-day=0.0 oldest=none seen=all "silent"']
    assert values(lines, "estimate-posts") == [
        "1 " + " ".join(map(str, busy)), "2 " + " ".join(map(str, sorted(quiet)))]
    assert values(lines, "read") == [" ".join(map(str, sorted({*busy, *quiet})))]
    assert not any(values(lines, key) for key in ("search", "posts", "candidate", "sample",
                                                  "warning", "log"))
    # The full search is not repeated, although EXTRA_SEARCHES allows it.
    assert len(fake.seen()) == 1


@pytest.mark.parametrize(("moments", "expected"), [
    # A full search without a post in the window.
    ([END - 9 * DAY - index for index in range(10)],
     'returned=0 per-day=unknown oldest=none seen=part "x"'),
    # Less than a minute back to the oldest post counts as one minute.
    ([END - 30 + index for index in range(8)],
     'returned=8 per-day=11520.0 oldest=2027-01-16T07:59Z seen=part "x"'),
])
def test_estimate_of_a_full_search(fake: Fake, capsys: pytest.CaptureFixture[str],
                                   moments: list[int], expected: str) -> None:
    searches = run_grok.estimate_searches(["x"], END - 7 * DAY, END)
    fake.runs(good_run(searches, listing_text({1: [(post_id(moment), "A") for moment in moments]})))
    lines = output(capsys, 0, "--estimate", "--topic", "x", "--days", "7")
    assert values(lines, "estimate") == [f"1 {expected}"]
    assert bool(values(lines, "estimate-posts")) == bool(values(lines, "read")) == (
        "returned=0" not in expected)
    assert len(fake.seen()) == 1


@pytest.mark.parametrize("arguments", [
    ["--estimate"],
    ["--days", "7"],
    ["--topic", "x"],
    ["--topic", "x", "--days", "0"],
    ["--topic", "x", "--days", "366"],
    ["--topic", "x", "--days", "-1"],
    ["--topic", "x", "--days", "1.5"],
    ["--topic", "x", "--days", ""],
    ["--topic", "x", "--days", "9" * 5000],
    ["--estimate", "--topic", "x", "--days", "366"],
    ["--estimate", "--topic", ""],
    ["--estimate", "--topic", "  "],
    ["--estimate", "--topic", "x" * 61],
    ["--estimate", "--topic", 'a "b'],
    ["--estimate", "--topic", "a {b"],
    ["--estimate", "--topic", "a} b"],
    ["--estimate", "--topic", "a\nb"],
    ["--estimate", "--topic", "a\x07b"],
    ["--estimate", "--topic", "a\u2028b"],
    ["--estimate", "--topic", "Claude Projects\n"],
    ["--estimate", "--topic", "\tClaude Projects"],
    ["--estimate", "--topic"],
    ["--topic", "x", "--days"],
    ["--estimate", "--topic", "Claude", "--topic", " cLAUDE "],
    ["--estimate", "--topic", "a", "--topic", "b", "--topic", "c", "--topic", "d"],
    ["--estimate", "--topic", "Orca +"],
    ["--estimate", "--topic", "+ Orca"],
    ["--estimate", "--topic", "a + + b"],
    ["--estimate", "--topic", "+"],
    ["--estimate", "--topic", "a + b", "--topic", "A  +  B"],
    # The separator counts towards the length.
    ["--estimate", "--topic", f"{'x' * 29} + {'y' * 29}"],
])
def test_invalid_arguments_stop_before_grok(
        fake: Fake, capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    fake.queries("a | Latest | 1 | x\n")
    assert run_grok.main(arguments) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ") and captured.err.count("\n") == 1
    assert fake.seen() == []


def test_longest_allowed_arguments(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    output(capsys, 0, "--plan", "--topic", f" {'x' * 60} ", "--days", "365")
    output(capsys, 0, "--plan", "--estimate", "--topic", "x", "--days", "1")
    assert fake.seen() == []


@pytest.mark.parametrize("name", ["TOPIC", "TOPIC_TEXT"])
def test_topic_names_cannot_be_defined(fake: Fake, capsys: pytest.CaptureFixture[str],
                                       name: str) -> None:
    (fake.root / "topic-queries.conf").write_text(f"{name} = x\na | Top | 1 | {{TOPIC}}\n",
                                                  encoding="utf-8")
    assert run_grok.main(["--topic", "x", "--days", "7"]) == 2
    assert f"line 1: {name} is set by the script" in capsys.readouterr().err
    assert fake.seen() == []


def test_topic_changes_only_its_parts_of_the_prompt(
        fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    fake.queries("a | Latest | 1 | x\n")
    template = (fake.root / run_grok.PROMPT_TEMPLATE).read_text(encoding="utf-8")
    parts = [re.escape(part) for part in re.split(r"\{[A-Z]+\}", template.rstrip("\n"))]
    shared = re.compile("(.*)".join(parts), re.DOTALL)
    filled = []
    for arguments in ([], ["--topic", "Claude Projects", "--days", "7"],
                      ["--topic", "Claude Projects", "--estimate"]):
        match = shared.fullmatch("\n".join(output(capsys, 0, "--plan", *arguments)).rstrip("\n"))
        assert match
        filled.append(match.groups())
    normal, main, estimate = filled
    assert len(normal) == 3
    assert "Claude Projects" in main[0] and "Claude Projects" not in normal[0]
    assert normal[2] == "" and main[2]
    assert (main[0], main[2]) == (estimate[0], estimate[2])


# --- failures ----------------------------------------------------------------

CALL = call_events("x_keyword_search", {"query": "x"})
DONE = {"type": "end", "stopReason": "end_turn"}


@pytest.mark.parametrize(("run", "kind", "reads_guide"), [
    ({"events": [], "stderr": "Error: Not signed in\n", "exit": 1}, "sign-in", True),
    ({"events": [{"type": "text", "data": "I cannot search X."}, DONE]}, "no-x-search", True),
    ({"events": [{"type": "error", "message": "You reached your weekly limit"}], "exit": 1},
     "usage-limit", False),
    ({"events": [*CALL, {"type": "end", "stopReason": "cancelled"}]}, "grok-error", False),
    ({"events": CALL}, "grok-error", False),
    ({"events": [*CALL, {"type": "text", "data": "Nothing to say."}, DONE]}, "bad-output", False),
    ({"events": CALL * 5, "hang": True}, "too-many-searches", False),
])
def test_failed_runs(fake: Fake, capsys: pytest.CaptureFixture[str], run: dict, kind: str,
                     reads_guide: bool) -> None:
    fake.queries("a | Latest | 1 | x\n")
    fake.runs(run)
    lines = output(capsys, 1)
    assert values(lines, "run-failure") == [kind]
    assert len(values(lines, "run-reason")) == 1
    [step] = values(lines, "run-next")
    assert (run_grok.SETUP_GUIDE in step) is reads_guide
    [log] = values(lines, "log")
    assert (Path(log) / "run-1" / "stream.jsonl").is_file()
    assert not values(lines, "candidate")


def test_timeout_stops_grok(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    fake.local("TIMEOUT_SECONDS=1\n")
    fake.queries("a | Latest | 1 | x\n")
    fake.runs({"events": CALL, "hang": True})
    started = time.monotonic()
    assert values(output(capsys, 1), "run-failure") == ["timeout"]
    assert time.monotonic() - started < 30


def test_missing_grok_points_to_the_guide(fake: Fake, capsys: pytest.CaptureFixture[str],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    fake.queries("a | Latest | 1 | x\n")

    def missing() -> list[str]:
        raise run_grok.RunError("grok-missing", "not found")

    monkeypatch.setattr(run_grok, "find_grok", missing)
    lines = output(capsys, 1)
    assert values(lines, "run-failure") == ["grok-missing"]
    assert run_grok.SETUP_GUIDE in values(lines, "run-next")[0]
    assert not values(lines, "log")


# --- documents ---------------------------------------------------------------

def test_linked_references_exist() -> None:
    assert (SKILL_DIR / run_grok.SETUP_GUIDE).is_file()
    for doc in DOCS:
        for target in re.findall(r"\]\(([\w./-]+\.md)\)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).is_file(), f"{doc.name}: {target}"


def test_documented_calls_and_settings_exist() -> None:
    text = "\n".join(doc.read_text(encoding="utf-8") for doc in DOCS)
    own = re.findall(r"([^\n]*)~/\.agents/skills/scout-x-practice/scripts/run_grok\.py([^\n`]*)", text)
    assert own
    for before, after in own:
        assert before.rstrip().endswith("uv run --no-project")
        assert set(re.findall(r"--[a-z-]+", after)) <= {
            "--plan", "--keep-log", "--estimate", "--topic", "--days"}
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in skill for key in run_grok.CONFIG_KEYS)


def test_prompt_template_has_one_place_for_the_searches() -> None:
    template = (SKILL_DIR / run_grok.PROMPT_TEMPLATE).read_text(encoding="utf-8")
    assert template.count("{SEARCHES}") == 1
