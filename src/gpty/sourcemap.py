"""Find the Markdown a reader marked in its rendered form.

Rendering drops markup (``**``, ``#``, fences, link brackets) and adds
decoration (bullets, borders, padding), but the words come out in the order
they were written. So the printed characters are matched to the source in a
single forward pass, and a marked stretch of print maps back to the stretch of
source it came from, widened to take in the markup at its edges.
"""

from __future__ import annotations

import re

# Markup that may open a line before the first printed character of it.
_LINE_PREFIX = re.compile(
    r"[ \t]*(?:>[ \t]?)*[ \t]*"
    r"(?:#{1,6}[ \t]+|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d{1,9}[.)][ \t]+|\|[ \t]*)?"
    r"[*_~`]*"
)
_EMPHASIS = "*_~`"
_LINE_TAIL = re.compile(r"[ \t*_~`|\\]*")
_FENCE = re.compile(r"[ \t]*(?:>[ \t]*)*(`{3,}|~{3,})")
# How far ahead in the source a run of print is looked for after a mismatch.
WINDOW = 400


def align(printed: str, source: str) -> list[int | None]:
    """For each printed character, where it was written in the source, if anywhere.

    Whitespace is not printed reliably (wrapping, padding), so leave it out of
    ``printed``; source whitespace is skipped over.
    """
    found: list[int | None] = []
    at, i = 0, 0
    while i < len(printed):
        while at < len(source) and source[at].isspace():
            at += 1
        if at < len(source) and source[at] == printed[i]:
            found.append(at)
            at, i = at + 1, i + 1
            continue
        # Markup in the source, or decoration in the print: find where the
        # print picks up again, nearby.
        compact = printed[i:i + 8]
        # Long runs are sure of themselves; a lone character (a table cell
        # between borders) is only trusted close by.
        for size, window in ((8, WINDOW), (3, WINDOW), (1, 40)):
            jump = _find(source, compact[:size], at, at + window)
            if jump is not None:
                at = jump
                break
        else:
            found.append(None)  # a bullet, a border, a typeset symbol
            i += 1
    return found


def _find(source: str, run: str, start: int, stop: int) -> int | None:
    """Where a run of printed characters begins in the source, whitespace aside."""
    if not run:
        return None
    at = source.find(run[0], start, stop)
    while at != -1:
        j, k = at, 0
        while k < len(run) and j < len(source):
            if source[j].isspace():
                j += 1
            elif source[j] == run[k]:
                j, k = j + 1, k + 1
            else:
                break
        if k == len(run):
            return at
        at = source.find(run[0], at + 1, stop)
    return None


def _fences(source: str) -> list[tuple[int, int, int, int]]:
    """(fence start, content start, content end, fence end) for each fenced block."""
    blocks, opened, offset = [], None, 0
    for line in source.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        found = _FENCE.match(bare)
        if opened is None:
            if found:
                opened = (offset, offset + len(line), found[1])
        elif found and found[1][0] == opened[2][0] and len(found[1]) >= len(opened[2]) \
                and not bare[found.end():].strip():
            content_end = max(opened[1], offset - 1)
            blocks.append((opened[0], opened[1], content_end, offset + len(bare)))
            opened = None
        offset += len(line)
    if opened is not None:
        blocks.append((opened[0], opened[1], len(source.rstrip()), len(source.rstrip())))
    return blocks


def markdown_between(
    printed: str, source: str, first: int, last: int, *, line_start: bool = False
) -> str | None:
    """The source behind printed characters ``first`` to ``last``, both included.

    ``line_start`` says the marking began with the first character printed on
    its line, so markup opening the source line (a heading, list item or quote
    marker) belongs to it. None if none of the marked print came from the source.
    """
    if first == 0 and last == len(printed) - 1:
        return source.strip("\n").rstrip()
    found = align(printed, source)
    inside = [at for at in found[first:last + 1] if at is not None]
    if not inside:
        return None
    start, end = inside[0], inside[-1] + 1
    # Emphasis at an edge comes along when its partner is inside.
    lead, trail = start, end
    while lead and source[lead - 1] in _EMPHASIS:
        lead -= 1
    while trail < len(source) and source[trail] in _EMPHASIS:
        trail += 1
    if lead < start and source[lead:start] in source[start:trail]:
        start = lead
    if end < trail and source[end:trail] in source[start:end]:
        end = trail
    if start and source[start - 1] == "[" and "](" in source[start:end]:
        start -= 1  # a link marked from its label
    if line_start:
        begin = source.rfind("\n", 0, start) + 1
        if _LINE_PREFIX.fullmatch(source, begin, start):
            start = begin
    finish = source.find("\n", end)
    finish = len(source) if finish == -1 else finish
    if _LINE_TAIL.fullmatch(source, end, finish):
        end = finish
    # A whole fenced block keeps its fences.
    for fence_start, content_start, content_end, fence_end in _fences(source):
        if start <= content_start < end and end >= content_end > start:
            start, end = min(start, fence_start), max(end, fence_end)
    return source[start:end].rstrip()
