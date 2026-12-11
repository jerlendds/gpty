"""Direct ChatGPT conversation workspace (no harness prompt or tool loop)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from rich.console import Group, RenderableType
from rich.text import Text
from textual import events, on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, Static

from gpty.attachments import REFERENCE, LocalDocument
from gpty.aurora import GOLD, MINT, MUTED, Barred, Horizon, Spinner, heading, status_text
from gpty.chatgpt import ChatGPTClient, ChatGPTError, FileTokenProvider
from gpty.challenge import AutomaticTokenProvider
from gpty.inline_images import InlineImage
from gpty.images import saved_images, show_images
from gpty import icons
from gpty.folding import Fold
from gpty.rendering import clean, tui_markdown
from gpty.sse import Reply
from gpty.transcript import message_entry
from gpty.workspace import (
    WORKSPACE_CSS,
    Composer,
    DraftItem,
    LogMessage,
    Sidebar,
    TranscriptLog,
    UndoClear,
    WorkspaceApp,
)

COMMANDS = (
    "/new · new chat\n"
    "/resume ID · open a conversation\n"
    "/model · choose the model and thinking level\n"
    "/thinking [level] · show or change thinking\n"
    "/images · open the image gallery\n"
    "/tokens PATH · select external tokens\n"
    "/auto · use automatic challenges\n"
    "/quit · exit"
)


class ChatApp(WorkspaceApp):
    CSS = WORKSPACE_CSS
    BINDINGS = [
        Binding("enter,ctrl+s,ctrl+j", "submit_from_editor", "Send", priority=True),
        Binding("ctrl+c", "interrupt", "Clear/Quit", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    accepts_inline_images = True
    can_resume = True

    def __init__(self, client: ChatGPTClient, *, show_inline_images: bool = True) -> None:
        super().__init__()
        self.client = client
        self.show_inline_images = show_inline_images
        self._busy = False
        # The sent (title, text), until there is a reply to show under it.
        self._pending: tuple[str, str] | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="workspace"):
            with Vertical(id="conversation"):
                with Horizontal(id="masthead"):
                    yield from self.masthead("gpty / chat")
                yield Horizon("▔")
                yield TranscriptLog("Say something.", "/help lists commands · ctrl+r opens history")
                yield TranscriptLog(id="archive-log")
                with Vertical(id="composer-wrap"):
                    yield Horizon("▔", id="composer-rule")
                    with Horizontal(id="composer-head"):
                        yield Label("MESSAGE", id="composer-title")
                        yield self.model_button()
                        yield Spinner()
                        yield Button(f"{icons.SEND} SEND", id="run-button")
                    yield Composer(id="composer", language="markdown", tab_behavior="focus",
                                   placeholder="Message ChatGPT")
                    yield Label(id="status", markup=False)
                    yield UndoClear()
            with Sidebar(id="sidebar"):
                yield Static(id="side-tabs")
                with Vertical(id="side-message"):
                    yield from self.attachment_panel()
                yield from self.history_panel()

    def on_mount(self) -> None:
        self._show_history()
        self._set_sidebar_visibility()
        self.refresh_drafts()
        self.composer.focus()
        self._refresh_status()

    def on_paste(self, event: events.Paste) -> None:
        if self.composer.has_focus and not self.composer.read_only:
            self.remember_paste(event.text)

    async def on_key(self, event: events.Key) -> None:
        if event.key in ("shift+enter", "alt+enter", "ctrl+enter") and self.composer.has_focus:
            event.stop()
            event.prevent_default()
            result = self.composer.replace("\n", *self.composer.selection)
            self.composer.move_cursor(result.end_location)

    def draft_items(self) -> list[DraftItem]:
        items = super().draft_items()
        threshold = self.client.big_paste_chars
        body = REFERENCE.sub("", self.composer.text.rstrip())
        if threshold and len(body) > threshold:
            items = [item for item in items if not (item.label == "Pasted text" and item.text == body)]
            items.insert(0, DraftItem("Pasted markdown.md · upload", body))
        return items

    def _refresh_status(self, message: str = "") -> None:
        hints = [] if message else [("↑", "messages"), ("ctrl+r", "history"), ("tab", "previews"), ("/help", "commands")]
        facts = [clean(self.client.thinking), *([clean(message)] if message else [])]
        self.query_one("#status", Label).update(self.selection_status() or status_text(
            clean(self.client.model), GOLD if self._busy else self.palette.accent,
            facts, hints, self.palette))
        self.sending = self._busy
        self.refresh_model()
        self.set_running(self._busy)
        button = self.query_one("#run-button", Button)
        button.disabled = self._busy
        button.label = "WAITING…" if self._busy else f"{icons.SEND} SEND"
        self.composer.read_only = self._busy

    @property
    def history_root(self) -> Path:
        return getattr(getattr(self.client, "archive", None), "root", super().history_root)

    @property
    def model_client(self) -> object | None:
        return self.client

    def model_changed(self) -> None:
        self._refresh_status("Waiting for ChatGPT…" if self._busy else "")

    def selection_changed(self) -> None:
        self._refresh_status("Waiting for ChatGPT…" if self._busy else "")

    def action_new_chat(self) -> None:
        if self._busy:
            self.notify("Wait for the reply before starting a new chat.", severity="warning")
            return
        self.close_archive()
        self.client.new()
        self._archived_images.clear()
        self.query_one("#event-log", TranscriptLog).clear()
        self.refresh_drafts()
        self.composer.focus()

    def action_resume_archived(self) -> None:
        if self._archived is None or self._busy:
            return
        conversation_id = self._archived.id
        self._busy = True
        self._refresh_status("Loading conversation…")
        self._resume(conversation_id)

    def _write_message(self, label: str, text: str, color: str, *, stream: bool = False) -> None:
        log = self.query_one("#event-log", TranscriptLog)
        body = Barred(tui_markdown(text, overflow=True), color) if text else Text()
        entries = (heading(clean(label), color, filled=color == GOLD), body, Text())
        message = LogMessage(text, yours=color == GOLD) if text else None
        if stream:
            log.stream(*entries, message=message, done=True)
        else:
            log.append(*entries, message=message)

    def live_entries(self, text: str) -> tuple[RenderableType, ...]:
        self._write_pending()
        return heading(f"{icons.ASSISTANT} ChatGPT", MINT), Barred(tui_markdown(text, overflow=True), MINT)

    def _write_pending(self) -> None:
        """Move the sent message into the transcript once it is being answered."""
        if self._pending is not None:
            (title, text), self._pending = self._pending, None
            self._write_message(title, text, GOLD)

    def _show_history(self) -> None:
        self.query_one("#event-log", TranscriptLog).clear()
        for message in self.client.resumed_messages:
            entry = message_entry(message)
            if entry is None:
                continue
            if entry["label"].split(" · ")[0] == "Tool":
                fold = Fold(f"{icons.TOOL} {entry['label']}", entry["text"], MINT)
                self.query_one("#event-log", TranscriptLog).append(
                    message=LogMessage(entry["text"]), fold=fold)
                continue
            title = {"user": f"{icons.USER} You", "assistant": f"{icons.ASSISTANT} ChatGPT"}.get(entry["label"], entry["label"])
            self._write_message(
                title, entry["text"], GOLD if entry["label"] == "user" else MINT
            )
        self._refresh_archived_images()

    def _refresh_archived_images(self) -> None:
        if not self.show_inline_images:
            return
        for path in saved_images(self.client):
            if path not in self._archived_images:
                self._archived_images.append(path)
                self.query_one("#event-log", TranscriptLog).append(
                    Barred(Group(InlineImage(path), Text(clean(path.name), style=MUTED)), MINT),
                    Text(),
                )
        self.refresh_drafts()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "submit_from_editor":
            return self.screen is self.screen_stack[0] and self.composer.has_focus
        return super().check_action(action, parameters)

    def action_submit_from_editor(self) -> None:
        if self.composer.has_focus:
            self._submit()

    @on(Button.Pressed, "#run-button")
    def _send_pressed(self) -> None:
        self.composer.focus()
        self._submit()

    def _submit(self) -> None:
        if self._busy:
            return
        text = self.composer.text.rstrip()
        if not text:
            if not self.documents:
                return
            text = "See the attached files."
        self.close_archive()
        name = text.split(maxsplit=1)[0]
        if name in {"/new", "/resume", "/model", "/thinking", "/images", "/tokens", "/auto", "/quit", "/help"}:
            self._command(name, text[len(name):].strip())
            return
        self._busy = True
        self._refresh_status("Waiting for ChatGPT…")
        self._send(text, tuple(self.documents))

    @work
    async def _send(self, text: str, documents: tuple[LocalDocument, ...]) -> None:
        names = [Path(m[1]).name for m in REFERENCE.finditer(text)]
        names.extend(document.name for document in documents)
        title = f"{icons.USER} You" + ("  ·  " + ", ".join(names) if names else "")
        self._pending = (title, REFERENCE.sub("", text).strip())
        self.end_stream()
        try:
            answer = await asyncio.to_thread(
                self.client.send, text, documents=documents, on_text=self.receive_text)
        except Exception as exc:
            self.end_stream()
            self._pending = None
            self.query_one("#event-log", TranscriptLog).stop_printing()
            # Never resend automatically: the server may have accepted the turn.
            self._busy = False
            self._refresh_status("Not confirmed · draft retained")
            self.notify(clean(str(exc)), severity="error", title="Send failed")
            return

        streamed = self.end_stream()
        self._write_pending()
        reply = self.client.last_reply
        self._write_message(f"{icons.ASSISTANT} ChatGPT", reply.display_text if isinstance(reply, Reply) else answer, MINT,
                            stream=streamed)
        self.clear_draft()
        self._refresh_archived_images()
        self._busy = False
        self._refresh_status()
        self.composer.focus()

    def _command(self, name: str, argument: str) -> None:
        try:
            if name == "/quit":
                self.action_quit()
                return
            if name == "/resume":
                if not argument:
                    raise ChatGPTError("Usage: /resume CONVERSATION_ID")
                self._busy = True
                self._refresh_status("Loading conversation…")
                self._resume(argument)
                return
            if name == "/new":
                self.action_new_chat()
            elif name == "/model":
                self.action_choose_model()
            elif name == "/thinking":
                level = self.client.set_thinking(argument) if argument else self.client.thinking
                if argument:
                    self.remember_model(self.client)
                    self.model_changed()
                self._write_message("Thinking", level, MINT)
            elif name == "/tokens":
                if not argument:
                    raise ChatGPTError("Usage: /tokens PATH")
                self.client.token_provider = FileTokenProvider(Path(argument).expanduser())
                self.notify("Token file selected; it will be read on the next send.")
            elif name == "/auto":
                self.client.token_provider = AutomaticTokenProvider()
                self.notify("Automatic challenges enabled.")
            elif name == "/images":
                if not self.client.conversation_id:
                    self.notify("No active conversation.", severity="warning")
                else:
                    with self.suspend():
                        count = show_images(self.client, interactive=True, all_images=True)
                    if not count:
                        self.notify("No downloaded images in this conversation.")
            elif name == "/help":
                self.query_one("#event-log", TranscriptLog).append(Text(COMMANDS))
        except (ChatGPTError, RuntimeError, OSError, ValueError) as exc:
            self.notify(clean(str(exc)), severity="error")
            return
        if name == "/new":
            self.clear_draft()
        else:
            self.composer.clear()
        self._refresh_status()

    @work
    async def _resume(self, conversation_id: str) -> None:
        try:
            await asyncio.to_thread(self.client.resume_conversation, conversation_id)
        except Exception as exc:
            self.notify(clean(str(exc)), severity="error", title="Could not resume")
        else:
            self.close_archive()
            self._archived_images.clear()
            self.clear_draft()
            self._show_history()
        finally:
            self._busy = False
            self._refresh_status()

    def action_interrupt(self) -> None:
        """Ctrl+C copies highlighted text or clears the draft, and quits once there is none."""
        if self.copy_marked():
            return
        if self.screen is self.screen_stack[0] and self.clear_typed():
            return
        self.action_quit()

    def action_quit(self) -> None:
        if self._busy:
            self.notify("Wait for the active request to finish.", severity="warning")
        else:
            self.exit()
