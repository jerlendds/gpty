"""Alternate projections of harness state: the event graph and context budget."""

from __future__ import annotations

from dataclasses import dataclass

from rich.console import Console, ConsoleOptions, Group, RenderResult
from rich.text import Text

from gpty.aurora import CORAL, FAINT, GOLD, INK, KIND_COLORS, MUTED, Palette, hexed
from gpty.harness.context import ContextConfig
from gpty.harness.state import FILES_KEY, PROMPT_OFFSET_KEY, Branch, Event, HarnessState
from gpty.rendering import clean

GRAPH_LIMIT = 500


def ordered_branches(state: HarnessState) -> list[Branch]:
    return sorted(state.branches.values(), key=lambda branch: branch.created_at)


def branch_palettes(state: HarnessState) -> dict[str, Palette]:
    return {branch.id: Palette.for_branch(index)
            for index, branch in enumerate(ordered_branches(state))}


def visible_content(event: Event) -> str:
    """Event text without the session contract that rides on the first turn."""
    offset = event.metadata.get(PROMPT_OFFSET_KEY)
    if isinstance(offset, int) and 0 < offset <= len(event.content):
        return event.content[offset:].lstrip("\n")
    return event.content


def event_files(event: Event) -> list[dict]:
    files = event.metadata.get(FILES_KEY)
    return files if isinstance(files, list) else []


def localized(event: Event, content: str) -> str:
    """Point links that only resolve inside ChatGPT at the saved copies."""
    for file in event_files(event):
        if file["path"]:
            content = content.replace(file["source"], file["path"])
    return content


def graph(state: HarnessState) -> Text:
    """Every branch and event as one lane graph, oldest first."""
    branches = ordered_branches(state)
    lanes = {branch.id: lane for lane, branch in enumerate(branches)}
    colors = [Palette.for_branch(lane).accent for lane in range(len(branches))]
    here = {event.id for event in state.ancestry()}

    rows: list[Event | Branch] = [event for event in state.events.values() if event.branch_id in lanes]
    rows += branches
    # A branch sorts ahead of an event stamped in the same instant.
    rows.sort(key=lambda row: (row.created_at, isinstance(row, Event)))

    first: dict[int, int] = {}
    last: dict[int, int] = {}
    for index, row in enumerate(rows):
        lane = lanes[row.branch_id if isinstance(row, Event) else row.id]
        first.setdefault(lane, index)
        last[lane] = index
        if isinstance(row, Branch) and row.parent_branch_id in lanes:
            last[lanes[row.parent_branch_id]] = index

    skipped = max(0, len(rows) - GRAPH_LIMIT)
    text = Text(no_wrap=True, overflow="ellipsis")
    if skipped:
        text.append(f"{skipped} older entries\n", style=FAINT)
    for index in range(skipped, len(rows)):
        row = rows[index]
        is_event = isinstance(row, Event)
        own = lanes[row.branch_id if is_event else row.id]
        parent = lanes.get(row.parent_branch_id) if isinstance(row, Branch) else None

        for lane in range(len(branches)):
            alive = first.get(lane, index + 1) <= index <= last.get(lane, -1)
            joining = parent is not None and parent <= lane < own
            char = "│" if alive else " "
            if lane == own:
                char = "●" if is_event else "╮" if parent is not None else "◆"
            elif joining:
                char = "├" if lane == parent else "┼" if alive else "─"
            color = colors[lane if not joining or lane == parent else own]
            text.append(char, style=f"bold {color}" if lane == own else color)
            text.append("─" if joining else " ", style=colors[own])
        text.append(" ")

        if isinstance(row, Event):
            lit = row.id in here
            kind = row.kind.value
            preview = " ".join(clean(visible_content(row)[:400]).split())
            text.append(f"{row.created_at.astimezone():%H:%M} ", style=FAINT)
            text.append(f"{kind.replace('_', ' '):<12}", style=KIND_COLORS[kind] if lit else FAINT)
            text.append(preview[:160], style=INK if lit else FAINT)
        else:
            text.append(row.name, style=f"bold {colors[own]}")
            if row.id == state.active_branch_id:
                text.append("  you are here", style=MUTED)
        text.append("\n")

    if not state.events:
        text.append("\nEvents appear here as you work. Fork with ctrl+b.", style=MUTED)
    return text


@dataclass
class ContextMap:
    """How full the next request is, and which events are filling it."""

    events: list[Event]
    sending: int
    config: ContextConfig
    palette: Palette

    ROWS = 8

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        width = max(16, min(options.max_width, 84))
        budget = self.config.usable_chars
        fill = self.sending / budget
        threshold = self.config.compact_at_ratio
        color = CORAL if fill >= 1 else GOLD if fill >= threshold else self.palette.accent

        headline = Text()
        headline.append(f"{fill:.0%}", style=f"bold {color}")
        headline.append(" of the context budget", style=INK)
        detail = Text(f"{self.sending:,} of {budget:,} characters in the next request", style=MUTED)

        gauge = Text(no_wrap=True)
        filled = min(width, round(width * fill))
        mark = min(width - 1, int(width * threshold))
        for x in range(width):
            if x == mark:
                gauge.append("┃", style=GOLD)
            elif x < filled:
                gauge.append("━", style=hexed(self.palette.tone(0.8, 0.16, x / width)))
            else:
                gauge.append("━", style=self.palette.variables["g-line"])
        caption = Text(f"┃ history compacts at {threshold:.0%}", style=FAINT)

        sizes: dict[str, int] = {}
        counts: dict[str, int] = {}
        for event in self.events:
            kind = event.kind.value
            sizes[kind] = sizes.get(kind, 0) + len(event.content)
            counts[kind] = counts.get(kind, 0) + 1
        total = sum(sizes.values())

        columns = width // 2
        cells = columns * self.ROWS
        unit = max(budget, total) / cells
        mosaic = Text(no_wrap=True)
        position = 0
        ends: list[tuple[float, str]] = []
        for event in self.events:
            position += len(event.content)
            ends.append((position / unit, KIND_COLORS[event.kind.value]))
        cursor = 0
        empty = self.palette.variables["g-line"]
        for cell in range(cells):
            while cursor < len(ends) and ends[cursor][0] <= cell:
                cursor += 1
            mosaic.append("■ " if cursor < len(ends) else "· ",
                          style=ends[cursor][1] if cursor < len(ends) else empty)
            if cell % columns == columns - 1 and cell != cells - 1:
                mosaic.append("\n")

        legend = Text()
        for kind, size in sorted(sizes.items(), key=lambda item: -item[1]):
            legend.append("■ ", style=KIND_COLORS[kind])
            legend.append(f"{kind.replace('_', ' '):<13}", style=INK)
            legend.append(f"{size:>8,}  {size / max(1, total):>4.0%}", style=MUTED)
            legend.append(f"  {counts[kind]} event{'s' if counts[kind] != 1 else ''}\n", style=FAINT)
        if not sizes:
            legend.append("Nothing sent on this branch yet.", style=MUTED)

        yield Group(
            headline, detail, Text(), gauge, caption, Text(),
            Text("Branch history", style=f"bold {self.palette.accent}"),
            Text(f"each square is about {unit:,.0f} characters", style=FAINT), Text(),
            mosaic, Text(), legend,
        )
