"""LaTeX in Markdown: finds it, typesets it, and remembers its source.

Every cell of a drawn equation carries ``meta["latex"] = (id, source)`` in its
style, so selecting any part of one can copy what was written instead.
"""

from __future__ import annotations

import re
from itertools import count

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderResult
from rich.markdown import Markdown, MarkdownElement
from rich.style import Style
from rich.text import Text

from gpty.latex import LatexError, typeset

COLOR = "#8FE9DC"
MAX_LINES = 200
_HINT = re.compile(r"\$|\\[(\[]|\\begin\{")
_ENVIRONMENT = re.compile(r"\\begin\{((?:equation|align|alignat|gather|multline|eqnarray)\*?)\}")
_FENCE = re.compile(r"\s*(?:>\s*)*(`{3,}|~{3,})")
_ids = count(1)


def _opener(text: str) -> tuple[str, str] | None:
    """What a display equation opens with and what would close it."""
    for opening, closing in (("\\[", "\\]"), ("$$", "$$")):
        if text.startswith(opening):
            return opening, closing
    if found := _ENVIRONMENT.match(text):
        return found[0], f"\\end{{{found[1]}}}"
    return None


def _block(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    if state.sCount[start] - state.blkIndent >= 4:
        return False  # indented code

    def line(number: int) -> str:
        return state.src[state.bMarks[number] + state.tShift[number]:state.eMarks[number]]

    marks = _opener(line(start))
    if marks is None:
        return False
    opening, closing = marks
    last, skip = start, len(opening)
    while (at := line(last).find(closing, skip)) < 0:
        last, skip = last + 1, 0
        if last >= end or last - start > MAX_LINES:
            return False
        if not state.isEmpty(last) and state.sCount[last] < state.blkIndent:
            return False
    rest = line(last)[at + len(closing):].strip()
    if last == start and rest.strip(".,;:"):
        return False  # a sentence that begins with an equation
    if silent:
        return True

    raw = state.getLines(start, last + 1, state.sCount[start], False)
    cut = raw.rfind(closing) + len(closing)
    token = state.push("math_block", "", 0)
    token.block = True
    token.map = [start, last + 1]
    token.content = raw[:cut]
    token.info = raw[:cut] if closing.startswith("\\end") else raw[len(opening):cut - len(closing)]
    if rest.strip(".,;:"):
        state.push("paragraph_open", "p", 1).map = [last, last + 1]
        inline = state.push("inline", "", 0)
        inline.content, inline.map, inline.children = rest, [last, last + 1], []
        state.push("paragraph_close", "p", -1)
    state.line = last + 1
    return True


def _inline(state: StateInline, silent: bool) -> bool:
    src, at = state.src, state.pos
    for opening, closing in (("\\(", "\\)"), ("\\[", "\\]"), ("$$", "$$")):
        if src.startswith(opening, at):
            stop = src.find(closing, at + 2, state.posMax)
            break
    else:
        if src[at] != "$":
            return False
        opening = closing = "$"
        stop = src.find("$", at + 1, state.posMax)
        while stop > 0 and src[stop - 1] == "\\":
            stop = src.find("$", stop + 1, state.posMax)
        # Dollars are more often money and shell variables than mathematics.
        if stop > 0 and (
            at and src[at - 1].isalnum()
            or src[at + 1].isspace() or src[stop - 1].isspace()
            or src[stop + 1:stop + 2].isalnum()
            or "`" in src[at:stop] or "\n" in src[at:stop]
        ):
            return False
    if stop < 0 or not src[at + len(opening):stop].strip():
        return False
    if not silent:
        token = state.push("math_inline", "", 0)
        token.content = src[at:stop + len(closing)]
        token.info = src[at + len(opening):stop]
    state.pos = stop + len(closing)
    return True


def _parser() -> MarkdownIt:
    parser = MarkdownIt().enable("strikethrough").enable("table")
    parser.block.ruler.before(
        "fence", "math_block", _block, {"alt": ["paragraph", "reference", "blockquote", "list"]})
    parser.inline.ruler.before("escape", "math_inline", _inline)
    return parser


_PARSER = _parser()


def _style(raw: str) -> Style:
    return Style(color=COLOR, meta={"latex": (next(_ids), raw)})


def _sentence(tokens: list[Token]) -> None:
    """Turn inline equations into styled text, which Rich already knows how to place."""
    for token in tokens:
        if token.children:
            _sentence(token.children)
        if token.type == "math_inline":
            try:
                drawn = typeset(token.info, inline=True)[0]
            except LatexError:
                drawn = token.content
            token.type = "text"
            token.content = Text(drawn, style=_style(token.content))


def parse(markup: str) -> list[Token] | None:
    """Markdown tokens with the mathematics picked out, or None if there is none."""
    if not _HINT.search(markup):
        return None
    tokens = _PARSER.parse(markup)
    _sentence(tokens)
    return tokens


class MathBlock(MarkdownElement):
    """An equation on rows of its own."""

    def __init__(self, source: str, raw: str, overflow: bool) -> None:
        self.source, self.overflow = source, overflow
        self.style = _style(raw)
        self.raw = raw

    @classmethod
    def create(cls, markdown: Markdown, token: Token) -> MathBlock:
        # Lists and quotes crop their contents, so only the top level may spill.
        overflow = getattr(markdown, "overflow", False) and token.level == 0
        return cls(token.info, token.content, overflow)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        try:
            rows = ["  " + row for row in typeset(self.source)]
            if self.overflow or cell_len(rows[0]) <= options.max_width:
                yield Text("\n".join(rows), style=self.style, no_wrap=True, overflow="ignore")
                return
            text = typeset(self.source, inline=True)[0]
        except LatexError:
            text = self.raw
        yield Text(text, style=self.style, overflow="fold")


def without_open_math(text: str) -> str:
    """Hold a display equation back until all of it has arrived."""
    fence = ""
    closing, opened, at = "", 0, 0
    for line in text.splitlines(keepends=True):
        if fence:
            if line.strip().startswith(fence):
                fence = ""
        elif closing:
            if closing in line:
                closing = ""
            elif not line.strip() and closing == "$$":
                closing = ""  # not an equation after all
        elif found := _FENCE.match(line):
            fence = found[1]
        else:
            start = len(line) - len(line.lstrip())
            marks = _opener(line[start:])
            # The marker itself may be half here.
            if marks is None and line.strip() in ("\\", "$"):
                return text[:at] if at + len(line) == len(text) else text
            if marks and marks[1] not in line[start + len(marks[0]):]:
                closing, opened = marks[1], at
        at += len(line)
    return text[:opened] if closing and len(text) - opened < 4000 else text
