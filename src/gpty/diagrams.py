"""Mermaid diagrams drawn inline, in place of their fenced source."""

from __future__ import annotations

import re
import textwrap
from functools import lru_cache

import termaid
from markdown_it.token import Token
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderResult
from rich.markdown import CodeBlock, Markdown
from rich.text import Text

from gpty.mathdown import MathBlock, parse

# Replies are untrusted and drawn on the UI thread; past this, show the source.
MAX_SOURCE = 12_000

STYLES = {
    "node": "#8E94E8",
    "label": "#E8E6F5",
    "bold_label": "bold #FFFFFF",
    "italic_label": "italic #E8E6F5",
    "edge": "#72D7FF",
    "linkstyle": "#72D7FF",
    "arrow": "bold #7DF0B4",
    "edge_label": "#FFD27A",
    "subgraph": "#C8A6FF",
    "subgraphstyle": "#C8A6FF",
    "subgraph_label": "bold #C8A6FF",
    "class": "#FF9DC4",
    "nodestyle": "#FF9DC4",
}
SECTIONS = ("#72D7FF", "#FF9DC4", "#7DF0B4", "#FFD27A", "#C8A6FF", "#7FE3D4", "#FFB38A", "#8E94E8")

_INDENTED = re.compile(
    r"^(?P<indent>[ \t]+)```mermaid[^\n]*\n.*?^(?P=indent)```[ \t]*(?:\n|\Z)",
    re.MULTILINE | re.DOTALL,
)
_SIDEWAYS = re.compile(r"^(\s*(?:graph|flowchart)\s+)(?:LR|RL)\b", re.MULTILINE)


def _style(key: str) -> str:
    kind, _, rest = key.partition(":")
    if kind in ("section", "sectionfg"):
        color = SECTIONS[int(rest.partition(":")[0]) % len(SECTIONS)]
        return color if kind == "sectionfg" else f"#0E0D18 on {color}"
    if rest.endswith(":text"):
        return STYLES["subgraph_label" if kind == "subgraphstyle" else "label"]
    return STYLES.get(kind, "")


def _drawing(lines: list, width: int) -> Text:
    """Styled lines padded to one width, so they pan as a single picture."""
    drawing = Text(no_wrap=True, overflow="ignore", end="\n")
    for index, line in enumerate(lines):
        if index:
            drawing.append("\n")
        for chunk in line:
            drawing.append(chunk["text"], style=_style(chunk["style"]))
        used = cell_len("".join(chunk["text"] for chunk in line))
        drawing.append(" " * (width - used))
    return drawing


@lru_cache(maxsize=128)
def draw(source: str, width: int, overflow: bool = False) -> tuple[Text | None, str]:
    """The diagram if it can be drawn within ``width``, else why it cannot.

    With ``overflow`` a diagram too wide for every attempt is drawn anyway, at
    its narrowest, for a pane that can be panned sideways.
    """
    if len(source) > MAX_SOURCE:
        return None, "diagram is too large to draw"
    compact = {"gap": 2, "padding_x": 1, "max_label_width": 14}
    attempts = [(source, {}), (source, compact)]
    if _SIDEWAYS.search(source):
        # Too wide sideways usually still fits top to bottom.
        tall = _SIDEWAYS.sub(r"\1TD", source, count=1)
        attempts += [(tall, {}), (tall, compact)]

    narrowest = None
    narrowest_lines: list = []
    for text, options in attempts:
        try:
            lines = termaid.render_styled(text, **options)["lines"]
        except Exception:  # noqa: BLE001 - any bad diagram falls back to its source
            continue
        if not any(chunk["text"].strip() for line in lines for chunk in line):
            continue
        needed = max(cell_len("".join(chunk["text"] for chunk in line)) for line in lines)
        if narrowest is None or needed < narrowest:
            narrowest, narrowest_lines = needed, lines
        if needed <= width:
            return _drawing(lines, needed), ""
    if narrowest is not None and overflow:
        return _drawing(narrowest_lines, narrowest), ""
    if narrowest is not None:
        return None, f"diagram needs {narrowest} columns; this pane has {width}"
    return None, "diagram could not be drawn"


def _lift(markup: str) -> str:
    """Move Mermaid fences out of list items, where they would be cropped."""
    return _INDENTED.sub(
        lambda match: f"\n{textwrap.dedent(match[0]).rstrip()}\n\n", markup)


class FencedBlock(CodeBlock):
    """A code fence, or the picture it describes when it is Mermaid."""

    overflow = False

    @classmethod
    def create(cls, markdown: Markdown, token: Token) -> FencedBlock:
        block = super().create(markdown, token)
        # Lists and quotes crop their contents, so only a top-level fence may spill.
        block.overflow = getattr(markdown, "overflow", False) and token.level == 0
        return block

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        if self.lexer_name.lower() == "mermaid":
            drawing, problem = draw(str(self.text).rstrip(), options.max_width, self.overflow)
            if drawing is not None:
                yield drawing
                return
            yield Text(problem, style="italic #7B80A6")
        yield from super().__rich_console__(console, options)


class DiagramMarkdown(Markdown):
    """Markdown with Mermaid drawn in. ``overflow`` lets wide diagrams spill right.

    ``math`` typesets LaTeX too.
    """

    elements = {**Markdown.elements, "fence": FencedBlock, "math_block": MathBlock}

    def __init__(
        self, markup: str, *, overflow: bool = False, math: bool = False, **kwargs
    ) -> None:
        self.overflow = overflow
        markup = _lift(markup) if overflow else markup
        super().__init__(markup, **kwargs)
        if math and (tokens := parse(markup)) is not None:
            self.parsed = tokens
