"""Shared terminal workspace, draft attachment picker, and previews."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

from PIL import Image
from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.control import Control
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events, on, work
from textual._compositor import ChopsUpdate, CompositorUpdate
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.geometry import Region, Size
from textual.reactive import var
from textual.screen import ModalScreen, Screen
from textual.strip import Strip
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Button, Input, Label, OptionList, RichLog, Static, TextArea
from textual.widgets.option_list import Option

from gpty import config, debuglog, icons
from gpty.attachments import (
    MAX_IMAGE_BYTES,
    REFERENCE,
    LocalDocument,
    clipboard_copy,
    clipboard_paste,
    image_data,
    load_document,
)
from gpty.aurora import (
    CORAL,
    FAINT,
    GOLD,
    INK,
    MINT,
    MUTED,
    SKY,
    AuroraSky,
    Barred,
    Horizon,
    Nightfall,
    Palette,
    Spinner,
    Wordmark,
    heading,
    night_theme,
    status_text,
    view_tabs,
)
from gpty.chatgpt import THINKING_LEVELS, ChatGPTError, level_label, model_family
from gpty.folding import Fold
from gpty.history import Conversation, Turn, conversations, read, when
from gpty.inline_images import block_rows
from gpty.model_picker import ModelPicker, Selection
from gpty.models import KNOWN_MODELS, family_title
from gpty.rendering import TUI_THEME, clean, tui_markdown, without_open_diagram
from gpty.sourcemap import markdown_between

# Below this many columns there is room for one pane at a time.
COMPACT_WIDTH = 100
NARROW_WIDTH = 56

WORKSPACE_CSS = """
Screen {
    background: $g-ground;
    color: $g-ink;
}
#workspace {
    height: 1fr;
    padding: 0 1;
}
#conversation {
    width: 1fr;
    height: 1fr;
    margin-right: 1;
}
#masthead { height: 1; }
#masthead-gap { width: 1fr; height: 1; }
#new-chat {
    width: auto;
    min-width: 7;
    height: 1;
    border: none;
    background: $g-raised;
    color: $g-accent;
    text-style: bold;
}
#new-chat:hover { background: $g-accent; color: $g-ground; }
/* Buttons the masthead carries only on a phone, which has no keyboard shortcuts. */
#masthead .phone-only {
    display: none;
    width: auto;
    min-width: 0;
    height: 1;
    margin-left: 1;
    border: none;
    background: $g-raised;
    color: $g-accent;
    text-style: bold;
}
#masthead .phone-only:hover { background: $g-accent; color: $g-ground; }
.-compact #masthead .phone-only, .-narrow #masthead .phone-only { display: block; }
/* Herdr's phone app reports a tap one row below where it lands, so on a phone
   each masthead button reaches down a row; its label stays where it was drawn. */
.-compact #masthead, .-narrow #masthead { height: 2; }
.-compact #masthead Button, .-narrow #masthead Button { height: 2; content-align: center top; }
#workspace-title {
    width: auto;
    height: 1;
    padding: 0 1;
    text-style: bold;
}
TranscriptLog {
    height: 1fr;
    padding: 0;
    background: $g-ground;
    scrollbar-size-horizontal: 1;
    scrollbar-corner-color: $g-ground;
    scrollbar-size-vertical: 1;
    scrollbar-color: $g-line;
    scrollbar-color-hover: $g-second;
    scrollbar-color-active: $g-accent;
    scrollbar-background: $g-ground;
    scrollbar-background-hover: $g-ground;
    scrollbar-background-active: $g-ground;
}
TranscriptLog:focus { background-tint: $foreground 0%; }
#composer-wrap {
    height: auto;
    margin-top: 1;
    background: $g-raised;
    layers: default popup;
}
#undo-clear {
    layer: popup;
    dock: right;
    offset-y: 2;
    display: none;
    width: auto;
    min-width: 0;
    height: 1;
    border: none;
    background: $g-select;
    color: $g-bright;
    text-style: bold;
}
#undo-clear:hover { background: $g-accent; color: $g-ground; }
#composer-head { height: 1; }
#composer-title {
    width: 1fr;
    height: 1;
    padding: 0 1;
    color: $g-accent;
    text-style: bold;
}
#model-button, #model-top {
    width: auto;
    min-width: 0;
    height: 1;
    margin-right: 1;
    border: none;
    background: $g-select;
    color: $g-bright;
}
#model-button:hover, #model-top:hover { background: $g-accent; color: $g-ground; }
#run-button {
    min-width: 20;
    height: 1;
    border: none;
    background: $g-accent;
    color: $g-ground;
    text-style: bold;
}
#run-button:hover, #run-button:focus { background: $g-bright; color: $g-ground; }
#run-button.-running { background: $g-coral; }
#composer {
    height: 3;
    border: none;
    background: $g-raised;
    color: $g-ink;
    padding: 0 1;
}
#composer:focus { border: none; background-tint: $foreground 0%; }
#composer .text-area--cursor { background: $g-accent; color: $g-ground; }
#composer .text-area--cursor-line { background: $g-raised; }
#composer .text-area--selection { background: $g-select; }
#composer .text-area--placeholder { color: $g-muted; }
#status {
    width: 1fr;
    height: 1;
    padding: 0 1;
    color: $g-muted;
    text-wrap: nowrap;
    text-overflow: ellipsis;
}
#sidebar {
    width: 31%;
    min-width: 24;
    max-width: 48;
    height: 1fr;
    background: $g-rail;
    border-left: solid $g-line;
    padding: 0 1;
}
/* With room for one pane, the sidebar is a drawer over the conversation. */
.-compact #workspace, .-narrow #workspace { layers: base drawer; }
.-compact #sidebar, .-narrow #sidebar {
    layer: drawer;
    dock: left;
    width: 86%;
    max-width: 48;
    border-left: none;
    border-right: solid $g-accent;
}
#workspace.-overlay #conversation { opacity: 40%; }
#side-toggle {
    display: none;
    width: 5;
    min-width: 5;
    margin-right: 1;
    height: 1;
    border: none;
    background: $g-raised;
    color: $g-accent;
    text-style: bold;
}
#side-toggle:hover { background: $g-accent; color: $g-ground; }
/* Phones and other small terminals: one pane at a time, edge to edge. */
.-compact #workspace, .-narrow #workspace { padding: 0; }
.-compact #conversation, .-narrow #conversation { margin-right: 0; }
.-compact #side-toggle, .-narrow #side-toggle { display: block; }
.-compact #attachment-dialog, .-narrow #attachment-dialog { width: 96%; }
.-compact #workspace-title, .-narrow #workspace-title { display: none; }
.-compact #view-tabs, .-narrow #view-tabs { display: none; }
.-compact Horizon, .-narrow Horizon { display: none; }
.-compact #composer-title, .-narrow #composer-title { display: none; }
.-compact #status, .-narrow #status { display: none; }
.-compact #composer-wrap, .-narrow #composer-wrap { margin-top: 0; }
.-compact #undo-clear, .-narrow #undo-clear { offset-y: 1; }
/* The bottom rows move when a phone's keyboard opens, perhaps mid-tap. */
.-compact #model-button, .-narrow #model-button { display: none; }
.-compact #run-button, .-narrow #run-button { min-width: 0; width: 1fr; }
#model-top { display: none; }
.-compact #model-top, .-narrow #model-top { display: block; }
.-narrow #masthead-gap { display: none; }
.-narrow #model-top { width: 1fr; margin-left: 1; }
#sidebar .side-heading {
    height: 1;
    color: $g-accent;
    text-style: bold;
}
#sidebar VerticalScroll {
    scrollbar-size-vertical: 1;
    scrollbar-color: $g-line;
    scrollbar-background: $g-rail;
}
#archive-log { display: none; }
Screen #model-button.-absent, Screen #model-top.-absent { display: none; }
#side-tabs {
    height: 1;
    margin-bottom: 1;
    link-style: none;
    link-color: $g-muted;
    link-background: $g-rail;
    link-color-hover: $g-bright;
    link-background-hover: $g-raised;
}
#side-message { height: 1fr; }
#side-history { height: 1fr; display: none; }
#history-filter {
    height: 3;
    padding: 0 1;
    background: $g-ground;
    border: round $g-line;
    color: $g-ink;
}
#history-filter:focus { border: round $g-accent; background-tint: $foreground 0%; }
#history-list {
    height: 1fr;
    text-wrap: nowrap;
    text-overflow: ellipsis;
    border: none;
    padding: 0;
    background: $g-rail;
    color: $g-ink;
    scrollbar-size-vertical: 1;
    scrollbar-color: $g-line;
    scrollbar-background: $g-rail;
}
#history-list:focus { background-tint: $foreground 0%; }
#history-list > .option-list--option { padding: 0 1; }
#history-list > .option-list--option-highlighted {
    background: $g-select;
    color: $g-ink;
    text-style: none;
}
#history-note { height: auto; padding: 0 1; color: $g-muted; }
#draft-pane { height: 1fr; }
#draft-list {
    height: auto;
    min-height: 1;
    max-height: 8;
    border: none;
    padding: 0;
    background: $g-rail;
    color: $g-ink;
}
#draft-list:focus { background: $g-raised; background-tint: $foreground 0%; }
#draft-list > .option-list--option-highlighted {
    background: $g-select;
    color: $g-bright;
}
#draft-preview-scroll {
    height: 1fr;
    margin-top: 1;
    border-top: solid $g-line;
}
#draft-preview { height: auto; padding: 0 1 1 0; color: $g-muted; }
#attachment-dialog {
    width: 70%;
    min-width: 20;
    max-width: 76;
    height: auto;
    padding: 1 2;
    background: $g-raised;
    border: round $g-accent;
}
#attachment-dialog Input { background: $g-ground; border: round $g-line; }
#attachment-dialog Input:focus { border: round $g-accent; background-tint: $foreground 0%; }
AttachPath {
    align: center middle;
    background: $g-ground 70%;
}
Toast { background: $g-raised; color: $g-ink; }
"""


class AttachPath(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Back")]

    def compose(self) -> ComposeResult:
        with Vertical(id="attachment-dialog"):
            yield Label("Attach a file")
            yield Input(placeholder="File path", id="attachment-path")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)


@dataclass(frozen=True)
class DraftItem:
    label: str
    text: str = ""
    image: Path | None = None
    marker: str | None = None
    document_index: int | None = None


@dataclass(frozen=True)
class LogMessage:
    """The plain text behind a transcript block, for copying and reuse."""

    text: str
    yours: bool = False


@dataclass(frozen=True)
class LogBlock:
    entries: tuple[RenderableType, ...]
    message: LogMessage | None
    fold: Fold | None = None  # draws the entries afresh when there is one


@dataclass
class Printout:
    """A message being printed at the foot of the transcript, line by line."""

    entries: tuple[RenderableType, ...]
    start: int  # the transcript line it begins on
    message: LogMessage | None = None
    done: bool = False  # the text is complete; only printing remains
    hold: bool = True  # the last line may still grow, so do not print it
    dirty: bool = True
    follow: bool = True
    scrolled: float = 0.0
    # Lines printed so far; the fraction is the head's travel along the next.
    position: float = 0.0
    lines: list[Strip] = field(default_factory=list)


def _latex(segment: Segment) -> tuple[int, str] | None:
    """The id and source of the equation a segment is part of."""
    if segment.style is None or not segment.style._meta:
        return None  # unpickling meta is slow; most segments have none
    return segment.style.meta.get("latex")


class TranscriptLog(RichLog):
    """Keep the transcript renderables so they can wrap to a new pane width.

    While there is nothing to show, the pane is a window onto the aurora. Once
    there is, arrow keys walk it message by message, and dragging across it
    marks text to copy.
    """

    # Textual's own selection spans widgets and knows nothing of the message
    # bar or of panned lines, so the pane keeps its own.
    ALLOW_SELECT = False

    BINDINGS = [
        Binding("up", "previous_message", "Previous message", show=False),
        Binding("down", "next_message", "Next message", show=False),
        Binding("shift+tab", "previous_message(True)", "Previous message", show=False),
        Binding("tab", "next_message(True)", "Next message", show=False),
        Binding("left", "pan(-8)", "Pan left", show=False),
        Binding("right", "pan(8)", "Pan right", show=False),
        Binding("enter", "reuse_message", "Use in composer", show=False),
        Binding("space", "fold('toggle')", "Expand or collapse", show=False),
        Binding("p", "fold('pretty')", "Pretty print", show=False),
        Binding("c", "copy_message", "Copy message", show=False),
        Binding("r", "app.resume_archived", "Resume", show=False),
    ]

    BAR = " ▎ "  # down the left of every message
    SKY_FPS = 8
    INTRO_FPS = 24
    PRINT_FPS = 30
    # Lines per frame at rest, and the frames it aims to catch a backlog up in.
    PRINT_SPEED = 0.34
    PRINT_BACKLOG = 20

    def __init__(self, *hints: str, id: str = "event-log") -> None:
        super().__init__(id=id, min_width=1, wrap=True, auto_scroll=False)
        self._blocks: list[LogBlock] = []
        # (first line, line after last, message) for each selectable block.
        self._spans: list[tuple[int, int, LogMessage]] = []
        # (first line, line after last, block) for each block that folds.
        self._folds: list[tuple[int, int, LogBlock]] = []
        self.selected: int | None = None
        self._printout: Printout | None = None
        self._print_timer: Timer | None = None
        self._layout_width = 0
        self._hints = hints
        self._sky = AuroraSky()
        self._clock = 0.0
        # Seconds into the opening animation; None when there is none to play.
        self._intro: float | None = None
        self._intro_timer: Timer | None = None
        self._intro_tick = 0.0
        # Where a drag began and has reached, as (transcript line, column).
        self._anchor: tuple[int, int] | None = None
        self._head: tuple[int, int] | None = None
        self._touched_key: object = None
        self._touched_ids: set[int] = set()
        self._dragging = False
        self._dragged = False  # the click that ends a drag selects no message
        self._drag_x = 0
        self._drag_speed = 0  # lines per tick while held past an edge
        self._sky_key: tuple[object, ...] | None = None
        self._night = Nightfall()
        self._night_clock = 0.0
        self._night_size: tuple[int, int] | None = None
        self._night_shown: dict[tuple[int, int], tuple[str, str]] = {}
        self._sky_strips: list[Strip] = []

    def on_mount(self) -> None:
        self.set_interval(1 / self.SKY_FPS, self._drift)
        self.set_interval(1 / Nightfall.FPS, self._night_tick)
        self._drag_timer = self.set_interval(1 / 20, self._drag_scroll, pause=True)
        # Once per launch, and only for the pane the app opens on.
        if self.id == "event-log" and self.app.motion:
            self._intro, self._intro_tick = 0.0, time.monotonic()
            self._intro_timer = self.set_interval(1 / self.INTRO_FPS, self._play_intro)

    def _play_intro(self) -> None:
        now = time.monotonic()
        # Capped, so a slow startup delays the opening instead of skipping it.
        step, self._intro_tick = min(now - self._intro_tick, 0.1), now
        if (self._blocks or self._intro is None or not self.app.motion or self.app.on_phone
                or self._intro >= AuroraSky.INTRO_SECONDS):
            self._intro = None
            if self._intro_timer is not None:
                self._intro_timer.stop()
        elif self.display and self.scrollable_content_region.width > 0:
            self._intro += step
            self._clock += step
        self.refresh()

    def _drift(self) -> None:
        # Nobody is watching when the terminal is in the background.
        if self._intro is not None:
            return
        if (not self._blocks and self.app.motion and not self.app.on_phone
                and self.app.app_focus and self.display):
            self._clock += 1 / self.SKY_FPS
            self.refresh()

    def render_line(self, y: int) -> Strip:
        if self._blocks or self._printout:
            strip = super().render_line(y)
            if self.selected is not None:
                start, end, _ = self._spans[self.selected]
                if start <= self.scroll_offset.y + y < end:
                    strip = self._highlight(strip)
            return self._mark(strip, self.scroll_offset.y + y)
        width, height = self.scrollable_content_region.size
        # A still sky should be a finished one, not the first frame of dawn.
        clock = self._clock if self.app.motion else 6.0
        if self.app.on_phone:
            return self._night_line(y, width, height)
        key = (width, height, clock, self.app.palette, self._intro)
        if key != self._sky_key:
            self._sky_key = key
            self._sky_strips = self._sky.render(
                width, height, clock, self.app.palette, self._hints, self._intro)
        return self._sky_strips[y] if y < len(self._sky_strips) else Strip.blank(width, self.rich_style)

    def _night_cells(self, width: int, height: int) -> dict[tuple[int, int], tuple[str, str]]:
        clock = self._night_clock if self.app.motion else 0.0
        return self._night.frame(width, height, clock, self.app.palette, self._hints)

    def _night_line(self, y: int, width: int, height: int) -> Strip:
        if self._night_size != (width, height):
            self._night_size = (width, height)
            self._night_shown = self._night_cells(width, height)
        ground = self.rich_style
        segments, gap = [], 0
        for x in range(width):
            cell = self._night_shown.get((x, y))
            if cell is None:
                gap += 1
                continue
            if gap:
                segments.append(Segment(" " * gap, ground))
                gap = 0
            # A segment of its own, so that a repaint of this cell sends only it.
            char, color = cell
            segments.append(Segment(char, ground + self._night_style(color)))
        if gap:
            segments.append(Segment(" " * gap, ground))
        return Strip(segments, width)

    @staticmethod
    @lru_cache(maxsize=64)
    def _night_style(color: str) -> Style:
        return Style(color=color)

    def _night_tick(self) -> None:
        """Repaint only the cells of the phone's sky that changed."""
        if (self._blocks or self._printout or not self.app.on_phone or not self.app.motion
                or not self.app.app_focus or not self.display):
            return
        width, height = self.scrollable_content_region.size
        if (width, height) != self._night_size:
            self.refresh()  # drawn whole at its new size
            return
        self._night_clock += 1 / Nightfall.FPS
        before, after = self._night_shown, self._night_cells(width, height)
        self._night_shown = after
        changed = {at for at in before.keys() | after.keys() if before.get(at) != after.get(at)}
        for x, y in sorted(changed, key=lambda at: (at[1], at[0])):
            self.refresh(Region(x, y, 1, 1))

    def _render_line(self, y: int, scroll_x: int, width: int) -> Strip:
        # Prose is wrapped to the pane and stays put; only a diagram too wide
        # for it slides, behind the message's own bar.
        if y < len(self.lines) and scroll_x:
            line = self.lines[y]
            offset = self._panned(y)
            if offset <= 0:
                return super()._render_line(y, 0, width)
            bar = len(self.BAR)
            return Strip.join([line.crop(0, bar), line.crop(bar + offset, offset + width)])
        return super()._render_line(y, scroll_x, width)

    def _panned(self, y: int) -> int:
        """How far a line has slid left behind its bar."""
        spare = self.lines[y].cell_length - self.scrollable_content_region.width
        return max(0, min(self.scroll_offset.x, spare))

    @property
    def _marked(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """The dragged-over range in reading order, both ends included."""
        if self._anchor is None or self._head is None or self._anchor == self._head:
            return None
        start, end = sorted((self._anchor, self._head))
        return start, end

    def _equations(self, y: int) -> Iterator[tuple[int, int, int]]:
        """(id, first column, column after last) for equations on a line."""
        x = 0
        for segment in self.lines[y]:
            end = x + segment.cell_length
            if latex := _latex(segment):
                yield latex[0], x, end
            x = end

    def _touched(self) -> set[int]:
        """The equations a drag has reached; each is taken whole or not at all."""
        if self._marked is None:
            return set()
        (first, _), (last, _) = self._marked
        key = (self._marked, len(self.lines))
        if key != self._touched_key:
            self._touched_key = key
            self._touched_ids = set()
            for y in range(first, min(last + 1, len(self.lines))):
                columns = self._dragged_columns(y)
                if columns is not None:
                    self._touched_ids |= {
                        id for id, start, end in self._equations(y)
                        if start < columns[1] and end > columns[0]}
        return self._touched_ids

    def _marked_columns(self, y: int) -> tuple[int, int] | None:
        """The columns to show as marked on a transcript line."""
        touched = self._touched()
        columns = self._dragged_columns(y)
        if not touched or y >= len(self.lines):
            return columns
        spans = [(start, end) for id, start, end in self._equations(y) if id in touched]
        if columns is not None:
            spans.append(columns)
        if not spans:
            return None
        return min(start for start, _ in spans), max(end for _, end in spans)

    def _dragged_columns(self, y: int) -> tuple[int, int] | None:
        """The columns dragged over on a transcript line, without bar or padding."""
        if self._marked is None or y >= len(self.lines):
            return None
        (first, left), (last, right) = self._marked
        if not first <= y <= last:
            return None
        text = self.lines[y].text
        if self._printout is not None and y == len(self.lines) - 1:
            text = text.removesuffix("█")  # the print head
        start = len(self.BAR) if text.startswith(self.BAR) else 0
        end = cell_len(text.rstrip())
        if y == first:
            start = max(start, left)
        if y == last:
            end = min(end, right + 1)
        return (start, end) if start < end else None

    def _mark(self, strip: Strip, y: int) -> Strip:
        """Draw the dragged-over part of a line."""
        columns = self._marked_columns(y)
        if columns is None:
            return strip
        start, end = columns
        if offset := self._panned(y):
            bar = len(self.BAR)
            start, end = (max(bar, at - offset) if at > bar else at for at in columns)
        end = min(end, strip.cell_length)
        if start >= end:
            return strip
        css = self.app.palette.variables
        style = Style(color=css["g-ground"], bgcolor=css["g-accent"])
        marked = Strip([Segment(part.text, (part.style or Style()) + style)
                        for part in strip.crop(start, end)], end - start)
        return Strip.join([strip.crop(0, start), marked, strip.crop(end)])

    @property
    def marked_text(self) -> str:
        """The dragged-over text as printed, or nothing."""
        if self._marked is None:
            return ""
        (first, _), (last, _) = self._marked
        lines: list[str] = []
        copied: set[int] = set()
        for y in range(first, min(last + 1, len(self.lines))):
            self._printed_line(y, lines, copied)
        return "\n".join(lines).strip("\n")

    def _printed_line(self, y: int, lines: list[str], copied: set[int]) -> None:
        """Add the dragged-over part of a line as printed, equations as written."""
        columns = self._marked_columns(y)
        text, drawn = "", False
        for segment in self.lines[y].crop(*columns) if columns else ():
            if latex := _latex(segment):
                # However many cells it is drawn in, its source goes in once.
                if latex[0] not in copied:
                    copied.add(latex[0])
                    if "\n" in latex[1] and not text.strip():
                        text = ""  # its other lines are not indented to match
                    text += latex[1]
                drawn = True
            else:
                text += segment.text
        if text.strip() or not drawn:
            lines.append(text.rstrip())

    @property
    def marked_markdown(self) -> str:
        """The dragged-over text as it was written: the Markdown behind a message.

        Lines outside any message body (headings, folds, notices) come as printed.
        """
        if self._marked is None:
            return ""
        (first, _), (last, _) = self._marked
        last = min(last, len(self.lines) - 1)
        lines: list[str] = []
        copied: set[int] = set()
        y = first
        while y <= last:
            span = next(((start, end, message) for start, end, message in self._spans
                         if start <= y < end), None)
            if span is not None and self._in_body(y):
                stop = y
                while stop + 1 <= min(last, span[1] - 1) and self._in_body(stop + 1):
                    stop += 1
                written = self._written(span, y, stop)
                if written is not None:
                    if written:
                        lines.extend(written.split("\n"))
                    y = stop + 1
                    continue
            self._printed_line(y, lines, copied)
            y += 1
        return "\n".join(lines).strip("\n")

    def _in_body(self, y: int) -> bool:
        """Whether a transcript line is part of a message body, behind its bar."""
        return next(iter(self.lines[y]), Segment("")).text == self.BAR

    def _written(self, span: tuple[int, int, LogMessage], top: int, bottom: int) -> str | None:
        """The Markdown behind the marked part of message body lines ``top`` to ``bottom``.

        None if the print cannot be matched to it.
        """
        start, end, message = span
        printed: list[str] = []
        marked: list[int] = []
        line_start = False
        seen: set[int] = set()
        touched = self._touched()
        for y in range(start, end):
            if not self._in_body(y):
                continue
            columns = self._marked_columns(y) if top <= y <= bottom else None
            x, first_on_line = 0, True
            for segment in self.lines[y]:
                at, x = x, x + segment.cell_length
                if at < len(self.BAR):
                    continue
                if latex := _latex(segment):
                    # An equation is written once, and taken whole if touched.
                    if latex[0] in seen:
                        continue
                    seen.add(latex[0])
                    hit = latex[0] in touched
                    characters = [(hit, c) for c in latex[1] if not c.isspace()]
                else:
                    characters = []
                    for c in segment.text:
                        if not c.isspace():
                            characters.append((columns is not None
                                               and columns[0] <= at < columns[1], c))
                        at += cell_len(c)
                for hit, c in characters:
                    if hit:
                        if not marked:
                            line_start = first_on_line
                        marked.append(len(printed))
                    printed.append(c)
                    first_on_line = False
        if not marked:
            return ""
        return markdown_between("".join(printed), message.text, marked[0], marked[-1],
                                line_start=line_start)

    def unmark(self) -> bool:
        """Drop the dragged-over range. False if there was none."""
        marked = self._marked is not None
        self._anchor = self._head = None
        self._drag_speed = 0
        if self._dragging:
            self._dragging = False
            self._drag_timer.pause()
            self.release_mouse()
        if marked:
            self.refresh()
            self.app.selection_changed()
        return marked

    def _place(self, x: int, y: int) -> tuple[int, int]:
        """The transcript position at a point in the pane."""
        line, x = self.scroll_offset.y + y, max(0, x)
        if line < 0:
            return 0, 0
        if line >= len(self.lines):
            last = len(self.lines) - 1
            return last, self.lines[last].cell_length
        return line, x + self._panned(line) if x >= len(self.BAR) else x

    def focus_on_click(self) -> bool:
        # Left to on_click, so that dragging does not pull you out of the composer.
        return False

    def on_mouse_down(self, event: events.MouseDown) -> None:
        self._dragged = False
        self.unmark()
        if event.button == 1 and self.lines:
            self._anchor = self._place(event.x, event.y)
            self._dragging = True
            self.capture_mouse()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if not self._dragging or self._anchor is None or not self.lines:
            return
        self._drag_x = event.x
        height = self.scrollable_content_region.height
        above, below = min(0, event.y), max(0, event.y - height + 1)
        self._drag_speed = max(-4, min(4, above + below))
        if self._drag_speed:
            self._drag_timer.resume()
        else:
            self._drag_timer.pause()
        self._drag_to(event.x, max(0, min(height - 1, event.y)))

    def _drag_to(self, x: int, y: int) -> None:
        self._head = self._place(x, y)
        self._dragged = self._dragged or self._marked is not None
        self.refresh()

    def _drag_scroll(self) -> None:
        if not self._dragging or not self._drag_speed or not self.lines:
            return
        self._scroll(min(self.max_scroll_y, self.scroll_y + self._drag_speed))
        height = self.scrollable_content_region.height
        self._drag_to(self._drag_x, 0 if self._drag_speed < 0 else height - 1)

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self._drag_speed = 0
        self._drag_timer.pause()
        self.release_mouse()
        if self._marked is not None:
            self.app.selection_changed()

    def action_pan(self, columns: int) -> None:
        self.scroll_to(x=self.scroll_x + columns, animate=False, immediate=True)

    def _highlight(self, strip: Strip) -> Strip:
        """Tint a line of the selected message, leaving code backgrounds alone."""
        css = self.app.palette.variables
        ground = self.rich_style.bgcolor
        tint = Style(bgcolor=css["g-raised"])
        segments = [Segment("▌", Style(color=css["g-accent"], bgcolor=css["g-raised"]))]
        for segment in strip.crop(1):
            style = segment.style or Style()
            if style.bgcolor is None or style.bgcolor == ground:
                style += tint
            segments.append(Segment(segment.text, style))
        return Strip(segments, strip.cell_length)

    def append(
        self, *entries: RenderableType, message: LogMessage | None = None, fold: Fold | None = None
    ) -> None:
        if self._printout is not None:
            # Finish what is complete; what is not has been superseded.
            if self._printout.done:
                self._finish_printing()
            else:
                self.stop_printing()
        following = (self.scroll_y >= self.max_scroll_y and self.selected is None
                     and self._anchor is None)
        if not self._blocks:
            self.refresh()
        block = LogBlock(entries, message, fold)
        self._blocks.append(block)
        if self._layout_width and self.scrollable_content_region.width < 1:
            # Hidden behind another view: there is no width to wrap to, so lay
            # everything out again once the pane is back on screen.
            self._layout_width = 0
            return
        self._write_block(block)
        if following:
            self.scroll_end(animate=False, x_axis=False)

    def _write_block(self, block: LogBlock) -> None:
        start = len(self.lines)
        for entry in block.fold.entries(compact=self.app.compact) if block.fold else block.entries:
            self.write(entry)
        if block.fold is not None:
            self._folds.append((start, len(self.lines), block))
        if block.message is not None:
            # The final entry is the blank line between messages.
            self._spans.append((start, max(start + 1, len(self.lines) - 1), block.message))

    def _refold(self, index: int, action: str) -> None:
        """Expand, collapse or reformat a block where it stands."""
        start, end, block = self._folds[index]
        if action == "pretty":
            block.fold.toggle_pretty()
        else:
            block.fold.toggle()
        self.unmark()
        tail = self.lines[end:]
        spans, folds = self._spans, self._folds
        del self.lines[start:]
        self._spans, self._folds = [], []
        self._write_block(block)
        moved = len(self.lines) - end

        def settle(old, new):
            return [*(item for item in old if item[0] < start), *new,
                    *((item[0] + moved, item[1] + moved, item[2])
                      for item in old if item[0] >= end)]

        self._spans = settle(spans, self._spans)
        self._folds = settle(folds, self._folds)
        if self._printout is not None:
            self._printout.start += moved
        self._replace_lines(len(self.lines), tail)
        if start < self.scroll_y:
            self._scroll(start)  # collapsed from below its heading
        self.app.selection_changed()

    @property
    def selected_fold(self) -> int | None:
        """Which folding block is selected, if one is."""
        if self.selected is None:
            return None
        at = self._spans[self.selected][0]
        return next((n for n, (start, _, _) in enumerate(self._folds) if start == at), None)

    def action_fold(self, action: str) -> None:
        if (index := self.selected_fold) is not None:
            self._refold(index, action)

    def _tapped(self) -> bool:
        """Whether a drag was only a finger rolling as it touched the screen."""
        if not self.app.on_phone or self._anchor is None or self._head is None:
            return False
        (line, column), (other_line, other_column) = self._anchor, self._head
        return abs(line - other_line) <= 1 and abs(column - other_column) <= 3

    def _click_fold(self, line: int, column: int) -> bool:
        """Do what the fold control at a transcript position does, if there is one."""
        debuglog.log("transcript click", line=line, column=column, folds=len(self._folds),
                     dragged=self._dragged)
        for index, (start, end, _) in enumerate(self._folds):
            if start <= line < min(end, len(self.lines)):
                for segment in self.lines[line].crop(column, column + 1):
                    if segment.style and segment.style._meta:
                        if action := segment.style.meta.get("fold"):
                            self._refold(index, action)
                            return True
                # A finger gets the whole row, and the blank one under it.
                fold = self._folds[index][2].fold
                if self.app.on_phone and (line == start or not fold.open):
                    self._refold(index, "toggle")
                    return True
        return False

    def stream(
        self, *entries: RenderableType, message: LogMessage | None = None, done: bool = False
    ) -> None:
        """Print a message line by line. Call again as it grows, then with done."""
        printout = self._printout
        if printout is None:
            follow = self.scroll_y >= self.max_scroll_y and self.selected is None
            printout = self._printout = Printout(
                entries, len(self.lines), follow=follow, scrolled=self.scroll_y)
            self._print_timer = self.set_interval(1 / self.PRINT_FPS, self._print_frame)
        printout.entries, printout.message, printout.done = entries, message, done
        printout.dirty = printout.hold = True

    def release(self) -> None:
        """Nothing more has come for a while, so print the line being held."""
        if self._printout is not None:
            self._printout.hold = False

    def stop_printing(self) -> None:
        """Take back a message that was only partly printed."""
        if self._printout is None:
            return
        start, self._printout = self._printout.start, None
        self._stop_print_timer()
        self._replace_lines(start, [])

    def _stop_print_timer(self) -> None:
        if self._print_timer is not None:
            self._print_timer.stop()
            self._print_timer = None

    def _replace_lines(self, start: int, lines: list[Strip]) -> None:
        self.lines[start:] = lines
        self._line_cache.clear()
        self.virtual_size = Size(self._widest_line_width, len(self.lines))
        self.refresh()

    def _finish_printing(self) -> None:
        """Turn the printout into an ordinary transcript message."""
        printout, self._printout = self._printout, None
        self._stop_print_timer()
        if printout is None:
            return
        del self.lines[printout.start:]
        self._line_cache.clear()
        self.append(*printout.entries, message=printout.message)
        self.refresh()
        if printout.follow:
            self.scroll_end(animate=False, x_axis=False)

    def _print_frame(self) -> None:
        printout = self._printout
        if printout is None:
            return
        if self.scrollable_content_region.width < 1:
            # Hidden behind another view, where there is nobody to animate for.
            if printout.done:
                self._finish_printing()
            return
        if printout.dirty:
            printout.dirty = False
            del self.lines[printout.start:]
            for entry in printout.entries:
                self.write(entry)
            printout.lines = self.lines[printout.start:]

        # Keep up with the print head unless the reader has scrolled away.
        if (self.selected is not None or self._anchor is not None
                or self.scroll_y < printout.scrolled):
            printout.follow = False
        elif self.scroll_y >= self.max_scroll_y:
            printout.follow = True

        total = len(printout.lines)
        ready = total if printout.done or not printout.hold else max(0, total - 1)
        speed = max(self.PRINT_SPEED, (ready - printout.position) / self.PRINT_BACKLOG)
        if not self.app.motion:
            speed = total
        printout.position = min(ready, printout.position + speed)
        if printout.done and printout.position >= total:
            self._finish_printing()
            return

        row = int(printout.position)
        line = printout.lines[row] if row < ready else Strip.blank(0)
        bar = len(" ▎ ")
        length = cell_len(line.text.rstrip())
        column = max(bar, int((printout.position - row) * length))
        head = Strip([Segment("█", Style(color=self.app.palette.accent))])
        printed = [*printout.lines[:row], Strip.join([line.crop_extend(0, column, None), head])]
        self._replace_lines(printout.start, printed)
        if printout.follow:
            self.scroll_end(animate=False, immediate=True, x_axis=False)
        printout.scrolled = self.scroll_y

    def clear(self) -> Self:
        self.unmark()
        self._printout = None
        self._stop_print_timer()
        self._blocks.clear()
        self._spans.clear()
        self._folds.clear()
        self.selected = None
        super().clear()
        self.refresh()
        self.scroll_home(animate=False)
        return self

    def on_resize(self, event: events.Resize) -> None:
        if event.size.width and event.size.width != self._layout_width:
            self._layout_width = event.size.width
            self.call_after_refresh(self._reflow)

    def _reflow(self) -> None:
        if not self.size.width:
            return
        position = self.scroll_y
        progress = position / self.max_scroll_y if self.max_scroll_y else 1
        selected, self.selected = self.selected, None
        self.unmark()  # its lines are about to wrap differently
        super().clear()
        self._spans.clear()
        self._folds.clear()
        for block in self._blocks:
            self._write_block(block)
        if self._printout is not None:
            self._printout.start = len(self.lines)
            self._printout.dirty = True
            self._print_frame()
        if selected is not None and selected < len(self._spans):
            self.select(selected)
        elif progress >= 1:
            self.scroll_end(animate=False, x_axis=False)
        else:
            self.scroll_to(y=round(self.max_scroll_y * progress), animate=False)

    @property
    def message_count(self) -> int:
        return len(self._spans)

    @property
    def message(self) -> LogMessage | None:
        return None if self.selected is None else self._spans[self.selected][2]

    def _scroll(self, y: float) -> None:
        # Immediate, so a held-down arrow key always sees where it really is.
        self.scroll_to(y=max(0, y), animate=False, immediate=True)

    def select(self, index: int | None, *, align: str = "nearest") -> None:
        self.selected = index
        if index is not None:
            start, end, _ = self._spans[index]
            height = self.scrollable_content_region.height
            if align == "top" or (align == "nearest" and start < self.scroll_y):
                self._scroll(start)
            elif align == "bottom" or end > self.scroll_y + height:
                self._scroll(end - height if align == "bottom" else min(start, end - height))
        self.refresh()
        self.app.selection_changed()

    def select_last(self) -> None:
        self.select(len(self._spans) - 1, align="bottom")

    def action_previous_message(self, whole: bool = False) -> None:
        if not self._spans:
            return
        if self.selected is None:
            self.select_last()
            return
        start, _, _ = self._spans[self.selected]
        if not whole and start < self.scroll_y:
            # Read the rest of a long message before leaving it.
            page = max(1, self.scrollable_content_region.height - 3)
            self._scroll(max(start, self.scroll_y - page))
        elif self.selected == 0:
            self._scroll(0)
        else:
            above_start, above_end, _ = self._spans[self.selected - 1]
            tall = above_end - above_start > self.scrollable_content_region.height
            self.select(self.selected - 1, align="bottom" if tall and not whole else "nearest")

    def action_next_message(self, whole: bool = False) -> None:
        if self.selected is None:
            self.app.composer.focus()
            return
        height = self.scrollable_content_region.height
        _, end, _ = self._spans[self.selected]
        if not whole and end > self.scroll_y + height:
            self._scroll(min(end - height, self.scroll_y + max(1, height - 3)))
        elif self.selected + 1 < len(self._spans):
            start, end, _ = self._spans[self.selected + 1]
            self.select(self.selected + 1, align="top" if end - start > height else "nearest")
        else:
            # Past the newest message is the one you are writing.
            self.select(None)
            self.scroll_end(animate=False, x_axis=False)
            self.app.composer.focus()

    def action_reuse_message(self) -> None:
        if self.message is not None:
            text = self.message.text
            if not self.message.yours:
                text = "\n".join(f"> {line}".rstrip() for line in text.splitlines()) + "\n\n"
            self.app.insert_into_composer(text)

    def action_copy_message(self) -> None:
        if self.message is not None:
            self.app.copy_to_clipboard(self.message.text)
            self.app.notify(f"{icons.COPY} Message copied.", timeout=2)

    def on_click(self, event: events.Click) -> None:
        debuglog.log("transcript Click", at=(event.x, event.y), dragged=self._dragged)
        if not self.lines:
            return
        tapped = self._tapped()
        if self._dragged and not tapped:
            return
        # Where the finger landed, not where it rolled to.
        at = self._anchor if tapped else self._place(event.x, event.y)
        if self._click_fold(*at):
            return
        if self._dragged:
            return  # a short selection, after all
        self._anchor = None
        self.focus(scroll_visible=False)
        line = self.scroll_offset.y + event.y
        for index, (start, end, _) in enumerate(self._spans):
            if start <= line < end:
                self.select(index)

    def on_blur(self) -> None:
        if self.selected is not None:
            self.select(None)


class UndoClear(Button):
    """Floats over the emptied composer; clicking it must not take the focus."""

    can_focus = False

    def __init__(self) -> None:
        super().__init__(f"{icons.UNDO} Undo  alt+u", id="undo-clear")


@dataclass(frozen=True)
class ClearedDraft:
    text: str
    pastes: tuple[str, ...]
    images: frozenset[str]


class Composer(TextArea):
    """The draft. Up from its first line steps into the conversation above."""

    def action_cursor_up(self, select: bool = False) -> None:
        if not select and self.wrapped_document.location_to_offset(self.cursor_location).y == 0:
            log = self.app.active_log
            if log is not None and log.message_count:
                log.select_last()
                log.focus()
                return
        super().action_cursor_up(select)


class HistoryFilter(Input):
    """Type to narrow the list; arrows move through it without leaving the field."""

    BINDINGS = [
        Binding("up", "move('cursor_up')", "Up", show=False),
        Binding("down", "move('cursor_down')", "Down", show=False),
    ]

    def action_move(self, direction: str) -> None:
        getattr(self.app.query_one("#history-list", OptionList), f"action_{direction}")()


class Unscrolled(CompositorUpdate):
    """A screen update that cannot scroll the terminal.

    Textual places every row absolutely but still ends each with a newline. If
    the terminal has shrunk since the frame was laid out, as when a phone's
    keyboard opens, those newlines scroll it and leave copies of rows above.
    """

    def __init__(self, update: CompositorUpdate) -> None:
        self.update = update

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        yield from self.update.__rich_console__(console, options)

    def render_segments(self, console: Console) -> str:
        if not isinstance(self.update, ChopsUpdate):
            return self.update.render_segments(console).replace("\n", "")
        # Textual sends each changed line from the left edge of the widget it
        # is in; over a phone's link, send only the cells that changed.
        update, out = self.update, []
        move_to = Control.move_to
        for y, left, right in update.spans:
            for end, (x, strip) in zip(update.chop_ends[y], update.chops[y].items()):
                if strip is None or x >= right or end <= left:
                    continue
                start, segments = _cells(strip, x, left, right)
                if segments:
                    out.append(move_to(start, y).segment.text)
                    out.append(Strip(segments).render(console))
        return "".join(out)


def _cells(strip: Strip, x: int, left: int, right: int) -> tuple[int, list[Segment]]:
    """The part of a strip starting at ``x`` that covers ``left``..``right``.

    A character that only partly overlaps is kept whole, so a wide one is never split.
    """
    start: int | None = None
    kept: list[Segment] = []
    for segment in strip:
        width = segment.cell_length
        if x + width <= left or x >= right or segment.control:
            x += width
            continue
        if left <= x and x + width <= right:
            start = x if start is None else start
            kept.append(segment)
        else:
            text, at = "", x
            for char in segment.text:
                size = cell_len(char)
                if at + size > left and at < right:
                    start = at if start is None else start
                    text += char
                at += size
            if text:
                kept.append(Segment(text, segment.style))
        x += width
    return (left if start is None else start), kept


class Sidebar(Vertical):
    """A column on a wide terminal, and a drawer that slides out on a narrow one."""

    SECONDS = 0.22
    # How far out the drawer is, from 0 to 1.
    slide: var[float] = var(1.0, init=False)

    def watch_slide(self, slide: float) -> None:
        # A column stays put, even if a drawer was moving when it became one.
        hidden = (1 - slide) * 100 if self.app.compact else 0
        self.styles.offset = (f"{-hidden:.1f}%", 0)

    def set_open(self, showing: bool, *, sliding: bool) -> None:
        if not sliding:
            self.animate("slide", 1.0, duration=0)
            self.display = showing
            self.watch_slide(1.0)
        elif showing:
            if not self.display:
                self.slide = 0.0
                self.display = True
            self.animate("slide", 1.0, duration=self.SECONDS, easing="out_cubic")
        elif self.display:
            self.animate("slide", 0.0, duration=self.SECONDS, easing="in_cubic",
                         on_complete=self._put_away)

    def _put_away(self) -> None:
        if not self.app.sidebar_open:
            self.display = False


class WorkspaceScreen(Screen):
    """The base screen. While the drawer is out, touching beside it puts it away."""

    _dismissing = False

    def _forward_event(self, event: events.Event) -> None:
        if isinstance(event, events.MouseEvent) and not isinstance(event, events.MouseMove):
            if isinstance(event, events.MouseDown):
                self._dismissing = False
            if self._dismissing:
                debuglog.log("swallowed", event=type(event).__name__)
                # The rest of the touch that closed it.
                if isinstance(event, events.Click):
                    self._dismissing = False
                return
            if self.app.drawer_open and not self.query_one(Sidebar).region.contains(
                    event.screen_x, event.screen_y):
                debuglog.log("beside drawer", event=type(event).__name__)
                if isinstance(event, events.MouseDown):
                    self._dismissing = True
                    self.app.close_drawer()
                return
        super()._forward_event(event)


class WorkspaceApp(App[None]):
    """A scrollable transcript and composer, with a shared attachment rail."""

    BINDINGS = [
        Binding("tab", "focus_attachments", "Attachments", priority=True, show=False),
        Binding("escape", "back_to_composer", "Compose", priority=True, show=False),
        Binding("ctrl+r", "toggle_history", "History", priority=True, show=False),
        # Where the terminal can tell it from backspace, which sends the same byte.
        Binding("ctrl+h", "toggle_history", "History", priority=True, show=False),
        Binding("ctrl+n", "new_chat", "New chat", priority=True, show=False),
        Binding("ctrl+t", "choose_model", "Model", priority=True, show=False),
        Binding("f3", "toggle_sidebar", "Sidebar", show=False),
        Binding("ctrl+o", "attach_file", "Attach", priority=True, show=False),
        Binding("ctrl+v", "clipboard_paste", "Paste", priority=True, show=False),
        Binding("ctrl+u", "clear_draft", "Clear draft", priority=True, show=False),
        Binding("alt+u", "undo_clear", "Undo clear", priority=True, show=False),
        Binding("pageup", "history_up", "Older messages", priority=True, show=False),
        Binding("pagedown", "history_down", "Newer messages", priority=True, show=False),
        Binding("delete", "remove_attachment", "Remove attachment", show=False),
    ]

    # Classes Textual keeps on every screen as the terminal is resized.
    HORIZONTAL_BREAKPOINTS = [
        (0, "-narrow"), (NARROW_WIDTH, "-compact"), (COMPACT_WIDTH, "-wide"),
    ]

    accepts_inline_images = False
    can_attach = True
    # Class-level default: Textual reads CSS variables during App.__init__.
    palette = Palette()

    def __init__(self) -> None:
        super().__init__()
        self.register_theme(night_theme())
        self.theme = "gpty-aurora"
        self.console.push_theme(TUI_THEME)
        self.documents: list[LocalDocument] = []
        self._pastes: list[str] = []
        self._staged_images: set[str] = set()
        self._draft_items: list[DraftItem] = []
        self._drafts_shown = False
        self._archived_images: list[Path] = []
        self._models: dict[str, str] = KNOWN_MODELS
        self._models_loaded = False
        self._stream_text: str | None = None
        self._stream_shown = ""
        self._stream_changed = 0.0
        self._stream_next = 0.0
        self._clipboard_dir: TemporaryDirectory | None = None
        self._sidebar_override: bool | None = None
        self._was_compact: bool | None = None
        self._terminal_size: Size | None = None
        self._resize_settling: Timer | None = None
        self._settled_resize: events.Resize | None = None
        self._cleared: ClearedDraft | None = None
        self._side = "message"
        self._history: list[Conversation] = []
        self._history_shown: list[Conversation] = []
        self._archived: Conversation | None = None

    def get_default_screen(self) -> Screen:
        return WorkspaceScreen(id="_default")

    # Whether the sidebar is wanted; as a drawer it is still moving for a moment.
    sidebar_open = False

    @property
    def drawer_open(self) -> bool:
        """Whether the sidebar is out over the conversation."""
        return self.compact and self.sidebar_open

    def close_drawer(self) -> None:
        self._sidebar_override = None
        self._set_sidebar_visibility()
        self.composer.focus()

    async def on_event(self, event: events.Event) -> None:
        event = self._fold_wide_tap(event)
        if debuglog.enabled():
            if isinstance(event, (events.MouseDown, events.MouseUp)):
                try:
                    under, _ = self.screen.get_widget_at(event.screen_x, event.screen_y)
                except Exception:  # noqa: BLE001 - off the screen, or no screen yet
                    under = None
                debuglog.log(type(event).__name__, at=(event.screen_x, event.screen_y),
                             button=event.button, under=debuglog.name(under),
                             screen=debuglog.name(self.screen), drawer=self.drawer_open)
            elif isinstance(event, events.Resize):
                debuglog.log("resize", size=tuple(event.size), phone=self.on_phone)
            elif isinstance(event, (events.AppFocus, events.AppBlur)):
                debuglog.log(type(event).__name__)
        await super().on_event(event)

    def _fold_wide_tap(self, event: events.Event) -> events.Event:
        """Bring a tap reported past the right edge back to where it landed.

        Herdr's phone app has been seen to report taps on the right of the
        screen a whole screen-width further right (61 columns wide, the model
        button at 37-59, taps at 104-118). Out there they would touch nothing.
        """
        width = self.size.width
        if (not isinstance(event, (events.MouseDown, events.MouseUp))
                or event.is_forwarded or width <= 0 or event.screen_x < width):
            return event
        shift = (int(event.screen_x) // width) * width
        debuglog.log("folded", at=(event.screen_x, event.screen_y), by=shift)
        folded = type(event)(
            event.widget, x=event.x - shift, y=event.y, delta_x=event.delta_x,
            delta_y=event.delta_y, button=event.button, shift=event.shift, meta=event.meta,
            ctrl=event.ctrl, screen_x=event.screen_x - shift, screen_y=event.screen_y,
            style=event.style)
        return folded

    @on(Button.Pressed)
    def _trace_press(self, event: Button.Pressed) -> None:
        debuglog.log("press", button=debuglog.name(event.button))

    def on_mount(self) -> None:
        debuglog.log("start", app=type(self).__name__, size=tuple(self.size),
                     term=os.environ.get("TERM"), program=os.environ.get("TERM_PROGRAM"),
                     phone=self.on_phone, compact=self.compact, motion=self.motion)
        self._refresh_side_tabs()
        self._fit_masthead(self.size.width)
        self.set_interval(1 / self.STREAM_FPS, self._pump_stream)
        self.set_interval(1.0, self._check_size)

    def masthead(self, title: str, extra: tuple[Widget, ...] = ()) -> ComposeResult:
        toggle = Button(icons.MENU, id="side-toggle", tooltip="History and attachments")
        toggle.can_focus = False
        yield toggle
        yield Wordmark(title, id="workspace-title")
        button = Button(f"{icons.NEW} new", id="new-chat", tooltip="New chat · ctrl+n")
        # Clicking must not take the keyboard away from the composer.
        button.can_focus = False
        yield button
        yield from extra
        yield Static(id="masthead-gap")
        yield self.model_button("model-top")

    def model_button(self, id: str = "model-button") -> Button:
        button = Button("model", id=id, tooltip="Model and thinking · ctrl+t")
        button.can_focus = False
        return button

    @property
    def model_client(self) -> object | None:
        """Hook: the ChatGPTClient whose model can be chosen, if any."""
        return None

    # Whether a request is using the client's connection right now.
    sending = False

    # Below this the masthead's buttons keep only their icons, so the model
    # and its thinking effort still fit.
    ICON_ONLY_WIDTH = 44

    def _fit_masthead(self, width: int) -> None:
        tight = width < self.ICON_ONLY_WIDTH
        for button in self.query("#masthead Button").results(Button):
            if button.id in ("side-toggle", "model-top"):
                continue
            if not hasattr(button, "_full_label"):
                button._full_label = str(button.label)
            full = button._full_label
            button.label = full.split(" ", 1)[0] if tight else full

    def refresh_model(self) -> None:
        client = self.model_client
        top = self.query_one("#model-top", Button)
        top.set_class(client is None, "-absent")
        button = self.query_one("#model-button", Button)
        button.set_class(client is None, "-absent")
        if client is not None:
            level = getattr(client, "thinking", "")
            if level in THINKING_LEVELS:
                level = level_label(level, client.model)
            name = family_title(self._model_family(client), self._models)
            label = Text(clean(f"{name} · {level} ▾" if level else f"{name} ▾"))
            button.label = top.label = label

    @staticmethod
    def _model_family(client) -> str:
        return getattr(client, "thinking_family", None) or model_family(client.model)

    @on(Button.Pressed, "#model-button")
    @on(Button.Pressed, "#model-top")
    def _model_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_choose_model()

    def action_choose_model(self) -> None:
        client = self.model_client
        debuglog.log("choose_model", client=client is not None, sending=self.sending,
                     loaded=self._models_loaded, screens=len(self.screen_stack))
        if client is None:
            self.notify("This backend has no choice of models.", severity="warning")
            return

        def load() -> dict[str, str]:
            self._models = client.list_models()
            self._models_loaded = True
            return self._models

        def use(selection: Selection | None) -> None:
            if selection is not None:
                slug, effort, family = selection
                client.set_model(slug, effort, family=family)
                self.remember_model(client)
                self.model_changed()

        can_load = not self._models_loaded and not self.sending and hasattr(client, "list_models")
        self.push_screen(ModelPicker(
            self._models, slug=client.model, level=getattr(client, "thinking", "medium"),
            family=self._model_family(client), load=load if can_load else None,
        ), use)

    def model_changed(self) -> None:
        self.refresh_model()

    def remember_model(self, client: object) -> None:
        """Keep the model and thinking level for the next run."""
        try:
            config.save_model(client)
        except (OSError, TypeError) as exc:
            self.notify(f"Could not save the model choice: {clean(str(exc))}", severity="warning")

    @on(Button.Pressed, "#side-toggle")
    def _side_toggle_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_show_side("history")

    @on(Button.Pressed, "#new-chat")
    def _new_chat_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_new_chat()

    def action_new_chat(self) -> None:
        """Leave the current chat for an empty one, keeping the draft."""
        raise NotImplementedError

    # How long a phone must hold one size before it is laid out.
    SETTLE_SECONDS = 0.12
    STREAM_FPS = 12
    # A pause this long means the line so far is worth showing unfinished.
    STREAM_PAUSE = 0.7

    def receive_text(self, text: str) -> None:
        """The reply so far. Called from the sending thread, so only store it."""
        self._stream_text = text

    def end_stream(self) -> bool:
        """Forget the streaming reply; True if any of it had been readable."""
        text, self._stream_text, self._stream_shown = self._stream_text, None, ""
        return bool(text and self.readable(text))

    def readable(self, text: str) -> str:
        """The part of a partial reply meant for the reader."""
        return text

    def live_entries(self, text: str) -> tuple[RenderableType, ...]:
        """Hook: transcript entries for a reply that is still arriving."""
        raise NotImplementedError

    def _pump_stream(self) -> None:
        if self._stream_text is None:
            return
        now = time.monotonic()
        if now < self._stream_next:
            return
        # The base screen: a dialog may be covering it.
        log = self.screen_stack[0].query_one("#event-log", TranscriptLog)
        text = without_open_diagram(self.readable(self._stream_text))
        if text and text != self._stream_shown:
            self._stream_shown, self._stream_changed = text, now
            log.stream(*self.live_entries(text))
            # Laying out a very long reply is slow; leave time for the keyboard.
            self._stream_next = now + len(text) / 100_000
        elif now - self._stream_changed > self.STREAM_PAUSE:
            log.release()

    def attachment_panel(self) -> ComposeResult:
        with Vertical(id="draft-pane"):
            yield Label(f"{icons.ATTACH} Attachments & pastes", classes="side-heading")
            yield OptionList(id="draft-list")
            with VerticalScroll(id="draft-preview-scroll"):
                yield Static(id="draft-preview", markup=False)

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return {**super().get_theme_variable_defaults(), **self.palette.variables}

    @property
    def motion(self) -> bool:
        """Whether decorative animation is welcome (see TEXTUAL_ANIMATIONS)."""
        return self.animation_level != "none"

    @property
    def on_phone(self) -> bool:
        """Whether a phone is probably watching, over a link worth sparing.

        The full sky alone is megabytes a second. Herdr's phone app is named as well
        as measured, because herdr reports a desktop size while it reconnects.
        """
        return self.compact or os.environ.get("TERM_PROGRAM") == "herdr-mobile"

    def set_palette(self, palette: Palette) -> None:
        if palette == self.palette:
            return
        self.palette = palette
        self.refresh_css(animate=False)
        for title in self.query(Wordmark):
            title.retint()
        for rule in self.query(Horizon):
            rule.pulse()
        for log in self.query(TranscriptLog):
            log.refresh()
        self._refresh_side_tabs()

    def set_running(self, running: bool) -> None:
        for rule in self.query(Horizon):
            rule.set_running(running)
        for spinner in self.query(Spinner):
            spinner.set_running(running)

    def history_panel(self) -> ComposeResult:
        with Vertical(id="side-history"):
            yield HistoryFilter(placeholder=f"{icons.SEARCH} Search history", id="history-filter")
            yield OptionList(id="history-list")
            yield Static(id="history-note", markup=False)

    @property
    def history_root(self) -> Path:
        return Path.home() / ".chatgpt"

    def _refresh_side_tabs(self) -> None:
        tabs = view_tabs(
            {"message": f"{icons.ATTACH} MESSAGE", "history": f"{icons.HISTORY} HISTORY"}, self._side, self.palette, "show_side")
        if self.compact:
            # The sidebar covers the conversation, so it needs a way out by touch.
            tabs += f" [{MUTED} @click=app.toggle_sidebar()] {icons.CLOSE} CLOSE [/]"
        self.query_one("#side-tabs", Static).update(tabs)

    def _set_side(self, name: str) -> None:
        self._side = name
        self.query_one("#side-message").display = name == "message"
        self.query_one("#side-history").display = name == "history"
        self._refresh_side_tabs()

    def action_show_side(self, name: str) -> None:
        self._set_side(name)
        if name == "message":
            if not self.drawer_open:
                self.composer.focus()
            else:
                self.query_one("#draft-list").focus()
            return
        if not self.sidebar_open:
            self._sidebar_override = True
            self._set_sidebar_visibility()
        self.query_one("#history-filter").focus()
        self._load_history()

    def action_toggle_history(self) -> None:
        """Open the sidebar on history, or put the whole sidebar away."""
        if not (self._side == "history" and self.sidebar_open):
            self.action_show_side("history")
        elif self.compact:
            self.action_back_to_composer()
        else:
            self._sidebar_override = False
            self._set_sidebar_visibility()
            self.composer.focus()

    @work(exclusive=True, group="history-list")
    async def _load_history(self) -> None:
        if not self._history:
            self.query_one("#history-note", Static).update("Reading saved conversations…")
        self._history = await asyncio.to_thread(conversations, self.history_root)
        self._filter_history()

    @on(Input.Changed, "#history-filter")
    def _filter_history(self) -> None:
        words = self.query_one("#history-filter", Input).value.lower().split()
        view = self.query_one("#history-list", OptionList)
        keep = None
        if view.highlighted is not None and view.highlighted < len(self._history_shown):
            keep = self._history_shown[view.highlighted].id
        self._history_shown = [
            item for item in self._history
            if all(word in f"{item.title} {item.model} {item.id}".lower() for word in words)
        ]
        view.clear_options()
        for item in self._history_shown:
            label = Text(no_wrap=True, overflow="ellipsis")
            label.append(clean(item.title), style=INK)
            label.append(f"\n{when(item.updated)} · {clean(item.model)}", style=FAINT)
            view.add_option(Option(label))
        if self._history_shown:
            ids = [item.id for item in self._history_shown]
            view.highlighted = ids.index(keep) if keep in ids else 0
        note = "↑↓ choose · enter read · esc back"
        if not self._history_shown:
            note = (f"Nothing matches “{' '.join(words)}”." if words
                    else "No saved conversations yet.")
        self.query_one("#history-note", Static).update(note)

    @on(Input.Submitted, "#history-filter")
    def _history_entered(self) -> None:
        index = self.query_one("#history-list", OptionList).highlighted
        if index is not None and index < len(self._history_shown):
            self._read_archive(self._history_shown[index])

    @on(OptionList.OptionSelected, "#history-list")
    def _history_chosen(self, event: OptionList.OptionSelected) -> None:
        if event.option_index < len(self._history_shown):
            self._read_archive(self._history_shown[event.option_index])

    @work(exclusive=True, group="history-read")
    async def _read_archive(self, conversation: Conversation) -> None:
        turns = await asyncio.to_thread(read, conversation)
        log = self.query_one("#archive-log", TranscriptLog)
        log.clear()
        self._archived = conversation
        self._show_archive(True)
        self._write_archive(log, conversation, turns)
        if self._side == "history" and self.compact:
            # The sidebar covers the conversation on a narrow terminal.
            self._sidebar_override = None
            self._set_sidebar_visibility()
        log.focus()
        # Select once the newly shown pane has a size to lay out against.
        self.call_after_refresh(lambda: self.call_after_refresh(
            lambda: log.message_count and log.select_last()))

    def _write_archive(
        self, log: TranscriptLog, conversation: Conversation, turns: list[Turn]
    ) -> None:
        title = Text(f" {clean(conversation.title)}", style=f"bold {INK}")
        detail = f" saved {when(conversation.updated)} · {conversation.model} · {conversation.id}"
        log.append(title, Text(clean(detail), style=FAINT), Text())
        if not turns:
            log.append(Text(" Nothing readable was saved for this conversation.", style=MUTED))
        for turn in turns:
            color = {"user": GOLD, "assistant": MINT, "tool": SKY}.get(turn.role, FAINT)
            glyph = {"user": icons.USER, "assistant": icons.ASSISTANT,
                     "tool": icons.TOOL}.get(turn.role, icons.THOUGHT)
            text = clean(turn.text)
            if turn.role == "tool" and not turn.label.startswith("tool call") or (
                    turn.role == "trace" and turn.label.split(" · ")[0] == "Tool"):
                fold = Fold(f"{glyph} {turn.label.upper()}", turn.text, color)
                log.append(message=LogMessage(turn.text), fold=fold)
                continue
            body = tui_markdown(text, overflow=True) if turn.role in ("user", "assistant") else Text(text, style=MUTED)
            log.append(
                heading(f"{glyph} {clean(turn.label).upper()}", color, filled=turn.role == "user"),
                Barred(body, color), Text(),
                message=LogMessage(turn.text, yours=turn.role == "user"),
            )

    def _show_archive(self, showing: bool) -> None:
        self.query_one("#archive-log").display = showing
        self.query_one("#event-log").display = not showing

    def close_archive(self) -> None:
        if self._archived is not None:
            self._archived = None
            self._show_archive(False)

    def action_resume_archived(self) -> None:
        """Continue the open archive, where the app can."""

    @property
    def active_log(self) -> TranscriptLog | None:
        """The transcript on screen, if the current view is one."""
        return next((log for log in self.query(TranscriptLog) if log.display), None)

    def selection_status(self) -> Text | None:
        """What the keys do while a message is selected."""
        log = self.active_log
        if log is not None and log.marked_text:
            count = len(log.marked_text.splitlines())
            return status_text(f"{icons.SELECTED} SELECTED", self.palette.accent,
                               [f"{count} line{'' if count == 1 else 's'}"],
                               [("ctrl+c", "copy"), ("esc", "clear")], self.palette)
        if log is None or log.message is None:
            return None
        hints = [("↑↓", "move"), ("enter", "reuse" if log.message.yours else "quote"), ("c", "copy")]
        if (index := log.selected_fold) is not None:
            fold = log._folds[index][2].fold
            hints.insert(1, ("space", "collapse" if fold.open else "expand"))
            if fold.is_json:
                hints.insert(2, ("p", "raw" if fold.open and fold.pretty else "pretty"))
        if log.max_scroll_x:
            hints.insert(1, ("←→", "pan"))
        if log.id == "archive-log" and self.can_resume:
            hints.append(("r", "resume"))
        hints.append(("esc", "back"))
        return status_text(f"{log.selected + 1}/{log.message_count}", self.palette.accent,
                           [], hints, self.palette)

    can_resume = False

    def selection_changed(self) -> None:
        """Hook: the selected message changed."""

    def insert_into_composer(self, text: str) -> None:
        if self.composer.read_only:
            return
        existing = self.composer.text
        if existing and not existing.endswith("\n"):
            existing += "\n"
        self.composer.text = existing + text
        self.composer.move_cursor(self.composer.document.end)
        self.composer.focus()

    @property
    def composer(self) -> TextArea:
        return self.query_one("#composer", TextArea)

    def _draft_images(self, text: str) -> list[DraftItem]:
        return [
            DraftItem(Path(match[1]).name, image=Path(match[1]).expanduser(), marker=match[0])
            for match in REFERENCE.finditer(text)
            if self.accepts_inline_images or match[0] in self._staged_images
        ]

    def draft_items(self) -> list[DraftItem]:
        text = self.composer.text
        images = self._draft_images(text)
        documents = [
            DraftItem(doc.name, doc.data[:4096].decode("utf-8", errors="replace")
                      if b"\x00" not in doc.data[:4096] else f"{doc.mime_type}\n{len(doc.data):,} bytes",
                      document_index=index)
            for index, doc in enumerate(self.documents)
        ]
        pastes = [DraftItem("Pasted text", paste) for paste in self._pastes if paste in text]
        archived = [DraftItem(path.name, image=path) for path in self._archived_images]
        return images + documents + pastes + archived

    def refresh_drafts(self) -> None:
        if not self.query("#draft-list"):
            return
        items = self.draft_items()
        # Runs on every keystroke, so redraw only what changed.
        if items == self._draft_items and self._drafts_shown:
            return
        self._drafts_shown = True

        view = self.query_one("#draft-list", OptionList)
        previous = view.highlighted or 0
        self._draft_items = items
        view.clear_options()
        if items:
            view.add_options(Text(clean(item.label), no_wrap=True, overflow="ellipsis") for item in items)
            view.highlighted = min(previous, len(items) - 1)
        self._show_draft_preview(view.highlighted)

    @on(TextArea.Changed, "#composer")
    def _draft_changed(self) -> None:
        self._resize_composer()
        if self.composer.text:
            for log in self.query(TranscriptLog):
                log.unmark()  # ctrl+c is about the draft again
            # Out of the way of the new text; alt+u still brings the old back.
            self._show_undo(False)
        self._pastes = [paste for paste in self._pastes if paste in self.composer.text]
        self.refresh_drafts()

    def remember_paste(self, text: str) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if text.strip() and text not in self._pastes:
            self._pastes.append(text)
            self.call_after_refresh(self.refresh_drafts)

    @on(OptionList.OptionHighlighted, "#draft-list")
    def _draft_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self._show_draft_preview(event.option_index)

    def _show_draft_preview(self, index: int | None) -> None:
        preview = self.query_one("#draft-preview", Static)
        content = Text("No attachments or pastes.\nCtrl+O attaches a file.\nCtrl+V pastes from the clipboard.",
                       style=MUTED)
        if index is not None and index < len(self._draft_items):
            item = self._draft_items[index]
            if item.image is not None:
                content = self._image_preview(item.image)
            elif item.text:
                content = tui_markdown(item.text[:3500] + ("\n\n…" if len(item.text) > 3500 else ""))
            else:
                content = Text(clean(item.label))
        preview.update(content)
        self.query_one("#draft-preview-scroll").scroll_home(animate=False)

    def _image_preview(self, path: Path) -> Text:
        try:
            with Image.open(path) as image:
                width, height = image.size
            sidebar_width = self.query_one("#sidebar").content_size.width
            cols = min(max(1, sidebar_width - 2), 2 * width * 9 // height or 1)
            rows = min(9, max(1, round(cols * height / (2 * width))))
            text = Text(f"{clean(path.name)} · {width}×{height}\n", no_wrap=True)
            for row in block_rows(path, cols, rows):
                text.append("\n")
                for cell in row:
                    text.append(cell.text, cell.style)
            return text
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return Text("Image preview unavailable.", style=CORAL)

    def on_resize(self, event: events.Resize) -> None:
        if (self._terminal_size is not None and event is not self._settled_resize
                and (self.on_phone or event.size.width < COMPACT_WIDTH)):
            # A phone's keyboard slides open through many sizes. Wait for the
            # last of them, keeping Textual from laying out the rest.
            event.stop()
            event.prevent_default()
            if self._resize_settling is not None:
                self._resize_settling.stop()
            self._resize_settling = self.set_timer(self.SETTLE_SECONDS, self._resize_settled)
            return
        # Textual updates App.size only after this handler has run.
        self._terminal_size = event.size
        self._fit_masthead(event.size.width)
        if self.query("#sidebar"):
            self._set_sidebar_visibility()
            self.call_after_refresh(self._refresh_preview)
            self.call_after_refresh(self._resize_composer)

    def _resize_settled(self) -> None:
        self._resize_settling = None
        # Asked now rather than remembered: events can arrive late, and a frame
        # taller than the terminal piles its last rows onto one flickering line.
        size = self._real_size()
        self._settled_resize = events.Resize(size, size)
        self.post_message(self._settled_resize)

    def _real_size(self) -> Size:
        measure = getattr(self._driver, "_get_terminal_size", None)
        size = measure() if measure is not None else getattr(self._driver, "_size", None)
        return Size(*size) if size else self.size

    def _check_size(self) -> None:
        """Catch a resize that was never announced."""
        if self._resize_settling is None and self._real_size() != self.size:
            self._resize_settled()

    def _display(self, screen: Screen, renderable: RenderableType | None) -> None:
        if isinstance(renderable, CompositorUpdate) and not self.is_inline:
            renderable = Unscrolled(renderable)
        super()._display(screen, renderable)

    def _resize_composer(self) -> None:
        room = max(1, min(8, self.size.height // 4))
        self.composer.styles.height = min(room, max(2, self.composer.wrapped_document.height))

    def _refresh_preview(self) -> None:
        view = self.query_one("#draft-list", OptionList)
        self._show_draft_preview(view.highlighted)

    @property
    def compact(self) -> bool:
        """Whether the terminal only has room for one pane, as on a phone."""
        return (self._terminal_size or self.size).width < COMPACT_WIDTH

    def _set_sidebar_visibility(self) -> None:
        compact = self.compact
        # Every blink resends the line being typed.
        self.composer.cursor_blink = not self.on_phone
        crossed = self._was_compact is not None and compact != self._was_compact
        if crossed:
            # A choice made for one form factor does not carry to the other,
            # as when a phone takes over a desktop's session.
            self._sidebar_override = None
        sidebar = self.query_one(Sidebar)
        focused = self.screen_stack[0].focused
        stranded = focused is not None and sidebar in focused.ancestors
        before = self._was_compact
        self.sidebar_open = (
            not compact if self._sidebar_override is None else self._sidebar_override)
        self.query_one("#workspace").set_class(self.drawer_open, "-overlay")
        sidebar.set_open(self.sidebar_open, sliding=compact and before is True)
        if compact != self._was_compact:
            self._was_compact = compact
            self._refresh_side_tabs()
        if crossed and stranded and not self.sidebar_open:
            self.screen_stack[0].set_focus(self.composer)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "remove_attachment" and not self.query("#draft-list:focus"):
            return False
        if action == "focus_attachments" and isinstance(self.focused, TranscriptLog):
            return False  # tab walks messages there
        if action == "clear_draft" and isinstance(self.focused, Input):
            return False  # ctrl+u clears the field being typed in
        if action == "undo_clear" and self._cleared is None:
            return False
        if action in {
            "undo_clear", "new_chat", "choose_model", "toggle_history", "focus_attachments", "back_to_composer", "toggle_sidebar", "attach_file",
            "clipboard_paste", "clear_draft", "history_up", "history_down", "remove_attachment",
        } and self.screen is not self.screen_stack[0]:
            return False
        return super().check_action(action, parameters)

    def action_focus_attachments(self) -> None:
        if self.query_one("#draft-list").has_focus:
            self.action_back_to_composer()
            return
        self._set_side("message")
        if not self.sidebar_open:
            self._sidebar_override = True
            self._set_sidebar_visibility()
        view = self.query_one("#draft-list", OptionList)
        view.focus()
        self.call_after_refresh(self._refresh_preview)

    def action_back_to_composer(self) -> None:
        if self.screen is self.screen_stack[0]:
            if self.active_log is not None and self.active_log.unmark():
                return
            if self.drawer_open:
                self.close_drawer()
            elif self.composer.has_focus:
                self.close_archive()
            elif self.compact:
                self._sidebar_override = None
                self._set_sidebar_visibility()
            self.composer.focus()

    def action_toggle_sidebar(self) -> None:
        self._sidebar_override = not self.sidebar_open
        self._set_sidebar_visibility()
        if not self._sidebar_override:
            self.action_back_to_composer()
        else:
            self.call_after_refresh(self._refresh_preview)

    def action_history_up(self) -> None:
        if self.active_log is not None:
            self.active_log.scroll_page_up(animate=False)

    def action_history_down(self) -> None:
        if self.active_log is not None:
            self.active_log.scroll_page_down(animate=False)

    def action_clear_draft(self) -> None:
        if self.screen is self.screen_stack[0] and not self.composer.read_only:
            self.clear_draft()

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)
        if not self.is_headless:
            self.run_worker(lambda: clipboard_copy(text), thread=True, group="clipboard")

    def copy_marked(self) -> bool:
        """Copy the text dragged over in the transcript. False if there is none."""
        log = self.active_log if self.screen is self.screen_stack[0] else None
        text = log.marked_markdown if log is not None else ""
        if not text:
            return False
        self.copy_to_clipboard(text)
        log.unmark()
        self.notify(f"{icons.COPY} Copied.", timeout=2)
        return True

    def clear_typed(self) -> bool:
        """Empty a focused composer, offering it back. False if there was nothing to do."""
        composer = self.composer
        if not composer.has_focus or composer.read_only or not composer.text:
            return False
        self._cleared = ClearedDraft(
            composer.text, tuple(self._pastes), frozenset(self._staged_images))
        composer.clear()
        self._show_undo(True)
        return True

    def _show_undo(self, showing: bool) -> None:
        for button in self.query(UndoClear):
            button.display = showing

    @on(Button.Pressed, "#undo-clear")
    def _undo_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_undo_clear()

    def action_undo_clear(self) -> None:
        if self._cleared is None or self.composer.read_only:
            return
        cleared, self._cleared = self._cleared, None
        self._show_undo(False)
        # Anything typed since the clear is kept below the restored message.
        since = self.composer.text
        self.composer.text = cleared.text + (f"\n{since}" if since else "")
        self._pastes = list(dict.fromkeys([*cleared.pastes, *self._pastes]))
        self._staged_images |= cleared.images
        self.composer.move_cursor(self.composer.document.end)
        self.composer.focus()
        self.refresh_drafts()

    def clear_draft(self) -> None:
        self._cleared = None
        self._show_undo(False)
        self.composer.clear()
        self.documents.clear()
        self._pastes.clear()
        self._staged_images.clear()
        self.refresh_drafts()

    def action_attach_file(self) -> None:
        if not self.can_attach or self.composer.read_only:
            return

        def add(value: str | None) -> None:
            if not value:
                return
            try:
                path = Path(value).expanduser().resolve()
                if path.suffix.lower() in (".png", ".jpeg", ".jpg", ".webp", ".gif"):
                    if any(char in str(path) for char in "]\n\r"):
                        raise ChatGPTError("This file path cannot be used as an image attachment")
                    with path.open("rb") as image_file:
                        image_data(path.name, image_file.read(MAX_IMAGE_BYTES + 1))
                    self._insert_paste(f"[!!{path}]", image=True)
                else:
                    self.documents.append(load_document(path))
                self.refresh_drafts()
            except (ChatGPTError, OSError, ValueError) as exc:
                self.notify(str(exc), title="Attachment not added", severity="error")
            self.composer.focus()

        self.push_screen(AttachPath(), add)

    async def action_clipboard_paste(self) -> None:
        if not self.composer.has_focus or self.composer.read_only:
            return
        if self._clipboard_dir is None:
            self._clipboard_dir = TemporaryDirectory(prefix="gpty-paste-")
        try:
            text = await asyncio.to_thread(clipboard_paste, self._clipboard_dir.name)
        except ChatGPTError as exc:
            if not self.clipboard:
                self.notify(str(exc), title="Paste failed", severity="warning")
                return
            self._insert_paste(self.clipboard)
            return
        # Only the clipboard helper can create an image in this private folder.
        match = REFERENCE.fullmatch(text)
        image = bool(match and Path(match[1]).parent == Path(self._clipboard_dir.name)
                     and Path(match[1]).is_file())
        if image and not self.can_attach:
            self.notify("This backend does not accept images.", severity="warning")
            return
        self._insert_paste(text, image=image)

    def _insert_paste(self, text: str, *, image: bool = False) -> None:
        if self.composer.read_only:
            return
        if image:
            self._staged_images.add(text)
        else:
            self.remember_paste(text)
        result = self.composer.replace(text, *self.composer.selection, maintain_selection_offset=False)
        self.composer.move_cursor(result.end_location)
        self.refresh_drafts()

    def action_remove_attachment(self) -> None:
        view = self.query_one("#draft-list", OptionList)
        index = view.highlighted
        if not view.has_focus or index is None or not self._draft_items or self.composer.read_only:
            return
        item = self._draft_items[index]
        if item.document_index is not None:
            del self.documents[item.document_index]
        elif item.marker:
            start = self.composer.text.index(item.marker)
            before = self.composer.text[:start].split("\n")
            row, column = len(before) - 1, len(before[-1])
            self.composer.delete((row, column), (row, column + len(item.marker)))
            if item.marker not in self.composer.text:
                self._staged_images.discard(item.marker)
        else:
            return
        self.refresh_drafts()

    @on(OptionList.OptionSelected, "#draft-list")
    def _enter_preview(self) -> None:
        if self._draft_items:
            self.query_one("#draft-preview-scroll").focus()

    def on_unmount(self) -> None:
        if self._clipboard_dir is not None:
            self._clipboard_dir.cleanup()
