"""Shared Markdown/Pygments rendering for terminal replies and curses cells."""

from __future__ import annotations

import curses
import io
import os
import sys
from functools import lru_cache

from rich.color import ColorSystem
from rich.console import Console, Group
from rich.style import Style
from rich.syntax import PygmentsSyntaxTheme
from rich.text import Text
from rich.theme import Theme

from gpty.diagrams import DiagramMarkdown
from gpty.mathdown import without_open_math
from gpty.themes import AuroraStyle, AyuDarkStyle
from gpty.transcript import message_entry

CODE_THEME = PygmentsSyntaxTheme(AyuDarkStyle)
TUI_CODE_THEME = PygmentsSyntaxTheme(AuroraStyle)
BODY_STYLE = Style(color="#bfbdb6", bgcolor="#0d1017")
TUI_STYLES = {
    "header": Style(color="#bfbdb6", bgcolor="#0d1017", bold=True),
    "accent": Style(color="#e6b450", bgcolor="#0d1017", bold=True),
    "status": Style(color="#5a6378", bgcolor="#0d1017"),
    "input": Style(color="#bfbdb6", bgcolor="#10141c"),
    "prompt": Style(color="#e6b450", bgcolor="#10141c", bold=True),
    "border": Style(color="#1b1f29", bgcolor="#0d1017"),
    "error": Style(color="#d95757", bgcolor="#0d1017"),
    "warning": Style(color="#ffb454", bgcolor="#0d1017"),
    "info": Style(color="#39bae6", bgcolor="#0d1017"),
}
AYU_THEME = Theme(
    {
        "markdown.text": "#bfbdb6",
        "markdown.paragraph": "#bfbdb6",
        "markdown.em": "italic #f07178",
        "markdown.emph": "italic #f07178",
        "markdown.strong": "bold #f07178",
        "markdown.code": "#f29668 on #171a20",
        "markdown.code_block": "#bfbdb6 on #10141c",
        "markdown.block_quote": "italic #95e6cb on #141821",
        "markdown.link": "#39bae6",
        "markdown.link_url": "underline #39bae6",
        "markdown.item.bullet": "#ffb454",
        "markdown.item.number": "#ffb454",
        "markdown.hr": "#5a6673",
        "markdown.h1.border": "#1b1f29",
        **{f"markdown.h{level}": "bold #aad94c" for level in range(1, 8)},
        "markdown.s": "strike #e6c08a",
        "markdown.table.border": "#39bae6",
        "markdown.table.header": "bold #39bae6",
    }
)

# Markdown inside the Textual workspace. No backgrounds except on code, so prose
# sits directly on whatever pane it is drawn in.
TUI_THEME = Theme(
    {
        "markdown.em": "italic #ff9dc4",
        "markdown.emph": "italic #ff9dc4",
        "markdown.strong": "bold #ffffff",
        "markdown.code": "#ffd27a on #232546",
        "markdown.block_quote": "italic #a3a6c6",
        "markdown.link": "#72d7ff",
        "markdown.link_url": "underline #72d7ff",
        "markdown.item.bullet": "#c8a6ff",
        "markdown.item.number": "#c8a6ff",
        "markdown.hr": "#4a4d78",
        "markdown.h1": "bold #ffd27a",
        "markdown.h1.border": "#4a4d78",
        "markdown.h2": "bold #7df0b4",
        **{f"markdown.h{level}": "bold #72d7ff" for level in range(3, 8)},
        "markdown.s": "strike #7b80a6",
        "markdown.table.border": "#4a4d78",
        "markdown.table.header": "bold #72d7ff",
    }
)


def clean(text):
    return "".join(
        char if char.isprintable() or char in "\n\t" else " " for char in text
    )


def markdown(text):
    # Rich's fenced-code renderer uses Pygments and falls back to text for an
    # absent or unknown language. Never treat replies as Rich console markup.
    return DiagramMarkdown(
        clean(text), code_theme=CODE_THEME, hyperlinks=False, style=BODY_STYLE
    )


def tui_markdown(text, *, overflow=False):
    """Markdown for the Textual workspace; pair with a console using TUI_THEME.

    ``overflow`` is for panes that pan sideways: wide diagrams keep their size.
    """
    return DiagramMarkdown(
        clean(text), code_theme=TUI_CODE_THEME, hyperlinks=False, style="#e8e6f5",
        overflow=overflow, math=True,
    )


def without_open_diagram(text):
    """Hold a diagram or equation back until all of it has arrived; half is noise."""
    text = without_open_math(text)
    start = text.rfind("```mermaid")
    if start != -1 and "\n```" not in text[start:]:
        return text[:start]
    return text


def print_reply(text):
    if sys.stdout.isatty():
        Console(file=sys.stdout, theme=AYU_THEME).print(markdown(text))
    else:
        print(text)


def print_history(history):
    console = Console(file=sys.stdout, theme=AYU_THEME)
    console.print(
        Text(clean(str(history.get("title") or "Conversation")), style="bold")
    )
    for node in history.get("mapping", {}).values():
        message = node.get("message") if isinstance(node, dict) else None
        entry = message_entry(message)
        if entry is None:
            continue
        console.print(Text(clean(f"\n{entry['label']}:"), style="bold"))
        console.print(markdown(entry["text"]))


@lru_cache(maxsize=128)
def transcript_lines(message, width):
    """Cache layout until a message or terminal width changes, not every frame."""
    message = clean(message)
    for prefix in ("gpty: ", "self: "):
        if message.startswith(prefix):
            label_style = (
                TUI_STYLES["accent"] if prefix == "self: " else TUI_STYLES["header"]
            )
            renderable = Group(
                Text(prefix.rstrip(), style=label_style),
                markdown(message[len(prefix) :]),
            )
            break
    else:
        style = TUI_STYLES["status"]
        if message.startswith(("Error:", "Image viewer:")):
            style = TUI_STYLES["error"]
        elif message.startswith(("Setup:", "Not sent:")):
            style = TUI_STYLES["warning"]
        elif message.startswith(("Images ", "Token file loaded.")):
            style = TUI_STYLES["info"]
        renderable = Text(message, style=style)
    console = Console(
        file=io.StringIO(),
        width=max(1, width),
        color_system="truecolor",
        theme=AYU_THEME,
    )
    return console.render_lines(renderable, pad=False)


class CursesStyles:
    """Translate Rich styles to native curses attributes, never ANSI escapes."""

    def __init__(self):
        self.pairs = {}
        self.colors = 0
        self.background = -1
        self.rgb_colors = {}
        self.original_colors = {}
        self.custom_colors = False
        try:
            if "NO_COLOR" not in os.environ and curses.has_colors():
                curses.start_color()
                try:
                    curses.use_default_colors()
                except curses.error:
                    self.background = curses.COLOR_BLACK
                self.colors = curses.COLORS
                self.custom_colors = self.colors >= 256 and curses.can_change_color()
        except curses.error:
            pass

    def restore(self):
        for index, rgb in self.original_colors.items():
            try:
                curses.init_color(index, *rgb)
            except curses.error:
                pass

    def reapply(self):
        for rgb, index in self.rgb_colors.items():
            try:
                curses.init_color(
                    index, *(round(channel * 1000 / 255) for channel in rgb)
                )
            except curses.error:
                pass

    def color_number(self, color, default):
        if color is None or color.is_default:
            return default
        if self.custom_colors:
            rgb = tuple(color.get_truecolor())
            if rgb not in self.rgb_colors:
                index = 16 + len(self.rgb_colors)
                if index < self.colors:
                    try:
                        self.original_colors[index] = curses.color_content(index)
                        curses.init_color(
                            index, *(round(channel * 1000 / 255) for channel in rgb)
                        )
                        self.rgb_colors[rgb] = index
                    except curses.error:
                        self.custom_colors = False
                elif self.rgb_colors:
                    closest = min(
                        self.rgb_colors,
                        key=lambda known: sum((a - b) ** 2 for a, b in zip(known, rgb)),
                    )
                    return self.rgb_colors[closest]
            if rgb in self.rgb_colors:
                return self.rgb_colors[rgb]
        system = ColorSystem.EIGHT_BIT if self.colors >= 256 else ColorSystem.STANDARD
        value = color.downgrade(system).number
        return value % self.colors if value is not None else default

    def attribute(self, style):
        if style is None:
            return 0
        attr = 0
        for enabled, flag in (
            (style.bold, curses.A_BOLD),
            (style.italic, getattr(curses, "A_ITALIC", 0)),
            (style.underline, curses.A_UNDERLINE),
            (style.dim, curses.A_DIM),
            (style.reverse, curses.A_REVERSE),
        ):
            if enabled:
                attr |= flag
        if not self.colors:
            return attr
        foreground = self.color_number(
            style.color, -1 if self.background == -1 else curses.COLOR_WHITE
        )
        background = self.color_number(style.bgcolor, self.background)
        key = (foreground, background)
        if key not in self.pairs:
            pair = len(self.pairs) + 1
            if pair >= curses.COLOR_PAIRS:
                return attr
            try:
                curses.init_pair(pair, foreground, background)
            except curses.error:
                return attr
            self.pairs[key] = pair
        return attr | curses.color_pair(self.pairs[key])


def draw_line(screen, y, segments, styles):
    x = 1
    for segment in segments:
        if segment.control:
            continue
        try:
            screen.addstr(y, x, segment.text, styles.attribute(segment.style))
        except curses.error:
            pass
        x += segment.cell_length
