"""Inline image entries that share the chat transcript's scrolling viewport."""

from __future__ import annotations

import base64
import io
import math
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image
from rich.segment import Segment
from rich.style import Style

from gpty.archive import references
from gpty.images import render_style, saved_images
from gpty.transcript import message_entry


@dataclass(eq=False)
class ImageEntry:
    path: Path
    expanded: bool = False


@dataclass
class ImageRow:
    image: ImageEntry
    row: int
    columns: int
    rows: int


def message_items(messages, client, *, skip_user=False):
    available = set(saved_images(client))
    manifest = getattr(client, "archive_manifest", [])
    root = getattr(client, "archive_path", None)
    sources = {
        item["source"]: Path(root) / item["file"]
        for item in manifest
        if root
        and item.get("source")
        and item.get("status") == "saved"
        and item.get("file")
    }
    items, included = [], set()
    for message in messages:
        entry = message_entry(message)
        if entry is None or skip_user and entry["label"] == "user":
            continue
        text = (
            f"**{entry['label']}**\n\n{entry['text']}"
            if entry["is_trace"]
            else entry["text"]
        )
        items.extend(
            ["", ("You: " if entry["label"] == "user" else "Assistant: ") + text]
        )
        for source in references(message):
            path = sources.get(source)
            if path and path.resolve() in available and path not in included:
                items.append(ImageEntry(path))
                included.add(path)
    for path in sorted(available - {p.resolve() for p in included}):
        items.append(ImageEntry(path))
    return items


@lru_cache(maxsize=64)
def image_dimensions(path):
    with Image.open(path) as image:
        return image.size


def image_layout(entry, width, max_rows):
    pixels_x, pixels_y = image_dimensions(entry.path)
    columns = max(1, min(width, int(max_rows * 2 * pixels_x / pixels_y)))
    rows = max(1, min(max_rows, math.ceil(columns * pixels_y / pixels_x / 2)))
    return [ImageRow(entry, row, columns, rows) for row in range(rows)]


@lru_cache(maxsize=32)
def image_crop(path, first, count, rows):
    """Crop offscreen rows at source resolution; never reduce to cell pixels."""
    with Image.open(path) as original:
        image = original.convert("RGBA")
        top = round(first * image.height / rows)
        bottom = max(top + 1, round((first + count) * image.height / rows))
        cropped = image.crop((0, top, image.width, min(bottom, image.height)))
        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG")
        return buffer.getvalue()


def native_image(row, count, options):
    style, _ = render_style(options)
    if style not in ("kitty", "iterm2"):
        return None
    payload = base64.b64encode(
        image_crop(row.image.path, row.row, count, row.rows)
    ).decode("ascii")
    if style == "iterm2":
        return f"\x1b]1337;File=inline=1;width={row.columns};height={count};preserveAspectRatio=1:{payload}\x07"
    image_id = zlib.crc32(str(row.image.path).encode()) or 1
    chunks = [payload[index : index + 4096] for index in range(0, len(payload), 4096)]
    result = []
    for index, chunk in enumerate(chunks):
        params = (
            f"a=T,f=100,t=d,q=2,i={image_id},c={row.columns},r={count},"
            if index == 0
            else ""
        )
        result.append(f"\x1b_G{params}m={int(index < len(chunks) - 1)};{chunk}\x1b\\")
    return "".join(result)


def clear_native(entries, options):
    style, _ = render_style(options)
    if style != "kitty":
        return ""
    return "".join(
        f"\x1b_Ga=d,d=i,i={zlib.crc32(str(entry.path).encode()) or 1},q=2\x1b\\"
        for entry in entries
    )


class InlineImage:
    """A Rich renderable that draws an image in half-blocks, fitted to the pane."""

    MAX_COLUMNS = 80
    MAX_ROWS = 24

    def __init__(self, path: Path) -> None:
        self.path = path

    def __rich_console__(self, console, options):
        try:
            width = min(options.max_width, self.MAX_COLUMNS)
            layout = image_layout(ImageEntry(self.path), width, self.MAX_ROWS)
            lines = block_rows(self.path, layout[0].columns, layout[0].rows)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            yield Segment("Image preview unavailable.")
            yield Segment.line()
            return
        for line in lines:
            yield from line
            yield Segment.line()


@lru_cache(maxsize=32)
def block_rows(path, columns, rows):
    with Image.open(path) as image:
        if image.has_transparency_data:
            # Dark line art on nothing would vanish into a dark terminal.
            image = image.convert("RGBA")
            paper = Image.new("RGBA", image.size, "white")
            image = Image.alpha_composite(paper, image)
        image = image.convert("RGB").resize((columns, rows * 2))
        return [
            [
                Segment(
                    "▀",
                    Style(
                        color="#%02x%02x%02x" % image.getpixel((x, y * 2)),
                        bgcolor="#%02x%02x%02x" % image.getpixel((x, y * 2 + 1)),
                    ),
                )
                for x in range(columns)
            ]
            for y in range(rows)
        ]
