"""Read a Bash command as the simple commands it runs, with quotes respected.

``bash_command.py`` splits on separators without tracking quotes. That is right
for finding a git call wherever it hides, and wrong for a guard that refuses on
a redirect: to it, ``git commit -m "a > b"`` writes a file called ``b``. This
scanner reads quotes, comments, heredocs, redirects, subshells, substitutions,
arithmetic, ``[[ ]]``, arrays, functions and ``case`` the way the shell does, and
nothing more. It does not evaluate: a ``$`` or a wildcard the shell would expand
is left in the word, and one that quoting made literal is encoded (`plain`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Characters quoting makes literal, each encoded so a caller can tell a `*` it
# should expand from one it should not.
_LITERAL = {"$": "\x00", "*": "\x04", "?": "\x05", "[": "\x06"}
_ENCODE = str.maketrans(_LITERAL)
_DECODE = str.maketrans({v: k for k, v in _LITERAL.items()})


def plain(word: str) -> str:
    """``word`` as the text it stands for, its quoted characters decoded."""
    return word.translate(_DECODE)


@dataclass
class Command:
    """One simple command: its words, its output redirects, and its stdin text."""

    words: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    stdin: list[str] = field(default_factory=list)
    piped: bool = False  # its output feeds the next command


@dataclass
class Function:
    """A function definition. Its body runs where it is called, not here."""

    name: str
    body: list


# What `scan` returns: commands in order, with the scope of a subshell or a
# substitution marked, because a `cd` inside one does not outlive it.
OPEN, CLOSE = "(", ")"

KEYWORDS = {"if", "elif", "then", "else", "do", "while", "until", "!", "{", "time"}

# Unquoted braces and commas, until the word they are in is complete.
_BRACE = {"{": "\x01", "}": "\x02", ",": "\x03"}
_BRACES = re.compile(r"\x01([^\x01\x02]*)\x02")
_UNBRACE = str.maketrans({v: k for k, v in _BRACE.items()})


def _expand_braces(text: str) -> list[str]:
    """``a{b,c}`` as ``ab`` and ``ac``. Braces with no comma are plain text."""
    out: list[str] = []
    queue = [text]
    while queue and len(out) + len(queue) < 64:
        item = queue.pop(0)
        match = _BRACES.search(item)
        if not match:
            out.append(item)
            continue
        parts = match[1].split("\x03")
        if len(parts) == 1:
            parts = ["{" + match[1] + "}"]
        queue += [item[: match.start()] + p + item[match.end() :] for p in parts]
    return [item.translate(_UNBRACE) for item in out + queue]


class _Scanner:
    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        self.items: list = []
        # Heredocs wait here for the next newline, which may come after the
        # subshell that opened them has closed.
        self.heredocs: list[tuple[str, bool, bool, Command]] = []

    def run(self, stop: str | None) -> None:
        """Scan up to ``stop`` (`)`, `}` or a backtick), or to the end."""
        s = self.s
        cmd = Command()
        word: list[str] | None = None
        quoted = False  # the current word has quotes, so `"2">f` is not an fd
        redirect: str | None = None
        testing = False  # inside `[[ … ]]`, where `<` and `>` compare
        cases: list[bool] = []  # open `case`s, True while reading a pattern

        def add(text: str) -> None:
            nonlocal word
            if word is None:
                word = []
            word.append(text)

        def at_start() -> bool:
            return all(w in KEYWORDS for w in cmd.words)

        def end_word() -> None:
            nonlocal word, redirect, quoted, testing
            if word is None:
                return
            expanded = _expand_braces("".join(word))
            text = expanded[0]
            word, literal, quoted = None, quoted, False
            if redirect is None:
                if text == "[[" and at_start():
                    testing = True
                elif text == "]]":
                    testing = False
                elif text == "in" and cmd.words[:1] == ["case"]:
                    cases.append(True)
                elif text == "esac" and cases and not cmd.words:
                    cases.pop()
                cmd.words += expanded
            elif redirect in {"<<", "<<-"}:
                self.heredocs.append((plain(text), redirect == "<<-", literal, cmd))
            elif redirect == "<<<":
                cmd.stdin.append(text)
            elif redirect == ">&":
                if not (text.isdigit() or text == "-" or "$" in text):
                    cmd.writes.append(text)
            elif redirect == ">":
                cmd.writes.append(text)
            redirect = None

        def end_command(piped: bool = False) -> None:
            nonlocal cmd, redirect
            end_word()
            redirect = None
            cmd.piped = piped
            waiting = any(owner is cmd for *_, owner in self.heredocs)
            if cmd.words or cmd.writes or cmd.stdin or waiting:
                self.items.append(cmd)
            cmd = Command()

        while self.i < len(s):
            c = s[self.i]
            two = s[self.i : self.i + 2]
            pattern = bool(cases) and cases[-1]
            if c == stop and c != "}" and not pattern:
                self.i += 1
                break
            if c == "\\":
                if two != "\\\n":
                    add(two[1:].translate(_ENCODE))
                    quoted = True
                self.i += 2
            elif c == "'" or two == "$'":
                self.i += len(c if c == "'" else two)
                end = self._single_end(ansi=two == "$'")
                add(s[self.i : end].translate(_ENCODE))
                quoted = True
                self.i = end + 1
            elif c == '"':
                self.i += 1
                add(self._double())
                quoted = True
            elif two == "$(":
                add(self._substitution())
            elif two == "${":
                add(self._parameter())
            elif c == "`":
                self.i += 1
                self._nested("`")
                add("$()")
            elif c == "#" and word is None:
                end = s.find("\n", self.i)
                self.i = len(s) if end < 0 else end
            elif c in " \t":
                end_word()
                self.i += 1
            elif testing and c in "<>()|&;\n":
                end_word()
                self.i += 1
            elif c in "<>" or two == "&>":
                # A bare number touching the operator is the fd it redirects.
                if word is not None and not quoted and "".join(word).isdigit():
                    word = None
                end_word()
                self.i += 1 if c != "&" else 2
                redirect = self._operator("<" if c == "<" else ">")
                if redirect == "(":
                    redirect = None
                    self._nested(")")
                    add("$()")
            elif c == "\n":
                end_command()
                self.i += 1
                self._read_heredocs()
            elif c in ";|&":
                if two == ";;" and cases:
                    cases[-1] = True
                end_command(piped=c == "|" and two != "||")
                self.i += 2 if two in {";;", "||", "&&", "|&"} else 1
            elif c == "(" and pattern:
                self.i += 1  # `(pattern)`
            elif c == "(" and word and word[-1] == "=":
                # `name=(a b)`, handed on as the loop that visits its elements.
                name = "".join(word).rstrip("+=")
                word = None
                self.i += 1
                cmd.words += ["for", name, "in", *self._array()]
                end_command()
            elif c == "(" and word and not cmd.words and self._empty_parens():
                name = "".join(word)
                word = None
                self.i = s.index(")", self.i) + 1
                self._function(name)
            elif two == "((" and word is None and (at_start() or cmd.words == ["for"]):
                close = self._arithmetic_end(self.i)
                if close is None:
                    end_command()
                    self.i += 1
                    self._nested(")")
                else:
                    self.i = close
                    cmd.words.append("$()")
            elif c == "(":
                end_command()
                self.i += 1
                self._nested(")")
            elif c == ")":
                if pattern:  # the end of a `case` pattern
                    cases[-1] = False
                    word, cmd = None, Command()
                else:
                    end_command()
                self.i += 1
            elif c == "}" and stop == "}" and word is None and at_start():
                self.i += 1
                break
            else:
                add(_BRACE.get(c, c))
                self.i += 1
        end_command()

    def _nested(self, close: str) -> None:
        self.items.append(OPEN)
        self.run(close)
        self.items.append(CLOSE)

    def _empty_parens(self) -> bool:
        return self.s[self.i + 1 : self.i + 10].lstrip().startswith(")")

    def _function(self, name: str) -> None:
        """A definition's body, kept aside under its name."""
        while self.s[self.i : self.i + 1].isspace():
            self.i += 1
        opener = self.s[self.i : self.i + 1]
        if opener not in {"{", "("}:
            return
        self.i += 1
        outer, self.items = self.items, []
        self.run("}" if opener == "{" else ")")
        outer.append(Function(name, self.items))
        self.items = outer

    def _array(self) -> list[str]:
        """The words of an array literal, its opening parenthesis consumed."""
        outer, self.items = self.items, []
        self.run(")")
        words = [w for c in self.items if isinstance(c, Command) for w in c.words]
        self.items = outer
        return words

    def _arithmetic_end(self, start: int) -> int | None:
        """The index past the `))` that closes the `((` at ``start``."""
        depth = 0
        for j in range(start, min(len(self.s), start + 4000)):
            depth += {"(": 1, ")": -1}.get(self.s[j], 0)
            if depth == 0:
                return j + 1 if self.s[j - 1] == ")" else None
        return None

    def _operator(self, kind: str) -> str:
        """The redirect at ``self.i``, whose first character is consumed."""
        rest = self.s[self.i : self.i + 2]
        if rest.startswith("("):
            self.i += 1
            return "("
        if kind == "<":
            for op in ("<<", "<-", "<"):
                if rest.startswith(op):
                    self.i += len(op)
                    return "<" + op
            if rest.startswith(("&", ">")):
                self.i += 1
            return "<"
        if rest.startswith("&"):
            self.i += 1
            return ">&"
        if rest.startswith((">", "|")):
            self.i += 1
        return ">"

    def _single_end(self, *, ansi: bool) -> int:
        j = self.i
        if not ansi:
            j = self.s.find("'", j)
            return len(self.s) if j < 0 else j
        while j < len(self.s) and self.s[j] != "'":
            j += 2 if self.s[j] == "\\" else 1
        return min(j, len(self.s))

    def _double(self) -> str:
        """The text of a double-quoted string, opening quote consumed."""
        out: list[str] = []
        s = self.s
        while self.i < len(s) and s[self.i] != '"':
            two = s[self.i : self.i + 2]
            if two[0] == "\\" and len(two) == 2:
                if two[1] in '$"\\`':
                    out.append(two[1].translate(_ENCODE))
                elif two[1] != "\n":
                    out.append(two.translate(_ENCODE))
                self.i += 2
            elif two == "$(":
                out.append(self._substitution())
            elif two == "${":
                out.append(self._parameter())
            elif two[0] == "`":
                self.i += 1
                self._nested("`")
                out.append("$()")
            else:
                out.append("$" if two[0] == "$" else two[0].translate(_ENCODE))
                self.i += 1
        self.i += 1
        return "".join(out)

    def _parameter(self) -> str:
        """A `${…}`, whose default value may hold quotes and braces."""
        start, depth = self.i, 0
        while self.i < len(self.s):
            c = self.s[self.i]
            self.i += 1
            if c == "\\":
                self.i += 1
            depth += {"{": 1, "}": -1}.get(c, 0)
            if c == "}" and depth == 0:
                break
        return self.s[start : self.i]

    def _substitution(self) -> str:
        if self.s.startswith("$((", self.i):
            end = self._arithmetic_end(self.i + 1)
            if end is not None:
                self.i = end
                return "$()"
        self.i += 2
        self._nested(")")
        return "$()"

    def _read_heredocs(self) -> None:
        """Hand each waiting heredoc its body, terminator consumed."""
        waiting, self.heredocs = self.heredocs, []
        for delim, strip, literal, owner in waiting:
            lines: list[str] = []
            while self.i < len(self.s):
                end = self.s.find("\n", self.i)
                end = len(self.s) if end < 0 else end
                line = self.s[self.i : end]
                self.i = end + 1
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line)
            self.i = min(self.i, len(self.s))
            body = "\n".join(lines)
            # An unquoted delimiter leaves `$name` for the shell to expand.
            owner.stdin.append(
                body.translate(_ENCODE)
                if literal
                else body.replace("\\$", _LITERAL["$"])
            )


def scan(text: str) -> list:
    """The simple commands in ``text``, with `OPEN`/`CLOSE` around each subshell."""
    scanner = _Scanner(text)
    scanner.run(None)
    return scanner.items
