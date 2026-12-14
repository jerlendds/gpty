"""Textual agent harness workspace and prompt library."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from rich.console import Group, RenderableType
from rich.syntax import Syntax
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import (
    Button,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
    TextArea,
)

from gpty import icons
from gpty.attachments import REFERENCE
from gpty.aurora import (
    CORAL,
    FAINT,
    GOLD,
    INK,
    KIND_COLORS,
    MINT,
    MUTED,
    VIOLET,
    Barred,
    Horizon,
    Spinner,
    heading,
    status_text,
    view_tabs,
)
from gpty.folding import Fold
from gpty.harness.ash_adapter import AshEventSink, strip_bind_marker
from gpty.harness.chatgpt_model import ChatGPTModel, load_chatgpt_model
from gpty.harness.engine import Harness, HarnessConfig
from gpty.harness.model import StubModel, describe_model
from gpty.harness.prompts import Prompt, PromptLibrary, parse_tags
from gpty.harness.protocol import partial_text
from gpty.harness.state import (
    PROMPT_OFFSET_KEY,
    Event,
    EventKind,
    load_state,
    save_state,
)
from gpty.harness.tools import default_tools
from gpty.harness.views import (
    ContextMap,
    branch_palettes,
    event_files,
    graph,
    localized,
    ordered_branches,
    visible_content,
)
from gpty.images import IMAGE_SUFFIXES
from gpty.inline_images import InlineImage
from gpty.rendering import TUI_CODE_THEME, clean, tui_markdown
from gpty.workspace import (
    WORKSPACE_CSS,
    Composer,
    LogMessage,
    Sidebar,
    TranscriptLog,
    UndoClear,
    WorkspaceApp,
)

VIEWS = {
    "stream": f"{icons.STREAM} STREAM",
    "graph": f"{icons.BRANCH} GRAPH",
    "context": f"{icons.CONTEXT} CONTEXT",
}

# Enter-with-modifier spellings observed across terminals and Textual versions.
SUBMIT_KEYS = frozenset(
    {
        "ctrl+enter",
        "ctrl+return",
    }
)


def _is_modified_enter(key: str) -> bool:
    _modifier, separator, base = key.rpartition("+")
    return bool(separator) and base in ("enter", "return", "\r", "\n")


HARNESS_CSS = """
#view-tabs {
    width: auto;
    height: 1;
    link-style: none;
    link-color: $g-muted;
    link-background: $g-ground;
    link-color-hover: $g-bright;
    link-background-hover: $g-raised;
}
.view {
    height: 1fr;
    padding: 1 2;
    background: $g-ground;
    scrollbar-size-vertical: 1;
    scrollbar-color: $g-line;
    scrollbar-background: $g-ground;
}
.view > Static { height: auto; }
#graph-body { text-wrap: nowrap; text-overflow: ellipsis; }
#branch-list {
    height: auto;
    max-height: 7;
    margin-bottom: 1;
    background: $g-rail;
    scrollbar-size-vertical: 1;
    scrollbar-color: $g-line;
    scrollbar-background: $g-rail;
}
#branch-list:focus { background-tint: $foreground 0%; }
#branch-list > ListItem { padding: 0 1; background: $g-rail; color: $g-ink; }
#branch-list > ListItem:hover { background: $g-raised; }
#branch-list > ListItem.-highlight { background: $g-select; color: $g-ink; text-style: none; }
#inspector { height: 1fr; }
#inspector-body { height: auto; color: $g-ink; }
#inspector-scroll { height: 1fr; }
"""
PROMPT_CSS = """
PromptPalette {
    align: center middle;
    background: $g-ground 70%;
}

#prompt-dialog {
    width: 86%;
    height: 82%;
    background: $g-rail;
    border: round $g-accent;
}

#prompt-heading {
    height: 3;
    padding: 1;
    color: $g-accent;
    text-style: bold;
}

#prompt-search {
    margin: 0 1 1 1;
    background: $g-ground;
    border: round $g-line;
    color: $g-ink;
}
#prompt-search:focus { border: round $g-accent; background-tint: $foreground 0%; }

#prompt-columns {
    height: 1fr;
}

#prompt-list {
    width: 32;
    border-right: solid $g-line;
    background: $g-rail;
}

#prompt-list > ListItem {
    padding: 0 1;
    background: $g-rail;
    color: $g-ink;
}

#prompt-list > ListItem.-highlight {
    background: $g-select;
    color: $g-ink;
    text-style: none;
}

#prompt-preview {
    width: 1fr;
    height: 1fr;
    padding: 1 2;
    background: $g-ground;
    color: $g-ink;
    overflow-y: auto;
}

#prompt-bar { display: none; height: 1; }
#prompt-bar Button {
    width: 1fr;
    min-width: 0;
    height: 1;
    border: none;
    text-style: bold;
}
#prompt-close, #prompt-new, #prompt-remove { background: $g-raised; color: $g-ink; margin-right: 1; }
#prompt-insert { background: $g-accent; color: $g-ground; }
#prompt-insert.-off, #prompt-remove.-off { background: $g-raised; color: $g-faint; }

PromptEditor, PromptRemoval {
    align: center middle;
    background: $g-ground 70%;
}
#editor-dialog {
    width: 86%;
    height: 82%;
    padding: 0 1;
    background: $g-rail;
    border: round $g-accent;
}
#removal-dialog {
    width: 60;
    max-width: 100%;
    height: auto;
    padding: 1 2;
    background: $g-rail;
    border: round $g-accent;
}
#editor-heading, #removal-heading { height: 1; margin: 1 0; color: $g-accent; text-style: bold; }
#removal-detail { color: $g-ink; margin-bottom: 1; }
#editor-title, #editor-tags {
    background: $g-ground;
    border: round $g-line;
    color: $g-ink;
}
#editor-title:focus, #editor-tags:focus { border: round $g-accent; background-tint: $foreground 0%; }
#editor-body { height: 1fr; background: $g-ground; border: round $g-line; }
#editor-body:focus { border: round $g-accent; }
#editor-bar, #removal-bar { height: 1; margin: 1 0 0 0; }
#editor-bar Button, #removal-bar Button {
    width: 1fr;
    min-width: 0;
    height: 1;
    border: none;
    text-style: bold;
}
#editor-cancel, #removal-keep { background: $g-raised; color: $g-ink; margin-right: 1; }
#editor-save, #removal-confirm { background: $g-accent; color: $g-ground; }
PromptEditor.-phone #editor-dialog { width: 100%; height: 100%; border: none; }

/* A phone: the whole screen, a list to thumb through, the chosen prompt
   below it, and buttons for what the keys would do. */
PromptPalette.-phone { background: $g-ground; }
PromptPalette.-phone #prompt-dialog { width: 100%; height: 100%; border: none; }
PromptPalette.-phone #prompt-heading { height: 1; padding: 0 1; }
PromptPalette.-phone #prompt-search { margin: 0 0 1 0; }
PromptPalette.-phone #prompt-columns { layout: vertical; }
PromptPalette.-phone #prompt-list {
    width: 100%;
    height: 1fr;
    border-right: none;
    border-bottom: solid $g-line;
}
PromptPalette.-phone #prompt-preview { width: 100%; height: 40%; padding: 0 1; }
PromptPalette.-phone #prompt-bar { display: block; layout: horizontal; }
"""

@dataclass(frozen=True, slots=True)
class PromptChoice:
    prompt: Prompt


class PromptSelected(Message):
    def __init__(self, prompt: Prompt) -> None:
        super().__init__()
        self.prompt = prompt


class PromptEditor(ModalScreen[Prompt | None]):
    """Write a new prompt into the library; it is saved as Markdown."""

    CSS = PROMPT_CSS

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save", priority=True),
    ]

    def __init__(self, library: PromptLibrary, body: str = "") -> None:
        super().__init__()
        self.library = library
        self.body = body

    def compose(self) -> ComposeResult:
        with Vertical(id="editor-dialog"):
            yield Label(
                f"{icons.PROMPTS} NEW PROMPT" if self.phone
                else f"{icons.PROMPTS} NEW PROMPT  /  ctrl+s save  /  esc cancel",
                id="editor-heading",
            )
            yield Input(placeholder="Title", id="editor-title")
            yield Input(placeholder="Tags, separated by commas (optional)", id="editor-tags")
            yield TextArea(self.body, id="editor-body", soft_wrap=True)
            with Horizontal(id="editor-bar"):
                for button in (Button(f"{icons.CLOSE} CANCEL", id="editor-cancel"),
                               Button("✓ SAVE", id="editor-save")):
                    button.can_focus = False
                    yield button

    @property
    def phone(self) -> bool:
        return self.app.compact or self.app.on_phone

    def on_mount(self) -> None:
        self.set_class(self.phone, "-phone")
        self.query_one("#editor-title", Input).focus()

    @on(Input.Submitted)
    def _next_field(self, event: Input.Submitted) -> None:
        event.stop()
        self.focus_next()

    @on(Button.Pressed, "#editor-cancel")
    def _cancel_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_cancel()

    @on(Button.Pressed, "#editor-save")
    def _save_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_save()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        title = self.query_one("#editor-title", Input).value
        tags = parse_tags(self.query_one("#editor-tags", Input).value)
        body = self.query_one("#editor-body", TextArea).text
        try:
            prompt = self.library.add(title, body, tags)
        except ValueError as exc:
            self.notify(str(exc), severity="warning")
            missing = "#editor-title" if not title.strip() else "#editor-body"
            self.query_one(missing).focus()
            return
        except OSError as exc:
            self.notify(str(exc), severity="error", title="Could not save the prompt")
            return
        self.dismiss(prompt)


class PromptRemoval(ModalScreen[bool]):
    """Ask before a saved prompt is deleted."""

    CSS = PROMPT_CSS

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape,n", "dismiss(False)", "Keep"),
        Binding("y,enter", "dismiss(True)", "Remove"),
    ]

    def __init__(self, prompt: Prompt) -> None:
        super().__init__()
        self.prompt = prompt

    def compose(self) -> ComposeResult:
        with Vertical(id="removal-dialog"):
            yield Label("Remove this prompt?", id="removal-heading")
            detail = Text()
            detail.append(self.prompt.title, style=f"bold {GOLD}")
            if self.prompt.path is not None:
                detail.append(f"\nDeletes {self.prompt.path}", style=FAINT)
            yield Static(detail, id="removal-detail")
            with Horizontal(id="removal-bar"):
                for button in (Button("KEEP  n", id="removal-keep"),
                               Button("REMOVE  y", id="removal-confirm")):
                    button.can_focus = False
                    yield button

    @on(Button.Pressed, "#removal-keep")
    def _keep_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(False)

    @on(Button.Pressed, "#removal-confirm")
    def _remove_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(True)


class PromptPalette(ModalScreen[Prompt | None]):
    CSS = PROMPT_CSS

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "cancel", "Close"),
        Binding("enter", "insert", "Insert"),
        Binding("ctrl+n", "new", "New prompt", priority=True),
        Binding("ctrl+d", "remove", "Remove prompt", priority=True),
        Binding("ctrl+j", "down", "Down", show=False),
        Binding("ctrl+k", "up", "Up", show=False),
    ]

    def __init__(self, library: PromptLibrary, draft: str = "") -> None:
        super().__init__()
        self.library = library
        self.draft = draft  # what a new prompt starts from
        self.visible_prompts: list[Prompt] = []

    def compose(self) -> ComposeResult:
        with Container(id="prompt-dialog"):
            yield Label(
                f"{icons.PROMPTS} PROMPT LIBRARY" if self.phone
                else f"{icons.PROMPTS} PROMPT LIBRARY  /  enter insert  /  ctrl+n new"
                     "  /  ctrl+d remove  /  esc close",
                id="prompt-heading",
            )
            yield Input(
                placeholder=f"{icons.SEARCH} Filter prompts" if self.phone
                else f"{icons.SEARCH} Filter prompts by title, tag, or contents…",
                id="prompt-search",
            )
            with Horizontal(id="prompt-columns"):
                yield ListView(id="prompt-list")
                yield Static(id="prompt-preview")
            with Horizontal(id="prompt-bar"):
                for button in (Button(f"{icons.CLOSE} CLOSE", id="prompt-close"),
                               Button("+ NEW", id="prompt-new"),
                               Button("− REMOVE", id="prompt-remove"),
                               Button("✓ INSERT", id="prompt-insert")):
                    button.can_focus = False
                    yield button

    @property
    def phone(self) -> bool:
        return self.app.compact or self.app.on_phone

    def on_mount(self) -> None:
        self.set_class(self.phone, "-phone")
        self._populate("")
        if self.phone:
            # Focusing the search would raise the keyboard over the list.
            self.query_one("#prompt-list", ListView).focus()
        else:
            self.query_one("#prompt-search", Input).focus()

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(self.phone, "-phone")

    @on(Button.Pressed, "#prompt-close")
    def _close_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_cancel()

    @on(Button.Pressed, "#prompt-insert")
    def _insert_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_insert()

    @on(Button.Pressed, "#prompt-new")
    def _new_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_new()

    @on(Button.Pressed, "#prompt-remove")
    def _remove_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_remove()

    @property
    def current(self) -> Prompt | None:
        index = self.query_one("#prompt-list", ListView).index
        if index is None or not 0 <= index < len(self.visible_prompts):
            return None
        return self.visible_prompts[index]

    def action_new(self) -> None:
        def saved(prompt: Prompt | None) -> None:
            if prompt is None:
                return
            self.query_one("#prompt-search", Input).value = ""
            self._populate("", select=prompt.id)
            self.notify(f"Saved {prompt.title!r}.", timeout=2)

        self.app.push_screen(PromptEditor(self.library, self.draft), saved)

    def action_remove(self) -> None:
        prompt = self.current
        if prompt is None:
            return
        if prompt.builtin:
            self.notify(f"{prompt.title!r} is built in and cannot be removed.", severity="warning")
            return

        def answered(remove: bool | None) -> None:
            if not remove:
                return
            try:
                self.library.remove(prompt.id)
            except OSError as exc:
                self.notify(str(exc), severity="error", title="Could not remove the prompt")
                return
            index = self.query_one("#prompt-list", ListView).index or 0
            self._populate(self.query_one("#prompt-search", Input).value, index=index)
            self.notify(f"Removed {prompt.title!r}.", timeout=2)

        self.app.push_screen(PromptRemoval(prompt), answered)

    @on(Input.Changed, "#prompt-search")
    def search_changed(self, event: Input.Changed) -> None:
        self._populate(event.value)

    @on(ListView.Highlighted, "#prompt-list")
    def highlighted(self, event: ListView.Highlighted) -> None:
        index = event.list_view.index
        if index is None or not 0 <= index < len(self.visible_prompts):
            return

        prompt = self.visible_prompts[index]
        self._refresh_remove()
        tags = "  ".join(f"[{tag}]" for tag in prompt.tags)
        preview = Text()
        preview.append(prompt.title, style=f"bold {GOLD}")
        preview.append("\n")
        preview.append(tags, style=MINT)
        preview.append("\n\n")
        preview.append(prompt.body, style=INK)
        self.query_one("#prompt-preview", Static).update(preview)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_insert(self) -> None:
        view = self.query_one("#prompt-list", ListView)
        index = view.index

        if index is None or not 0 <= index < len(self.visible_prompts):
            return

        self.dismiss(self.visible_prompts[index])

    def action_down(self) -> None:
        self.query_one("#prompt-list", ListView).action_cursor_down()

    def action_up(self) -> None:
        self.query_one("#prompt-list", ListView).action_cursor_up()

    def _populate(self, query: str, *, select: str | None = None, index: int = 0) -> None:
        self.visible_prompts = self.library.search(query)
        view = self.query_one("#prompt-list", ListView)
        view.clear()

        for prompt in self.visible_prompts:
            tags = " ".join(prompt.tags[:2])
            label = Text()
            label.append(prompt.title, style="bold")
            if tags:
                label.append(f"\n{tags}", style=FAINT)
            view.append(ListItem(Static(label)))

        if self.visible_prompts:
            ids = [prompt.id for prompt in self.visible_prompts]
            view.index = ids.index(select) if select in ids else min(index, len(ids) - 1)
        else:
            self.query_one("#prompt-preview", Static).update(
                Text("No prompt matches." if self.library.prompts else
                     "No prompts yet. Press ctrl+n to add one.", style=FAINT))
        self.query_one("#prompt-insert", Button).set_class(not self.visible_prompts, "-off")
        self._refresh_remove()

    def _refresh_remove(self) -> None:
        prompt = self.current
        self.query_one("#prompt-remove", Button).set_class(prompt is None or prompt.builtin, "-off")


class HarnessApp(WorkspaceApp):
    TITLE = "gpty"

    CSS = WORKSPACE_CSS + HARNESS_CSS

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "submit", "Run", priority=True),
        Binding("ctrl+enter", "submit", "Run", priority=True),
        # Only terminals speaking the Kitty keyboard protocol (or with
        # modifyOtherKeys) can tell Ctrl+Enter from Enter. Everywhere else one
        # of these arrives instead, so all four submit.
        Binding("alt+enter", "submit", "Run", priority=True, show=False),
        Binding("ctrl+j", "submit", "Run", priority=True, show=False),
        Binding("ctrl+p", "prompts", "Prompts", priority=True),
        Binding("ctrl+b", "fork", "Fork", priority=True),
        Binding("ctrl+c", "interrupt", "Cancel/Quit", priority=True),
        Binding("ctrl+z", "quit", "Quit", priority=True),
        Binding("ctrl+l", "focus_composer", "Compose"),
        Binding("f2", "toggle_inspector", "Inspector"),
        Binding("f4", "next_view", "Views"),
        Binding("alt+1", "show_view('stream')", "Stream", priority=True, show=False),
        Binding("alt+2", "show_view('graph')", "Graph", priority=True, show=False),
        Binding("alt+3", "show_view('context')", "Context", priority=True, show=False),
    ]

    busy = reactive(False)
    # How long a first ctrl+c stays armed for a confirming second press.
    QUIT_WINDOW_SECONDS = 3.0

    def __init__(
        self,
        harness: Harness,
        *,
        ash_sink: AshEventSink | None = None,
        state_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.harness = harness
        self.can_attach = isinstance(harness.model, ChatGPTModel)
        self.ash_sink = ash_sink
        self.state_path = state_path
        self.prompts = PromptLibrary.load()
        self._run_task: asyncio.Task[None] | None = None
        self._quit_armed = False
        self._quit_timer: Timer | None = None
        self._mounted = False
        self._view = "stream"
        self._run_started = 0.0
        # Set by on_paste; consumed by the very next Enter so a bracketed paste
        # ash sends (paste text, then a raw \r to "press enter") submits
        # instead of only inserting a newline. See on_key.
        self._just_pasted = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="workspace"):
            with Vertical(id="conversation"):
                with Horizontal(id="masthead"):
                    library = Button(f"{icons.PROMPTS} library", id="library-button",
                                     classes="phone-only", tooltip="Prompt library · ctrl+p")
                    library.can_focus = False
                    yield from self.masthead("gpty / harness", (library,))
                    yield Static(id="view-tabs")
                yield Horizon("▔")
                yield TranscriptLog(
                    "Describe a task, then ctrl+s to run it.",
                    "ctrl+r history · ctrl+p prompts · f4 views",
                )
                yield TranscriptLog(id="archive-log")
                with VerticalScroll(id="graph-view", classes="view"):
                    yield Static(id="graph-body")
                with VerticalScroll(id="context-view", classes="view"):
                    yield Static(id="context-body")
                with Vertical(id="composer-wrap"):
                    yield Horizon("▔", id="composer-rule")
                    with Horizontal(id="composer-head"):
                        yield Label("COMPOSE · Enter for newline", id="composer-title")
                        yield self.model_button()
                        yield Spinner()
                        yield Button(f"{icons.SEND} RUN  ctrl+s", id="run-button", variant="primary")
                    yield Composer(
                        id="composer", language="markdown", show_line_numbers=False,
                        tab_behavior="focus",
                        placeholder="What should we build, fix, or understand?",
                    )
                    yield Label(id="status")
                    yield UndoClear()
            with Sidebar(id="sidebar"):
                yield Static(id="side-tabs")
                with Vertical(id="side-message"):
                    yield Label(f"{icons.BRANCH} Branches", classes="side-heading")
                    yield ListView(id="branch-list")
                    yield from self.attachment_panel()
                    with Vertical(id="inspector"):
                        yield Label(f"{icons.CONTEXT} Branch state · F2", classes="side-heading")
                        with VerticalScroll(id="inspector-scroll"):
                            yield Static(id="inspector-body")
                yield from self.history_panel()

    def on_mount(self) -> None:
        self._mounted = True
        self.query_one("#inspector").display = False
        self.action_show_view("stream")
        self.set_interval(1.0, self._tick_status)
        self._set_sidebar_visibility()
        self.refresh_drafts()
        self.watch_busy(False)
        self.harness.on_event = self._event_arrived
        if isinstance(self.harness.model, ChatGPTModel):
            self.harness.model.on_text = self.receive_text
        self._branch_changed()
        self.refresh_model()
        self.query_one("#composer", TextArea).focus()

        backend = self.harness.model
        if isinstance(backend, StubModel):
            self.notify(
                backend.reason,
                title="No model backend",
                severity="warning",
                timeout=15,
            )

    def on_unmount(self) -> None:
        self._mounted = False
        if self._quit_timer is not None:
            self._quit_timer.stop()
            self._quit_timer = None
        close = getattr(self.harness.model, "close", None)
        if callable(close):
            close()
        if self.ash_sink is not None:
            self.ash_sink.close()

    def watch_busy(self, busy: bool) -> None:
        if not self._mounted:
            return

        self._run_started = time.monotonic()
        self.sending = busy
        self.set_running(busy)
        self._refresh_status()
        button = self.query_one("#run-button", Button)
        button.label = f"{icons.STOP} CANCEL  ctrl+c" if busy else f"{icons.SEND} RUN  ctrl+s"
        button.set_class(busy, "-running")

    def _tick_status(self) -> None:
        if self._mounted and self.busy:
            self._refresh_status()

    def _refresh_status(self) -> None:
        if self.busy:
            elapsed = int(time.monotonic() - self._run_started)
            text = status_text(
                "RUNNING", GOLD, [f"{elapsed // 60}:{elapsed % 60:02d}"],
                [("ctrl+c", "cancel (twice to quit)")], self.palette,
            )
        else:
            # A stub never reaches chatgpt.com; say so on every idle frame
            # rather than in a notification that fades.
            stub = isinstance(self.harness.model, StubModel)
            text = status_text(
                f"{icons.DISABLED} NO MODEL BACKEND" if stub else f"{icons.ACTIVE} READY",
                CORAL if stub else self.palette.accent,
                [self.harness.state.active_branch.name],
                [("ctrl+s", "run"), ("↑", "messages"), ("ctrl+r", "history"),
                 ("f4", "views"), ("ctrl+t", "model"), ("ctrl+p", "prompts"),
                 ("ctrl+n", "new"), ("ctrl+b", "fork"), ("ctrl+z", "quit")],
                self.palette,
            )
        self.query_one("#status", Label).update(self.selection_status() or text)

    @property
    def model_client(self) -> object | None:
        return getattr(self.harness.model, "client", None)

    def model_changed(self) -> None:
        super().model_changed()
        self._refresh_inspector()

    def selection_changed(self) -> None:
        if self._mounted:
            self._refresh_status()

    @property
    def history_root(self) -> Path:
        client = getattr(self.harness.model, "client", None)
        return getattr(getattr(client, "archive", None), "root", super().history_root)

    @property
    def motion(self) -> bool:
        # ash records this PTY; an idle screen should stay idle there.
        return super().motion and self.ash_sink is None

    def _branch_changed(self) -> None:
        """Repaint everything for the active branch, in that branch's color."""
        state = self.harness.state
        self.set_palette(branch_palettes(state)[state.active_branch_id])
        self._refresh_branches()
        self._render_all_events()
        self._refresh_inspector()
        self._refresh_status()
        self._refresh_tabs()
        self._refresh_view()

    def _refresh_tabs(self) -> None:
        self.query_one("#view-tabs", Static).update(
            view_tabs(self._views(), self._view, self.palette)
        )

    def _views(self) -> dict[str, str]:
        # A saved conversation is a guest: it has a tab only while it is open.
        return VIEWS if self._archived is None else {**VIEWS, "archive": f"{icons.HISTORY} SAVED"}

    def _view_pane(self) -> Widget:
        panes = {"stream": "#event-log", "archive": "#archive-log"}
        return self.query_one(panes.get(self._view, f"#{self._view}-view"))

    def _show_archive(self, showing: bool) -> None:
        self.action_show_view("archive" if showing else "stream")

    def close_archive(self) -> None:
        if self._archived is not None:
            self._archived = None
            if self._view == "archive":
                self.action_show_view("stream")
            else:
                self._refresh_tabs()

    def _refresh_view(self) -> None:
        state = self.harness.state
        if self._view == "graph":
            self.query_one("#graph-body", Static).update(graph(state))
            # A following view keeps following; the newest work is at the end.
            self._view_pane().scroll_end(animate=False)
        elif self._view == "context":
            self.query_one("#context-body", Static).update(ContextMap(
                state.ancestry(),
                len(self.harness.context.build(state).render()),
                self.harness.config.context,
                self.palette,
            ))

    def action_show_view(self, name: str) -> None:
        self._view = name
        self.query_one("#event-log").display = name == "stream"
        self.query_one("#graph-view").display = name == "graph"
        self.query_one("#context-view").display = name == "context"
        self.query_one("#archive-log").display = name == "archive"
        if isinstance(self.focused, TranscriptLog) and not self.focused.display:
            self.composer.focus()
        self._refresh_tabs()
        self._refresh_view()

    def action_next_view(self) -> None:
        names = list(self._views())
        self.action_show_view(names[(names.index(self._view) + 1) % len(names)])

    def action_history_up(self) -> None:
        self._view_pane().scroll_page_up(animate=False)

    def action_history_down(self) -> None:
        self._view_pane().scroll_page_down(animate=False)

    def on_paste(self, event: events.Paste) -> None:
        """Track composer pastes and leave the ash submit shortcut intact."""
        if self.composer.has_focus:
            self.remember_paste(event.text)
            self._just_pasted = True

    async def on_key(self, event: events.Key) -> None:
        """Submit on any Enter carrying a modifier.

        Terminals disagree on what Ctrl/Shift/Alt+Enter emit and Textual names
        them accordingly: ctrl+enter under the Kitty keyboard protocol, ctrl+j
        (LF) on most others, and spellings such as 'ctrl+\r' elsewhere. Bare
        Enter is left to the TextArea as a newline.

        The one exception is a bare Enter immediately after a paste: this is
        exactly the byte pattern a driving process types (bracketed paste,
        then a raw \r to "press enter"), which is how ash delivers a message
        typed in the browser -- there is no separate submit keystroke it can
        send. A human pasting text and then pressing Enter reads the same way
        ("send what I just pasted"), so this does not need to distinguish the
        two.
        """
        key = event.key
        if key in ("enter", "return"):
            if self._just_pasted and self.composer.has_focus:
                self._just_pasted = False
                event.stop()
                event.prevent_default()
                await self.action_submit()
            return
        self._just_pasted = False
        if key in SUBMIT_KEYS or _is_modified_enter(key):
            event.stop()
            event.prevent_default()
            await self.action_submit()

    @on(Button.Pressed, "#library-button")
    def _library_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_prompts()

    @on(Button.Pressed, "#run-button")
    async def run_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if self.busy:
            self.harness.cancel()
            return
        await self.action_submit()

    async def action_submit(self) -> None:
        if self.busy:
            return

        composer = self.query_one("#composer", TextArea)
        text = composer.text.rstrip()

        if not text:
            return

        if self.ash_sink is not None:
            text = strip_bind_marker(text)

        images = tuple(item.marker for item in self._draft_images(text) if item.marker)
        documents = tuple(self.documents)
        if images:
            text = REFERENCE.sub(
                lambda match: f"[Image: {Path(match[1]).name}]" if match[0] in images else match[0],
                text,
            )
        if documents:
            text += "\n\nAttached: " + ", ".join(doc.name for doc in documents)
        self.clear_draft()
        self.action_show_view("stream")
        self.busy = True

        async def run() -> None:
            try:
                if documents or images:
                    await self.harness.submit(text, documents=documents, image_markers=images)
                else:
                    await self.harness.submit(text)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self.notify(
                    f"{type(exc).__name__}: {exc}",
                    title="Harness failure",
                    severity="error",
                )
            finally:
                # The app can be torn down mid-run (ctrl+c twice, ctrl+z), and
                # this task outlives it; refreshing gone widgets would raise.
                self.busy = False
                self._run_task = None
                if self.ash_sink is not None:
                    self.ash_sink.status("idle")
                if self._mounted:
                    self._refresh_branches()
                    self._refresh_inspector()

        self._run_task = asyncio.create_task(run())

    def action_interrupt(self) -> None:
        """Ctrl+C copies highlighted text, clears the draft, or cancels a run; pressing it again quits."""
        if self.copy_marked():
            return
        if self.screen is self.screen_stack[0] and self.clear_typed():
            if self.busy:
                self.notify("Draft cleared. Press ctrl+c again to cancel the run.", timeout=3)
            else:
                self._arm_quit("Draft cleared. Press ctrl+c again to quit.")
            return

        if self._quit_armed:
            self.exit()
            return

        if self.busy:
            self.harness.cancel()
            self._arm_quit("Run cancelled. Press ctrl+c again to quit.")
        else:
            self._arm_quit("Press ctrl+c again to quit (or ctrl+z).")

    def action_undo_clear(self) -> None:
        super().action_undo_clear()
        # Taking the message back means staying.
        if self._quit_timer is not None:
            self._quit_timer.stop()
        self._disarm_quit()

    def _arm_quit(self, message: str) -> None:
        self._quit_armed = True
        if self._quit_timer is not None:
            self._quit_timer.stop()
        self._quit_timer = self.set_timer(self.QUIT_WINDOW_SECONDS, self._disarm_quit)
        self.notify(
            message,
            title="Interrupt",
            severity="warning",
            timeout=self.QUIT_WINDOW_SECONDS,
        )

    def _disarm_quit(self) -> None:
        self._quit_armed = False
        self._quit_timer = None

    def action_focus_attachments(self) -> None:
        self._just_pasted = False
        super().action_focus_attachments()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        # A dialog's own keys (ctrl+s saves a prompt) come before these.
        if action in {"submit", "prompts", "fork"} and self.screen is not self.screen_stack[0]:
            return False
        return super().check_action(action, parameters)

    def action_focus_composer(self) -> None:
        self.query_one("#composer", TextArea).focus()

    def action_prompts(self) -> None:
        def insert(prompt: Prompt | None) -> None:
            if prompt is None:
                return

            composer = self.query_one("#composer", TextArea)
            existing = composer.text

            if existing and not existing.endswith("\n"):
                existing += "\n"

            composer.text = existing + prompt.body
            composer.focus()
            composer.move_cursor((composer.document.line_count - 1, 0))

        draft = self.query_one("#composer", TextArea).text
        self.push_screen(PromptPalette(self.prompts, draft), insert)

    def action_fork(self) -> None:
        if self.busy:
            self.notify(
                "Cancel the active run before forking.",
                severity="warning",
            )
            return

        branch = self.harness.state.active_branch
        sibling_count = sum(
            1
            for item in self.harness.state.branches.values()
            if item.parent_branch_id == branch.id
        )

        created = self.harness.state.fork(f"{branch.name}.{sibling_count + 1}")

        self._branch_changed()
        self.notify(f"Forked {created.name}")

    def action_new_chat(self) -> None:
        if self.busy:
            self.notify(
                "Cancel the active run before starting a new chat.",
                severity="warning",
            )
            return
        self.close_archive()
        self.harness.state.new_chat()
        if self.state_path is not None:
            save_state(self.harness.state, self.state_path)
        self._branch_changed()
        self.action_show_view("stream")
        self.composer.focus()

    def action_toggle_inspector(self) -> None:
        self._set_side("message")
        inspector = self.query_one("#inspector", Vertical)
        inspector.display = not inspector.display
        if inspector.display and not self.sidebar_open:
            self.action_toggle_sidebar()

    @on(ListView.Selected, "#branch-list")
    def branch_selected(self, event: ListView.Selected) -> None:
        if self.busy:
            self.notify(
                "Cancel the active run before switching branches.",
                severity="warning",
            )
            return

        index = event.list_view.index
        branches = ordered_branches(self.harness.state)

        if index is None or not 0 <= index < len(branches):
            return

        self.harness.switch_branch(branches[index].id)
        self._branch_changed()

    def _event_arrived(self, event: Event) -> None:
        # Harness.submit runs as a task on this app's event loop, so the
        # callback already arrives on the UI thread; call_from_thread would
        # reject it.
        if self.ash_sink is not None:
            self.ash_sink.handle(event)
        if self.state_path is not None:
            save_state(self.harness.state, self.state_path)
        streamed = self.end_stream()
        if not self._mounted:
            return
        self._render_event(event, stream=streamed and event.kind is EventKind.MODEL)
        self._refresh_inspector()
        self._refresh_view()

    def _refresh_branches(self) -> None:
        view = self.query_one("#branch-list", ListView)
        view.clear()

        branches = ordered_branches(self.harness.state)
        palettes = branch_palettes(self.harness.state)
        active_id = self.harness.state.active_branch_id
        active_index = 0

        for index, branch in enumerate(branches):
            if branch.id == active_id:
                active_index = index

            marker = icons.ACTIVE if branch.id == active_id else icons.INACTIVE
            # ancestry(None) means "the active branch", so an empty one is its own case.
            events = self.harness.state.ancestry(branch.head_id) if branch.head_id else []
            color = palettes[branch.id].accent

            line = Text()
            line.append(
                f"{marker} ",
                style=color,
            )
            line.append(branch.name, style=f"bold {color}" if branch.id == active_id else "")
            line.append(f"\n  {len(events)} events ", style=FAINT)
            # The branch's recent shape: one pip per event, colored by kind.
            for event in events[-8:]:
                line.append("▪", style=KIND_COLORS[event.kind.value])

            view.append(ListItem(Static(line)))

        if branches:
            # Until the cleared rows are really gone, an index would land on them.
            def highlight() -> None:
                view.index = None
                view.index = active_index

            self.call_after_refresh(highlight)

    def _render_all_events(self) -> None:
        log = self.query_one("#event-log", TranscriptLog)
        log.clear()
        self._archived_images.clear()
        self.refresh_drafts()

        for event in self.harness.state.ancestry():
            self._render_event(event)

    def readable(self, text: str) -> str:
        return partial_text(text)

    def live_entries(self, text: str) -> tuple[RenderableType, ...]:
        style = KIND_COLORS[EventKind.MODEL.value]
        head = heading(f"{icons.ASSISTANT} MODEL", style)
        head.append("  receiving", style=FAINT)
        return head, Barred(tui_markdown(text, overflow=True), style)

    def _render_event(self, event: Event, *, stream: bool = False) -> None:
        log = self.query_one("#event-log", TranscriptLog)

        glyph, title = {
            EventKind.USER: (icons.USER, "USER"),
            EventKind.MODEL: (icons.ASSISTANT, "MODEL"),
            EventKind.TOOL_CALL: (icons.TOOL, "TOOL"),
            EventKind.TOOL_RESULT: (icons.RESULT, "RESULT"),
            EventKind.SYSTEM: (icons.SYSTEM, "SYSTEM"),
            EventKind.COMPACTION: (icons.COMPACT, "COMPACT"),
            EventKind.ERROR: (icons.ERROR, "ERROR"),
        }[event.kind]
        style = KIND_COLORS[event.kind.value]

        head = heading(f"{glyph} {title}", style, filled=event.kind is EventKind.USER)
        head.append(
            f"  {event.id[-8:]}  {event.created_at:%H:%M:%S}",
            style=FAINT,
        )

        # The event log is a projection. The session contract rides on the first
        # user event, but showing it verbatim would bury the task, so name it
        # instead; HarnessState still holds the full text that was sent.
        content = visible_content(event)
        if content != event.content:
            offset = event.metadata[PROMPT_OFFSET_KEY]
            head.append(f"  + instructions ({offset:,} chars)", style=VIOLET)

        content = localized(event, content)
        saved: list[RenderableType] = []
        shown: set[str] = set()
        for file in event_files(event):
            path = file["path"]
            if path is None:
                name = clean(file["source"]).rsplit("/", 1)[-1]
                saved += [Text(), Text(f"Could not download {name}", style=CORAL)]
                continue
            if path in shown:
                continue
            shown.add(path)
            saved.append(Text())
            if Path(path).suffix.lower() in IMAGE_SUFFIXES:
                saved.append(InlineImage(Path(path)))
                if Path(path) not in self._archived_images:
                    # Newest first, so it is the one the sidebar previews.
                    self._archived_images.insert(0, Path(path))
                    self.refresh_drafts()
            if path not in content:
                saved.append(Text(clean(path), style=MUTED))

        if event.kind is EventKind.TOOL_RESULT:
            fold = Fold(f"{glyph} {title}", content, style, extras=tuple(saved),
                        detail=f"{event.id[-8:]}  {event.created_at:%H:%M:%S}")
            log.append(message=LogMessage(content), fold=fold)
            return
        if event.kind in (EventKind.MODEL, EventKind.USER):
            body = tui_markdown(content, overflow=True)
        elif event.kind == EventKind.TOOL_CALL:
            body = Syntax(clean(content), "json", theme=TUI_CODE_THEME, word_wrap=True)
        else:
            body = Text(clean(content), style=style)
        entries = (head, Barred(Group(body, *saved) if saved else body, style), Text())
        message = LogMessage(content, yours=event.kind is EventKind.USER)
        if stream:
            log.stream(*entries, message=message, done=True)
        else:
            log.append(*entries, message=message)

    def _refresh_inspector(self) -> None:
        state = self.harness.state
        branch = state.active_branch
        ancestry = state.ancestry()

        kinds: dict[str, int] = {}
        for event in ancestry:
            kinds[event.kind.value] = kinds.get(event.kind.value, 0) + 1

        context = self.harness.context.build(state)
        context_chars = len(context.render())
        config = self.harness.config.context

        text = Text()
        text.append("BRANCH\n", style=f"bold {self.palette.accent}")
        text.append(f"name     {branch.name}\n")
        text.append(f"id       {branch.id}\n", style=FAINT)
        text.append(f"head     {branch.head_id or '∅'}\n\n", style=FAINT)

        text.append("CONTEXT\n", style=f"bold {self.palette.accent}")
        text.append(f"chars    {context_chars:,}\n")
        text.append(f"budget   {config.usable_chars:,}\n")
        ratio = context_chars / max(1, config.usable_chars)
        text.append(f"fill     {ratio:.0%}\n\n")

        text.append("EVENTS\n", style=f"bold {self.palette.accent}")
        for kind, count in sorted(kinds.items()):
            text.append(f"{kind:<12} {count}\n")

        text.append("\nBACKEND\n", style=f"bold {self.palette.accent}")
        text.append(f"{describe_model(self.harness.model)}\n", style=GOLD)

        text.append("\nMODEL CONTRACT\n", style=f"bold {self.palette.accent}")
        text.append("text → JSON protocol\n", style=MINT)
        text.append("no durable model state\n", style=MINT)
        text.append("one tool request / step\n", style=MINT)

        self.query_one("#inspector-body", Static).update(text)


def build_app(
    *,
    credentials: str | None = None,
    tokens: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    workspace: Path | None = None,
    client: object | None = None,
    system: Path | None = None,
    state_path: Path | None = None,
    ash_event_file: str | Path | None = None,
    per_step_conversation: bool = False,
) -> HarnessApp:
    """Assemble the harness. ``client`` reuses an already-built ChatGPTClient.

    ``ash_event_file`` defaults to the ``ASH_EVENT_FILE`` environment
    variable ash sets for every adapter session it spawns; see
    :mod:`gpty.harness.ash_adapter`. ``state_path`` defaults to a file
    alongside it so a crashed or restarted session can resume, and otherwise
    the harness starts with fresh, in-memory state only.
    """
    backend = load_chatgpt_model(
        client=client,
        credentials=credentials,
        tokens=tokens,
        model=model,
        thinking=thinking,
    )
    backend.per_step_conversation = per_step_conversation

    if ash_event_file is None:
        ash_event_file = os.environ.get("ASH_EVENT_FILE")
    ash_sink = AshEventSink.open(ash_event_file)

    if state_path is None and ash_event_file:
        state_path = Path(ash_event_file).with_name("harness-state.json")
    state = load_state(state_path) if state_path is not None else None

    harness = Harness(
        model=backend,
        tools=default_tools(workspace),
        config=HarnessConfig(instructions_path=system, inference_interval_seconds=5.0),
        state=state,
    )
    return HarnessApp(harness, ash_sink=ash_sink, state_path=state_path)


def run(client: object, **kwargs) -> None:
    """Drive the harness with a client owned by the caller."""
    build_app(client=client, **kwargs).run()
