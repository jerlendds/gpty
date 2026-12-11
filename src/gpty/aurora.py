"""The aurora look: one hue-driven palette and the few widgets that paint with it.

Everything chromatic derives from a single hue. The harness gives each branch
its own, so the color of the room tells you which branch you are standing in.
"""

from __future__ import annotations

import math
import random
import textwrap
from dataclasses import dataclass
from functools import cached_property, lru_cache

from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.strip import Strip
from textual.theme import Theme
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Label

from gpty.icons import SPINNER

BASE_HUE = 158.0
# Successive branches step by the golden angle, so no two neighbors look alike.
GOLDEN_ANGLE = 137.508
# How far around the wheel a gradient travels from the palette's own hue.
SWEEP = 150.0
# The ground stays midnight indigo on every branch; only the light changes.
NIGHT_HUE = 278.0

INK = "#E8E6F5"
MUTED = "#A3A6C6"
FAINT = "#7B80A6"
GOLD = "#FFD27A"
CORAL = "#FF7D8C"
SKY = "#72D7FF"
MINT = "#7DF0B4"
VIOLET = "#C8A6FF"

KIND_COLORS = {
    "user": GOLD,
    "model": INK,
    "tool_call": SKY,
    "tool_result": MINT,
    "system": FAINT,
    "compaction": VIOLET,
    "error": CORAL,
}

type RGB = tuple[int, int, int]


def _linear_rgb(lightness: float, chroma: float, hue: float) -> tuple[float, ...]:
    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )


@lru_cache(maxsize=4096)
def oklch(lightness: float, chroma: float, hue: float) -> RGB:
    """OKLCH to sRGB, giving up chroma rather than hue when out of gamut."""
    rgb = _linear_rgb(lightness, chroma, hue)
    while chroma > 0.004 and not all(-0.0005 <= c <= 1.0005 for c in rgb):
        chroma -= 0.004
        rgb = _linear_rgb(lightness, chroma, hue)

    def encode(c: float) -> int:
        c = min(1.0, max(0.0, c))
        c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        return round(c * 255)

    return encode(rgb[0]), encode(rgb[1]), encode(rgb[2])


def hexed(rgb: RGB) -> str:
    return "#%02x%02x%02x" % rgb


def mix(a: RGB, b: RGB, amount: float) -> RGB:
    return (
        round(a[0] + (b[0] - a[0]) * amount),
        round(a[1] + (b[1] - a[1]) * amount),
        round(a[2] + (b[2] - a[2]) * amount),
    )


@dataclass(frozen=True)
class Palette:
    hue: float = BASE_HUE

    @classmethod
    def for_branch(cls, index: int) -> Palette:
        return cls((BASE_HUE + index * GOLDEN_ANGLE) % 360)

    def tone(self, lightness: float, chroma: float, travel: float = 0.0) -> RGB:
        """A color ``travel`` (0..1) of the way along this palette's sweep."""
        return oklch(round(lightness, 3), round(chroma, 3),
                     round((self.hue + SWEEP * travel) % 360, 1))

    @cached_property
    def ground(self) -> RGB:
        return oklch(0.165, 0.025, NIGHT_HUE)

    @cached_property
    def accent(self) -> str:
        return hexed(self.tone(0.82, 0.18))

    @cached_property
    def variables(self) -> dict[str, str]:
        """CSS variables, referenced as $g-* by the app stylesheets."""
        tones = {
            "g-ground": self.ground,
            "g-rail": oklch(0.2, 0.034, NIGHT_HUE),
            "g-raised": oklch(0.245, 0.046, NIGHT_HUE),
            "g-select": self.tone(0.33, 0.075),
            "g-line": oklch(0.38, 0.07, NIGHT_HUE),
            "g-accent": self.tone(0.82, 0.18),
            "g-bright": self.tone(0.93, 0.09),
            "g-second": self.tone(0.78, 0.14, 0.85),
        }
        return {
            **{name: hexed(rgb) for name, rgb in tones.items()},
            "g-ink": INK, "g-muted": MUTED, "g-faint": FAINT,
            "g-gold": GOLD, "g-coral": CORAL,
        }

    def gradient_text(self, text: str) -> Text:
        result = Text(no_wrap=True)
        for index, char in enumerate(text):
            color = hexed(self.tone(0.84, 0.16, index / max(1, len(text) - 1)))
            result.append(char, style=f"bold {color}")
        return result


def night_theme() -> Theme:
    """Textual's own widgets (toasts, inputs, modals) in matching colors."""
    palette = Palette()
    css = palette.variables
    return Theme(
        name="gpty-aurora",
        primary=css["g-accent"],
        secondary=css["g-second"],
        accent=css["g-accent"],
        warning=GOLD,
        error=CORAL,
        success=MINT,
        foreground=INK,
        background=css["g-ground"],
        surface=css["g-rail"],
        panel=css["g-raised"],
    )


class Barred:
    """A renderable with a colored bar down its left edge."""

    def __init__(self, renderable: RenderableType, color: str) -> None:
        self.renderable = renderable
        self.bar = Style.parse(color)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        inner = options.update_width(max(1, options.max_width - 4))
        # Not render_lines, which would crop a diagram wider than the pane.
        for line in Segment.split_lines(console.render(self.renderable, inner)):
            yield Segment(" ▎ ", self.bar)
            yield from line
            yield Segment.line()


def heading(title: str, color: str, *, filled: bool = False) -> Text:
    """A transcript heading chip; filled for the human's own turns."""
    ground = hexed(Palette().ground)
    text = Text(" ")
    if filled:
        text.append(f" {title} ", style=f"bold {ground} on {color}")
    else:
        text.append("▎ ", style=color)
        text.append(title, style=f"bold {color}")
    return text


class Wordmark(Label):
    """Gradient app title."""

    def __init__(self, title: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.wording = title

    def on_mount(self) -> None:
        self.retint()

    def retint(self) -> None:
        self.update(self.app.palette.gradient_text(self.wording))


class Spinner(Widget):
    """Turns while work is happening, and takes no room otherwise."""

    DEFAULT_CSS = """
    Spinner { width: 3; height: 1; padding: 0 1; display: none; }
    Spinner.-running { display: block; }
    """
    FPS = 10

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._timer: Timer | None = None
        self._frame = 0

    def on_mount(self) -> None:
        self._timer = self.set_interval(1 / self.FPS, self._tick, pause=True)

    def set_running(self, running: bool) -> None:
        self.set_class(running, "-running")
        if self._timer is not None:
            if running and self.app.motion:
                self._timer.resume()
            else:
                self._timer.pause()

    def _tick(self) -> None:
        self._frame += 1
        # One cell is cheap, but not every frame of it over a phone's link.
        if not self.app.on_phone or self._frame % 3 == 0:
            self.refresh()

    def render(self) -> Text:
        return Text(SPINNER[self._frame % len(SPINNER)], style=f"bold {GOLD}")


class Horizon(Widget):
    """A one-row spectral rule. Light runs along it while work is happening."""

    DEFAULT_CSS = "Horizon { height: 1; width: 1fr; }"
    FPS = 20

    def __init__(self, char: str = "━", **kwargs) -> None:
        super().__init__(**kwargs)
        self.char = char
        self._timer: Timer | None = None
        self._phase = 0.0
        self._running = False
        self._pulse_frames = 0

    def on_mount(self) -> None:
        self._timer = self.set_interval(1 / self.FPS, self._tick, pause=not self._running)

    @property
    def lit(self) -> bool:
        return self._running or self._pulse_frames > 0

    def set_running(self, running: bool) -> None:
        self._running = running
        self._wake()

    def pulse(self) -> None:
        """One sweep of light, used when the palette changes."""
        self._phase, self._pulse_frames = 0.0, self.FPS
        self._wake()

    def _wake(self) -> None:
        if self._timer is not None:
            if self.lit and self.app.animation_level != "none":
                self._timer.resume()
            else:
                self._pulse_frames = 0
                self._timer.pause()
        self.refresh()

    def _tick(self) -> None:
        if self.app.on_phone:
            # Still lit, but not worth repainting over a phone's connection.
            self._pulse_frames = 0
            return
        self._phase = (self._phase + 1 / self.FPS) % 1.0
        if self._pulse_frames:
            self._pulse_frames -= 1
            if not self._pulse_frames:
                self._wake()
        self.refresh()

    def render_line(self, y: int) -> Strip:
        width, palette = self.size.width, self.app.palette
        head = self._phase * 1.5 * width - 0.25 * width
        reach = max(4.0, width * 0.16)
        segments = []
        for x in range(width):
            color = palette.tone(0.8, 0.16, x / max(1, width - 1))
            if self.lit:
                glow = math.exp(-(((x - head) / reach) ** 2))
                color = mix(mix(palette.ground, color, 0.4), (255, 255, 255), glow * 0.2)
                color = mix(color, palette.tone(0.93, 0.12, x / max(1, width - 1)), glow)
            segments.append(Segment(self.char, _cell(color, palette.ground)))
        return Strip(segments, width)


@lru_cache(maxsize=16384)
def _cell(foreground: RGB, background: RGB, bold: bool = False) -> Style:
    return Style(color=hexed(foreground), bgcolor=hexed(background), bold=bold)


_GLYPHS = {
    "g": ("", "", ".####", "#...#", "#...#", ".####", "....#", ".###."),
    "p": ("", "", "####.", "#...#", "#...#", "####.", "#....", "#...."),
    "t": (".#..", ".#..", "####", ".#..", ".#..", "..##", "", ""),
    "y": ("", "", "#...#", "#...#", "#...#", ".####", "....#", ".###."),
}


@lru_cache(maxsize=4)
def _wordmark_pixels(scale: int) -> tuple[frozenset[tuple[int, int]], int, int]:
    pixels, left = set(), 0
    for char in "gpty":
        rows = _GLYPHS[char]
        for y, row in enumerate(rows):
            for x, bit in enumerate(row):
                if bit == "#":
                    pixels.update(((left + x) * scale + i, y * scale + j)
                                  for i in range(scale) for j in range(scale))
        left += max(map(len, rows)) + 1
    return frozenset(pixels), (left - 1) * scale, 8 * scale


def _ease(start: float, duration: float, now: float) -> float:
    """0 to 1 over a window of time, arriving gently."""
    progress = min(1.0, max(0.0, (now - start) / duration))
    return 1 - (1 - progress) ** 3


class Nightfall:
    """The empty conversation on a phone: a few stars, a slow comet, the name.

    Every cell a link to a phone repaints costs it bytes and time, so this draws
    few things and changes fewer: a frame is a handful of cells, a few times a
    second. ``frame`` returns every lit cell; callers repaint only those that
    differ from the last frame.
    """

    FPS = 4
    TAIL = "━─··"
    STAR_GLYPHS = "··∙✦"
    COMET_SPEED = 4.0  # cells a second, one a frame
    COMET_REST = 7.0  # seconds of quiet between passes

    def frame(self, width: int, height: int, clock: float, palette: Palette,
              hints: tuple[str, ...]) -> dict[tuple[int, int], tuple[str, str]]:
        cells: dict[tuple[int, int], tuple[str, str]] = {}
        if width < 8 or height < 3:
            return cells
        middle = height // 2
        quiet = range(middle - 2, middle + 4)  # around the name and the hint

        for x, y, period, offset in self._stars(width, height):
            if y in quiet:
                continue
            glow = (math.sin(math.tau * (clock / period + offset)) + 1) / 2
            level = 0 if glow < 0.35 else 1 if glow < 0.7 else 2 if glow < 0.94 else 3
            color = (palette.variables["g-line"], FAINT, MUTED, palette.accent)[level]
            cells[x, y] = self.STAR_GLYPHS[level], color

        # The name, with a glint that walks across it now and then.
        name = "g p t y"
        left = (width - len(name)) // 2
        glint = int(clock * 2) % (len(name) + 9)
        for index, char in enumerate(name):
            if char != " ":
                tone = palette.tone(0.82, 0.16, index / (len(name) - 1))
                if index == glint:
                    tone = mix(tone, (255, 255, 255), 0.6)
                cells[left + index, middle] = char, hexed(tone)
        if hints:
            # Two lines at most, broken between words rather than cut.
            for row, line in enumerate(textwrap.wrap(hints[0], width - 2)[:2]):
                start = (width - len(line)) // 2
                for index, char in enumerate(line):
                    if char != " " and middle + 2 + row < height:
                        cells[start + index, middle + 2 + row] = char, MUTED

        # A comet crosses on a row of its own, then the sky rests.
        travel = (width + len(self.TAIL) + 1) / self.COMET_SPEED
        cycle = travel + self.COMET_REST
        passing = int(clock // cycle)
        head = int((clock % cycle) * self.COMET_SPEED)
        rows = [y for y in range(height) if y not in quiet]
        if rows and head < width + len(self.TAIL) + 1:
            y = random.Random(passing * 7919 + width).choice(rows)
            trail = [(head, "✦", mix(palette.tone(0.9, 0.1), (255, 255, 255), 0.5))]
            for back, char in enumerate(self.TAIL, 1):
                fade = back / (len(self.TAIL) + 1)
                trail.append((head - back, char, palette.tone(0.82 - 0.4 * fade, 0.16 * (1 - fade))))
            for x, char, tone in trail:
                if 0 <= x < width:
                    cells[x, y] = char, hexed(tone) if isinstance(tone, tuple) else tone
        return cells

    @staticmethod
    @lru_cache(maxsize=8)
    def _stars(width: int, height: int) -> tuple[tuple[int, int, float, float], ...]:
        """Where the stars are; the same sky every time for one size of screen."""
        chance = random.Random(width * 1009 + height)
        count = min(26, width * height // 70)
        return tuple(
            (chance.randrange(width), chance.randrange(height),
             chance.uniform(6.0, 15.0), chance.random())
            for _ in range(count)
        )


class AuroraSky:
    """Northern lights over water, two pixels to a cell.

    Pixels are small integer codes into a per-palette color table; runs of equal
    cells collapse into one segment, which keeps both Python and the terminal fast.
    """

    ALTITUDES = 24
    LEVELS = 22
    STAR, RIDGE, MARK = 10_001, 10_002, 10_003

    # The opening: a line of light draws itself across the middle, unfolds into
    # the wordmark, and the sky spreads out from it.
    INTRO_SECONDS = 2.2

    def __init__(self) -> None:
        self._palette: Palette | None = None
        self._colors: dict[int, RGB] = {}

    def _prepare(self, palette: Palette) -> None:
        if palette == self._palette:
            return
        self._palette = palette
        colors = {0: palette.ground, self.STAR: mix(palette.ground, (255, 255, 255), 0.5),
                  self.RIDGE: mix(palette.ground, (0, 0, 0), 0.55), self.MARK: (250, 250, 255)}
        for altitude in range(self.ALTITUDES):
            light = palette.tone(0.76, 0.17, altitude / (self.ALTITUDES - 1))
            for level in range(1, self.LEVELS):
                colors[altitude * self.LEVELS + level] = mix(
                    palette.ground, light, level / (self.LEVELS - 1))
        self._colors = colors

    def pixels(self, width: int, height: int, clock: float) -> list[list[int]]:
        shore = max(1, int(height * 0.72))
        rows = [[0] * width for _ in range(height)]
        dawn = min(1.0, 0.15 + clock / 1.4)
        top, levels, altitudes = shore * 0.55, self.LEVELS, self.ALTITUDES
        sin, exp = math.sin, math.exp

        for x in range(width):
            curtains = []
            for layer in (0.0, 2.4):
                base = shore * (0.66 - layer * 0.07 + 0.11 * sin(x * 0.045 + clock * 0.22 + layer)
                                + 0.05 * sin(x * 0.13 - clock * 0.35 + layer))
                ray = 0.6 + 0.4 * sin(x * 0.33 + 3 * sin(x * 0.06 + clock * 0.2 + layer) + clock * 0.4)
                veil = 0.55 + 0.45 * sin(x * 0.03 - clock * 0.16 + layer * 1.7)
                tall = shore * (0.24 + 0.16 * ray)
                curtains.append((base, ray * veil * dawn * (1.0 - layer * 0.12), tall))
            ridge = shore - height * (0.035 + 0.025 * sin(x * 0.07 + 1) + 0.018 * sin(x * 0.19)
                                      + 0.01 * sin(x * 0.53))
            for y in range(shore):
                if y >= ridge:
                    rows[y][x] = self.RIDGE
                    continue
                light = 0.0
                for base, strength, tall in curtains:
                    above = base - y
                    light += strength * (exp(-above / tall) if above > 0 else max(0.0, 1 + above / 3.5))
                level = min(levels - 1, int(light * 1.25 * (levels - 1)))
                if level > 0:
                    rise = min(0.999, max(0.0, (curtains[0][0] - y) / top))
                    rows[y][x] = int(rise * altitudes) * levels + level
                elif (x * 7919 + y * 104729 + x * y * 31) % 211 == 0:
                    rows[y][x] = self.STAR

        depth = max(1, height - shore)
        for y in range(shore, height):
            far = (y - shore) / depth
            for x in range(width):
                ripple = int(1.6 * sin(y * 1.1 + clock * 1.3 + x * 0.12))
                source = shore - 1 - int((y - shore) * 2.1) + ripple
                code = rows[max(0, min(shore - 1, source))][x]
                if 0 < code < self.STAR:
                    level = int(code % levels * 0.6 * (1 - far))
                    rows[y][x] = code - code % levels + level if level else 0

        return rows

    def _spread(self, rows: list[list[int]], bloom: float, middle: float) -> None:
        """Reveal the sky outward from the middle row, with a soft edge."""
        height, levels = len(rows), self.LEVELS
        reach = max(middle, height - middle, 1.0)
        for y, row in enumerate(rows):
            half = max(1.0, len(row) / 2)
            for x, code in enumerate(row):
                if not code:
                    continue
                distance = math.hypot((x - half) / half, (y - middle) / reach) / 1.415
                light = (bloom * 1.25 - distance) / 0.25
                if light >= 1:
                    continue
                if code >= self.STAR:
                    row[x] = 0
                else:
                    level = int(code % levels * max(0.0, light))
                    row[x] = code - code % levels + level if level else 0

    def _place_mark(self, rows: list[list[int]], drawn: float, unfold: float, rise: float) -> None:
        width, height = len(rows[0]), len(rows)
        shore = max(1, int(height * 0.72))
        for scale in (2, 1):
            mark, mark_width, mark_height = _wordmark_pixels(scale)
            if mark_width + 4 > width or mark_height + 4 > shore:
                continue
            left = (width - mark_width) // 2
            rest = int((shore - mark_height) * 0.46) // 2 * 2
            # Begins at the true middle, and floats up to rest as the sky opens.
            start = height // 2 - mark_height / 2
            upper = start + (rest - start) * rise
            center, half = (mark_height - 1) / 2, mark_width / 2
            if unfold <= 0:
                # One unbroken line; the gaps between letters open with it.
                mark = frozenset((x, 0) for x in range(mark_width))
            for x, y in mark:
                if abs(x + 0.5 - half) <= drawn * half:
                    row = round(upper + center + (y - center) * unfold)
                    rows[min(height - 1, max(0, row))][left + x] = self.MARK
            return

    def render(self, width: int, height: int, clock: float, palette: Palette,
               hints: tuple[str, ...], intro: float | None = None) -> list[Strip]:
        """One frame. ``intro`` is seconds into the opening, None once it is over."""
        if width < 1 or height < 1:
            return []
        self._prepare(palette)
        drawn = unfold = bloom = rise = 1.0
        if intro is not None and intro < self.INTRO_SECONDS:
            drawn, unfold = _ease(0.0, 0.5, intro), _ease(0.4, 0.55, intro)
            bloom, rise = _ease(0.85, 1.35, intro), _ease(0.95, 1.1, intro)
        if bloom > 0:
            rows = self.pixels(width, height * 2, clock)
        else:
            rows = [[0] * width for _ in range(height * 2)]
        if bloom < 1:
            self._spread(rows, bloom, height)
        self._place_mark(rows, drawn, unfold, rise)
        colors = self._colors
        # The line starts as the branch's own color and cools to white.
        colors[self.MARK] = mix(palette.tone(0.85, 0.16), (250, 250, 255), unfold)
        hint_top = max(0, int(height * 0.72) + 2)
        strips = []
        for y in range(height):
            upper, lower = rows[2 * y], rows[2 * y + 1]
            hint = ""
            if 0 <= y - hint_top < len(hints) and len(hints[y - hint_top]) <= width:
                hint = hints[y - hint_top].center(width)
                if bloom < 1:
                    shown = bloom * len(hints[y - hint_top]) / 2
                    hint = "".join(char if abs(x + 0.5 - width / 2) <= shown else " "
                                   for x, char in enumerate(hint))
            segments: list[Segment] = []
            x = 0
            while x < width:
                char = hint[x] if hint else " "
                key = (upper[x], lower[x])
                if char != " ":
                    style = _cell((232, 230, 245), colors[key[1]], y == hint_top)
                    segments.append(Segment(char, style))
                    x += 1
                    continue
                start = x
                while x < width and (upper[x], lower[x]) == key and not (hint and hint[x] != " "):
                    x += 1
                top, bottom = key
                if self.STAR in key:
                    ground = colors[0 if top == self.STAR else top]
                    segments.append(Segment("·" * (x - start), _cell(colors[self.STAR], ground)))
                    continue
                fill = " " if top == bottom else "▀"
                segments.append(Segment(fill * (x - start), _cell(colors[top], colors[bottom])))
            strips.append(Strip(segments, width))
        return strips


def view_tabs(views: dict[str, str], active: str, palette: Palette,
              action: str = "show_view") -> str:
    """Content markup for the clickable view switcher."""
    ground = hexed(palette.ground)
    return " ".join(
        f"[bold {ground} on {palette.accent}] {title} [/]" if name == active
        else f"[{MUTED} @click=app.{action}('{name}')] {title} [/]"
        for name, title in views.items()
    )


def status_text(badge: str, color: str, facts: list[str], hints: list[tuple[str, str]],
                palette: Palette) -> Text:
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append(f" {badge} ", style=f"bold {hexed(palette.ground)} on {color}")
    for fact in facts:
        text.append(f" {fact} ", style=INK)
    for key, label in hints:
        text.append("  ")
        text.append(key, style=f"bold {palette.accent}")
        text.append(f" {label}", style=MUTED)
    return text


