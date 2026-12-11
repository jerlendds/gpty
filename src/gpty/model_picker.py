"""The dialog that chooses a model and how hard it thinks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from rich.text import Text
from textual import events, on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, OptionList, Static
from textual.widgets.option_list import Option

from gpty import debuglog, icons
from gpty.aurora import FAINT, INK, MUTED, hexed
from gpty.chatgpt import THINKING_LEVELS, level_label
from gpty.models import Choice, choices
from gpty.rendering import clean

# (model slug, thinking effort, family)
Selection = tuple[str, str | None, str]


class ModelPicker(ModalScreen[Selection | None]):
    CSS = """
    ModelPicker { align: center middle; }
    #model-dialog {
        width: 76;
        max-width: 96%;
        height: auto;
        max-height: 90%;
        padding: 1 2;
        background: $g-raised;
        color: $g-ink;
    }
    #model-body { height: auto; scrollbar-size-vertical: 1; }
    #model-close { display: none; }
    .model-heading { color: $g-accent; text-style: bold; }
    #model-list {
        height: auto;
        max-height: 10;
        margin: 1 0;
        padding: 0;
        border: none;
        background: $g-raised;
        scrollbar-size-vertical: 1;
    }
    #model-list:focus { border: none; background-tint: $foreground 0%; }
    #model-list > .option-list--option-highlighted { background: $g-select; color: $g-ink; }
    #thinking-levels {
        height: auto;
        text-overflow: clip;
        margin: 1 0;
        link-style: none;
        link-color: $g-ink;
        link-background: $g-raised;
        link-color-hover: $g-bright;
        link-background-hover: $g-select;
    }
    #model-foot { height: 1; }
    #model-note { width: 1fr; height: 1; color: $g-muted; text-wrap: nowrap; text-overflow: ellipsis; }
    #model-use {
        width: auto;
        min-width: 14;
        height: 1;
        border: none;
        background: $g-accent;
        color: $g-ground;
        text-style: bold;
    }
    /* On a phone it has the whole screen, and its buttons never scroll away. */
    ModelPicker.-phone #model-dialog {
        width: 100%; max-width: 100%; height: 100%; max-height: 100%; padding: 0 1;
    }
    ModelPicker.-phone #model-body { height: 1fr; }
    ModelPicker.-phone #model-list {
        margin: 0 0 1 0; max-height: 100;
    }
    ModelPicker.-phone #thinking-levels {
        margin: 0 0 1 0;
    }
    ModelPicker.-phone #model-note { display: none; }
    /* A phone's tap may arrive a row low (see the masthead), so where there is
       room to spare the buttons have one. */
    ModelPicker.-phone.-roomy #model-foot { height: 2; }
    ModelPicker.-phone.-roomy #model-foot Button { height: 2; content-align: center top; }
    ModelPicker.-phone #model-use { width: 1fr; }
    ModelPicker.-phone #model-close {
        display: block;
        width: 1fr;
        height: 1;
        border: none;
        margin-right: 1;
        background: $g-select;
        color: $g-ink;
    }
    #model-use:hover { background: $g-bright; color: $g-ground; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Close", priority=True),
        Binding("enter", "use", "Use", priority=True),
        Binding("left", "step(-1)", "Less thinking", priority=True),
        Binding("right", "step(1)", "More thinking", priority=True),
    ]

    def __init__(
        self,
        titles: dict[str, str],
        *,
        slug: str,
        level: str,
        family: str,
        load: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        """``titles`` maps model slugs to names; ``load`` fetches a better one."""
        super().__init__()
        self.slug, self.family, self.load = slug, family, load
        # What was asked for, kept while passing models that do not offer it.
        self.wanted = level
        self.choices = choices(titles, slug, family)

    def compose(self) -> ComposeResult:
        self.set_class(self.phone, "-phone")
        self.set_class(self.app.size.height >= self.ROOMY_HEIGHT, "-roomy")
        with Vertical(id="model-dialog"):
            model = (Label("MODEL  ↑ ↓", classes="model-heading"), OptionList(id="model-list"))
            thinking = (Label("THINKING  ← →", classes="model-heading"),
                        Static(id="thinking-levels"))
            with VerticalScroll(id="model-body", can_focus=False):
                # A phone may have room for only the first, and the list can be long.
                yield from (*thinking, *model) if self.phone else (*model, *thinking)
            with Horizontal(id="model-foot"):
                yield Static(id="model-note")
                close = Button(f"{icons.CLOSE} CLOSE", id="model-close")
                close.can_focus = False
                yield close
                button = Button("✓ USE" if self.phone else "USE  enter", id="model-use")
                button.can_focus = False
                yield button

    def on_mount(self) -> None:
        debuglog.log("picker open", phone=self.phone, size=tuple(self.app.size),
                     classes=sorted(self.classes))
        self._fill(self.family)
        self.query_one("#model-list", OptionList).focus()
        if self.load is not None:
            self._note("Loading your models…")
            self._fetch()

    @work
    async def _fetch(self) -> None:
        debuglog.log("models loading")
        try:
            titles = await asyncio.to_thread(self.load)
        except Exception as exc:  # noqa: BLE001 - the known models still work
            debuglog.log("models failed", error=type(exc).__name__)
            self._note(f"Could not load your models ({clean(str(exc))}).")
            return
        debuglog.log("models loaded", count=len(titles))
        chosen = self.choice.family
        self.choices = choices(titles, self.slug, self.family)
        self._fill(chosen)
        self._note("")

    def _fill(self, family: str) -> None:
        view = self.query_one("#model-list", OptionList)
        view.clear_options()
        for choice in self.choices:
            in_use = choice.family == self.family
            label = Text(no_wrap=True, overflow="ellipsis")
            label.append(" ● " if in_use else " ○ ", style=self.app.palette.accent if in_use else FAINT)
            label.append(clean(choice.title), style=f"bold {INK}" if in_use else INK)
            label.append(f"  {clean(choice.family)}", style=MUTED)
            view.add_option(Option(label))
        families = [choice.family for choice in self.choices]
        view.highlighted = families.index(family) if family in families else 0
        self._show_levels()

    @property
    def choice(self) -> Choice:
        return self.choices[self.query_one("#model-list", OptionList).highlighted or 0]

    @property
    def level(self) -> str:
        return self.choice.nearest(self.wanted)

    @on(OptionList.OptionHighlighted)
    def _show_levels(self) -> None:
        choice, chosen = self.choice, self.level
        if self.phone:
            self._stack_levels(choice, chosen)
            return
        ground = hexed(self.app.palette.ground)
        parts = []
        for level in THINKING_LEVELS:
            title = level_label(level, choice.levels.get(level, (None,))[0])
            if level == chosen:
                parts.append(f"[bold {ground} on {self.app.palette.accent}] {title} [/]")
            elif level in choice.levels:
                parts.append(f"[@click=screen.level('{level}')] {title} [/]")
            else:
                parts.append(f"[strike {FAINT}] {title} [/]")
        slug, effort = choice.levels[chosen]
        sends = f"sends {slug}" + (f" · {effort}" if effort else "")
        self.query_one("#thinking-levels", Static).update(
            " ".join(parts) + f"\n\n[{MUTED}]{sends}[/]")

    def _stack_levels(self, choice: Choice, chosen: str) -> None:
        """A row for each level, the whole width of it for a finger."""
        ground, rows = hexed(self.app.palette.ground), []
        for level in THINKING_LEVELS:
            title = level_label(level, choice.levels.get(level, (None,))[0]).ljust(200)
            if level == chosen:
                rows.append(f"[bold {ground} on {self.app.palette.accent}] {icons.ACTIVE} {title}[/]")
            elif level in choice.levels:
                rows.append(f"[@click=screen.level('{level}')] {icons.INACTIVE} {title}[/]")
            else:
                rows.append(f"[{FAINT}] {icons.DISABLED} {title}[/]")
        self.query_one("#thinking-levels", Static).update("\n".join(rows))

    # Rows at which the footer can spare one for a tap that lands low.
    ROOMY_HEIGHT = 20

    @property
    def phone(self) -> bool:
        """Whether to fill the screen. Herdr's phone app may report a desktop's width."""
        return self.app.compact or self.app.on_phone

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(self.phone, "-phone")
        self.set_class(self.app.size.height >= self.ROOMY_HEIGHT, "-roomy")
        if self.query("#thinking-levels"):
            self.call_after_refresh(self._show_levels)

    def _note(self, text: str) -> None:
        self.query_one("#model-note", Static).update(Text(text))
        if text.startswith("Could not") and self.phone:
            self.notify(text, severity="warning")  # there is no room for the note

    def action_step(self, by: int) -> None:
        offered = list(self.choice.levels)
        index = offered.index(self.level) + by
        if 0 <= index < len(offered):
            self.action_level(offered[index])

    def action_level(self, level: str) -> None:
        self.wanted = level
        self._show_levels()

    @on(Button.Pressed, "#model-use")
    def action_use(self) -> None:
        choice = self.choice
        self.dismiss((*choice.levels[self.level], choice.family))

    @on(Button.Pressed, "#model-close")
    def action_cancel(self) -> None:
        self.dismiss(None)
