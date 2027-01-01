"""Read a command string by the rules of PowerShell, for block_destructive_commands.py.

`split_commands` splits the text into simple commands, in the order PowerShell runs
them, including the commands inside `{ }`, `( )`, `@( )` and `$( )`. `bind` tells the
parameters of `Remove-Item` and `Set-Location` from their positional arguments.

This reads the original text from the start, separately from the Bash parser in
`hooks/_shared/shell_commands.py`, because the two shells disagree about `\\`, quotes,
and `{ }`. It is not a full PowerShell parser: it knows only what is needed to find
the commands and their arguments.
"""

import re
from typing import NamedTuple

# PowerShell also accepts these dashes (en dash, em dash, horizontal bar).
DASHES = "-\u2013\u2014\u2015"
VARIABLE = re.compile(r"\$(?:\w+(?::\w+)?|\{[^}]*\}|[$?^])")
REDIRECTION = re.compile(r"[1-6*]?>>?(?:&\d)?")
# Statements that end with their block, so that another command may follow it directly.
BLOCK_KEYWORDS = {
    "if",
    "elseif",
    "else",
    "foreach",
    "for",
    "while",
    "do",
    "until",
    "switch",
    "try",
    "catch",
    "finally",
    "trap",
    "function",
    "filter",
    "begin",
    "process",
    "end",
}
# Words before a command that are not its name.
COMMAND_PREFIXES = {".", "return", "throw", "exit"}
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0"}


class SplitError(ValueError):
    """The text cannot be split into words, so PowerShell does not run any of it."""


class Word:
    """One value of a command line.

    Attributes
    ----------
    text : str
        Value without quotes. Variables, expressions, and blocks are left as written.
    quoted : bool
        True when it starts with a quote, so it is never a parameter.
    variable : bool
        True when it contains a variable.
    expression : bool
        True when it contains `( )`, `$( )`, `@( )` or `@{ }`, or is `@name`.
    block : bool
        True when it contains `{ }`.
    """

    def __init__(self, text: str = "") -> None:
        self.text = text
        self.quoted = self.variable = self.expression = self.block = False

    def is_parameter(self) -> bool:
        """Tell whether the word has the form of a parameter, such as `-Force`."""
        return (
            not self.quoted
            and len(self.text) > 1
            and self.text[0] in DASHES
            and not self.text[1].isdigit()
        )

    def rest(self, start: int) -> "Word":
        """Return the same word without its first characters."""
        word = Word(self.text[start:])
        word.variable, word.expression = self.variable, self.expression
        word.block = self.block
        return word


class Command(NamedTuple):
    """One simple command.

    Attributes
    ----------
    arguments : list[list[Word]]
        The name and the arguments. Each is a list because `a, b` is one argument.
    piped : bool
        True when it receives the output of another command.
    alone : bool
        True when it is a statement of its own: not inside brackets, not part of a
        pipeline, and not run depending on another command.
    """

    arguments: list[list[Word]]
    piped: bool
    alone: bool

    @property
    def name(self) -> str:
        """Name of the command in lower case."""
        return self.arguments[0][0].text.lower()

    @property
    def words(self) -> list[str]:
        """The name and every value, as separate strings."""
        return [word.text for argument in self.arguments for word in argument]


class Reader:
    """Read a command string from its start to its end.

    Parameters
    ----------
    text : str
        Command string, whose line ends are all `\\n`.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.at = 0
        self.depth = 0
        self.commands: list[Command] = []

    def starts(self, *prefixes: str) -> bool:
        """Tell whether the text goes on with one of the given strings."""
        return self.text.startswith(prefixes, self.at)

    def skip_to(self, end: str) -> str:
        """Move behind the next `end` and return the text before it."""
        found = self.text.find(end, self.at)
        if found < 0:
            raise SplitError(f"{end!r} is missing")
        skipped = self.text[self.at : found]
        self.at = found + len(end)
        return skipped

    def brackets(self, opening: str, word: Word) -> None:
        """Read the commands inside brackets, and add their source to a word."""
        start = self.at
        self.at += len(opening)
        self.depth += 1
        self.statements("}" if opening[-1] == "{" else ")", opening == "@{")
        self.depth -= 1
        word.text += self.text[start : self.at]
        if opening == "{":
            word.block = True
        else:
            word.expression = True

    def dollar(self, word: Word) -> None:
        """Read `$( )`, a variable, or a plain `$`."""
        if self.starts("$("):
            self.brackets("$(", word)
            return
        match = VARIABLE.match(self.text, self.at)
        word.variable |= match is not None
        word.text += match[0] if match else "$"
        self.at = match.end() if match else self.at + 1

    def expandable(self, end: str, word: Word) -> None:
        """Read the rest of a string in which `$` and backquotes are special."""
        while not self.starts(end) or (end == '"' and self.starts('""')):
            if self.at >= len(self.text):
                raise SplitError(f"{end!r} is missing")
            if self.starts("$"):
                self.dollar(word)
            elif self.starts("`"):
                self.escape(word)
            else:
                word.text += self.text[self.at]
                self.at += 2 if self.starts('""') and end == '"' else 1
        self.at += len(end)

    def escape(self, word: Word) -> None:
        """Read a backquote and the character it escapes."""
        escaped = self.text[self.at + 1 : self.at + 2]
        word.text += ESCAPES.get(escaped, escaped)
        self.at += 2

    def quoted(self, word: Word) -> None:
        """Read a string that starts here."""
        here = re.compile(r"@(['\"])[^\S\n]*\n").match(self.text, self.at)
        if here:
            # The line end before the closing mark may be the one after the opening mark.
            self.at = here.end() - 1
            if here[1] == "'":
                word.text += self.skip_to("\n'@")[1:]
            else:
                self.expandable('\n"@', word)
                word.text = word.text.removeprefix("\n")
        elif self.starts('"'):
            self.at += 1
            self.expandable('"', word)
        else:
            self.at += 1
            word.text += self.skip_to("'")
            while self.starts("'"):
                self.at += 1
                word.text += "'" + self.skip_to("'")

    def word(self, is_name: bool, is_keyword: bool, assignable: bool) -> Word:
        """Read one word.

        Parameters
        ----------
        is_name : bool
            True at the start of a command, where `if(` and `try{` are two words.
        is_keyword : bool
            True after a word of `BLOCK_KEYWORDS`.
        assignable : bool
            True where `=` ends the word, as in `$x=value`.

        Returns
        -------
        Word
            The word.
        """
        word = Word()
        start = self.at
        if self.starts("'", '"') or re.match(r"@['\"]", self.text[self.at : self.at + 2]):
            word.quoted = True
            self.quoted(word)
            # Only an expression such as `'a'.Trim()` goes on behind a string.
            if not re.match(r"\.[A-Za-z]|\[|::", self.text[self.at : self.at + 2]):
                return word
            word.expression = True
        elif self.starts("@(", "@{"):
            self.brackets(self.text[self.at : self.at + 2], word)
        elif re.match(r"@\w", self.text[self.at : self.at + 2]):
            word.expression = True
        while self.at < len(self.text):
            c = self.text[self.at]
            if c.isspace() or c in ";|&,)}>" or self.starts("`\n"):
                break
            if c == "=" and assignable:
                break
            if c in "({":
                separate = is_name or (word.is_parameter() and ":" not in word.text)
                if separate and self.at > start:
                    break
                self.brackets(c, word)
                if c == "{" and is_keyword:
                    break
            elif c == "$":
                self.dollar(word)
            elif c == "`":
                self.escape(word)
            elif c in "'\"":
                self.quoted(word)
            else:
                word.text += c
                self.at += 1
        return word

    def statements(self, closing: str = "", is_table: bool = False) -> None:
        """Read commands up to a closing bracket, or to the end of the text.

        Parameters
        ----------
        closing : str
            The closing bracket, or an empty string for the whole text.
        is_table : bool
            True inside `@{ }`, where every `name = ` starts a new command.
        """
        arguments: list[list[Word]] = []
        before = ""
        comma = redirected = False

        def finish(operator: str) -> None:
            nonlocal arguments, before, comma, redirected
            if arguments:
                linked = before in ("|", "&&", "||") or operator in ("|", "||", "&")
                alone = self.depth == 0 and not linked
                self.commands.append(Command(arguments, before == "|", alone))
            elif operator == "\n" and before in ("|", "&&", "||"):
                return
            arguments, before, comma, redirected = [], operator, False, False

        while True:
            if self.at >= len(self.text):
                if closing:
                    raise SplitError(f"{closing!r} is missing")
                finish("")
                return
            c = self.text[self.at]
            if self.starts("`\n"):
                self.at += 2
            elif c == "\n":
                self.at += 1
                if not comma:
                    finish("\n")
            elif c.isspace():
                self.at += 1
            elif c == "#":
                end = self.text.find("\n", self.at)
                self.at = len(self.text) if end < 0 else end
            elif self.starts("<#"):
                self.skip_to("#>")
            elif c == "<":
                raise SplitError("'<' is not supported")
            elif c in ")}":
                if c != closing:
                    raise SplitError(f"{c!r} is not expected")
                finish("")
                self.at += 1
                return
            elif c in ";|&":
                operator = c * 2 if c != ";" and self.starts(c * 2) else c
                self.at += len(operator)
                # Before a command, `&` only runs it.
                if arguments or operator != "&":
                    finish(operator)
            elif c == ",":
                self.at += 1
                comma = bool(arguments)
            elif redirection := REDIRECTION.match(self.text, self.at):
                self.at = redirection.end()
                redirected = "&" not in redirection[0]
            else:
                first = arguments[0][0] if arguments else None
                head = first.text[:1] if first else c
                assignable = is_table or (head in "$[(" and not (first and first.quoted))
                if c == "=" and assignable:
                    self.at += 1
                    arguments, comma = [], False
                    continue
                is_keyword = (
                    first is not None
                    and not first.quoted
                    and first.text.lower() in BLOCK_KEYWORDS
                )
                word = self.word(first is None, is_keyword, assignable)
                plain = "" if word.quoted else word.text.lower()
                if redirected:
                    redirected = False
                elif comma:
                    arguments[-1].append(word)
                    comma = False
                elif first is None and plain in COMMAND_PREFIXES:
                    pass
                elif len(arguments) == 1 and first.variable and plain == "in":
                    arguments = []  # `foreach ($x in <command>)`
                else:
                    arguments.append([word])
                    # `param( )` has no block; its parentheses end it.
                    is_param = first is not None and first.text.lower() == "param"
                    if (word.block and is_keyword) or (is_param and word.expression):
                        finish("")


class Parameters(NamedTuple):
    """Parameters that a command accepts, each with its aliases.

    Attributes
    ----------
    with_value : dict[str, tuple[str, ...]]
        Parameters that take a value.
    switches : dict[str, tuple[str, ...]]
        Parameters that do not.
    """

    with_value: dict[str, tuple[str, ...]]
    switches: dict[str, tuple[str, ...]]

    def find(self, name: str) -> list[str]:
        """Return the parameters whose name or alias starts with the given text."""
        return [
            parameter
            for parameter, aliases in (self.with_value | self.switches).items()
            if any(n.startswith(name) for n in (parameter, *aliases))
        ]


COMMON = Parameters(
    {
        "erroraction": ("ea",),
        "warningaction": ("wa",),
        "informationaction": ("infa",),
        "progressaction": ("proga",),
        "errorvariable": ("ev",),
        "warningvariable": ("wv",),
        "informationvariable": ("iv",),
        "outvariable": ("ov",),
        "outbuffer": ("ob",),
        "pipelinevariable": ("pv",),
    },
    {
        "verbose": ("vb",),
        "debug": ("db",),
        "whatif": ("wi",),
        "confirm": ("cf",),
        "usetransaction": ("usetx",),
    },
)
REMOVE_ITEM = Parameters(
    {
        "path": (),
        "literalpath": ("pspath", "lp"),
        "filter": (),
        "include": (),
        "exclude": (),
        "credential": (),
        "stream": (),
    },
    {"recurse": (), "force": ()},
)
SET_LOCATION = Parameters(
    {"path": (), "literalpath": ("pspath", "lp"), "stackname": ()}, {"passthru": ()}
)


class Bound(NamedTuple):
    """Arguments of a command, told apart.

    Attributes
    ----------
    targets : list[tuple[Word, bool]]
        Values of `-Path`, `-LiteralPath`, and the position, each with whether it is
        from `-LiteralPath`.
    switches : set[str]
        Full names of the parameters without a value that were given.
    unknown : list[str]
        Parameters that PowerShell cannot resolve, as written but with `-` as dash.
    """

    targets: list[tuple[Word, bool]]
    switches: set[str]
    unknown: list[str]


def resolve(name: str, own: Parameters) -> str | None:
    """Find the parameter that a possibly abbreviated name stands for.

    Parameters
    ----------
    name : str
        Name in lower case, without the dash.
    own : Parameters
        Parameters of the command other than the common ones.

    Returns
    -------
    str or None
        Full name in lower case, or None when it is unknown or ambiguous.
    """
    for parameters in (own, COMMON):
        for full, aliases in (parameters.with_value | parameters.switches).items():
            if name == full or name in aliases:
                return full
    found = own.find(name) or COMMON.find(name)
    return found[0] if len(found) == 1 else None


def bind(command: Command, own: Parameters) -> Bound:
    """Tell parameters, their values, and positional arguments apart.

    Parameters
    ----------
    command : Command
        Command to read.
    own : Parameters
        Parameters of the command other than the common ones.

    Returns
    -------
    Bound
        The arguments, told apart.
    """
    bound = Bound([], set(), [])
    rest = command.arguments[1:]
    while rest:
        argument, rest = rest[0], rest[1:]
        first = argument[0]
        if first.text == "--" and not first.quoted:
            bound.targets.extend((word, False) for a in rest for word in a)
            break
        if not first.is_parameter():
            bound.targets.extend((word, False) for word in argument)
            continue
        name, colon, value = first.text[1:].partition(":")
        full = resolve(name.lower(), own)
        if full is None:
            bound.unknown.append("-" + first.text[1:])
        values = argument[1:]
        if value:
            values = [first.rest(len(name) + 2), *values]
        takes_value = full in own.with_value or full in COMMON.with_value
        # `-Path: full` is the same as `-Path full`, also for a switch.
        if not value and (colon or takes_value):
            if rest and (colon or not rest[0][0].is_parameter()):
                values, rest = rest[0], rest[1:]
        if full in ("path", "literalpath"):
            bound.targets.extend((word, full == "literalpath") for word in values)
        elif full is not None and not takes_value:
            bound.switches.add(full)
    return bound


def split_commands(text: str) -> list[Command]:
    """Split a command string into the simple commands PowerShell runs.

    Parameters
    ----------
    text : str
        Command string.

    Returns
    -------
    list[Command]
        Commands in the order they run; those inside brackets come before the
        command that contains them.

    Raises
    ------
    SplitError
        If a quote or a bracket is not closed, or a word starts with `<`.
    """
    reader = Reader(text.replace("\r\n", "\n").replace("\r", "\n"))
    reader.statements()
    return reader.commands
