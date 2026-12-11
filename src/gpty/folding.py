"""Tool output in the transcript: folded to one line until it is asked for."""

from __future__ import annotations

import json
from functools import cached_property
from itertools import chain

from pygments.token import Keyword, Name, Number, Punctuation, String
from rich.console import RenderableType
from rich.style import Style
from rich.syntax import Syntax
from rich.text import Text

from gpty import icons
from gpty.aurora import CORAL, FAINT, INK, MUTED, Barred, heading
from gpty.rendering import TUI_CODE_THEME, clean

# Highlighting is done on the UI thread; past this, show plain text.
MAX_HIGHLIGHT = 300_000
_NOT_JSON = object()


def _color(token) -> Style:
    return Style(color=TUI_CODE_THEME.get_style_for_token(token).color)


def pretty(value: object) -> Text:
    """Indented JSON, with multi-line strings shown as the lines they are."""
    key, string, number, constant, mark = map(
        _color, (Name.Tag, String.Double, Number, Keyword.Constant, Punctuation))
    out = Text()

    def put(value: object, depth: int) -> None:
        pad = "  " * (depth + 1)
        if isinstance(value, (dict, list)) and value:
            opening, closing = "{}" if isinstance(value, dict) else "[]"
            out.append(opening, mark)
            for index, item in enumerate(value):
                out.append(",\n" if index else "\n", mark)
                out.append(pad)
                if isinstance(value, dict):
                    out.append(clean(json.dumps(item, ensure_ascii=False)), key)
                    out.append(": ", mark)
                    item = value[item]
                put(item, depth + 1)
            out.append(f"\n{pad[2:]}{closing}", mark)
        elif isinstance(value, str) and "\n" in value.rstrip("\n"):
            out.append('"""', mark)
            for line in clean(value).removesuffix("\n").split("\n"):
                out.append(f"\n{pad}{line}" if line else "\n", string)
            out.append(f"\n{pad[2:]}\"\"\"", mark)
        else:
            style = (string if isinstance(value, str) else mark if isinstance(value, (dict, list))
                     else constant if value is None or isinstance(value, bool) else number)
            out.append(clean(json.dumps(value, ensure_ascii=False)), style)

    put(value, 0)
    return out


class Fold:
    """One tool result: a heading to click, and what opens beneath it.

    The heading's cells carry ``meta["fold"]``, the name of what a click does.
    """

    def __init__(self, title: str, text: str, color: str, *, detail: str = "",
                 extras: tuple[RenderableType, ...] = ()) -> None:
        self.title, self.text, self.color = title, text, color
        self.detail, self.extras = detail, extras
        self.open = False
        self.pretty = False

    @cached_property
    def _value(self) -> object:
        try:
            value = json.loads(self.text)
        except (ValueError, RecursionError):
            return _NOT_JSON
        return value if isinstance(value, (dict, list)) else _NOT_JSON

    @property
    def is_json(self) -> bool:
        return self._value is not _NOT_JSON

    def toggle(self) -> None:
        self.open = not self.open

    def toggle_pretty(self) -> None:
        """Switch between the two views of the JSON, opening it if need be."""
        if self.is_json:
            self.pretty = not self.pretty or not self.open
            self.open = True

    def entries(self, *, compact: bool = False) -> tuple[RenderableType, ...]:
        """What to draw. If compact, the heading is one row that is all one control."""
        head = heading(clean(f"{icons.COLLAPSE if self.open else icons.EXPAND} {self.title}"), self.color)
        if self.detail:
            head.append(f"  {self.detail}", FAINT)
        if not self.open:
            size = len(self.text)
            head.append(f"  {size:,} chars" if size < 10_000 else f"  {size // 1000:,}k chars", MUTED)
            error = self._value.get("error") if isinstance(self._value, dict) else None
            if error:
                message = self._value.get("message")
                line = " ".join(clean(f"{error}: {message}" if message else f"{error}").split())
                head.append(f"  {icons.ERROR} {line if len(line) <= 60 else line[:59] + '…'}", CORAL)
        if compact or not self.open:
            # One line means one line, however narrow the pane.
            head.no_wrap, head.overflow = True, "ellipsis"
        head.stylize(Style(meta={"fold": "toggle"}))
        button = Text()
        if self.open and self.is_json:
            button.append(" raw JSON " if self.pretty else " pretty print ", Style(
                color=INK, bgcolor="#32355f", bold=True, meta={"fold": "pretty"}))
            if not compact:
                head.append("  ").append_text(button)
        shown: list[RenderableType] = [self._body()] if self.open else []
        if compact and button:
            shown.insert(0, button)
        barred = (Barred(part, self.color) for part in chain(shown, self.extras))
        return (head, *barred, Text())

    def _body(self) -> RenderableType:
        if not self.is_json or len(self.text) > MAX_HIGHLIGHT:
            return Text(clean(self.text), style=self.color)
        if self.pretty:
            try:
                return pretty(self._value)
            except RecursionError:
                pass
        return Syntax(clean(self.text), "json", theme=TUI_CODE_THEME, word_wrap=True)
