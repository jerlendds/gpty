"""Diagrams, message-by-message navigation, and the saved conversation browser."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console
from textual.widgets import OptionList

from gpty.archive import ConversationArchive
from gpty.chat_tui import ChatApp
from gpty.harness.state import EventKind
from gpty.history import conversations, read
from gpty.rendering import tui_markdown
from gpty.workspace import TranscriptLog
from tests.test_app_ash_integration import app
from tests.test_chat_tui import OfflineClient, screen_text


def reply(text, role="assistant"):
    return {"id": "m", "author": {"role": role}, "content": {"content_type": "text", "parts": [text]}}


def fill(root):
    archive = ConversationArchive(root)
    archive.save("model-a", "plain", {"messages": [reply("It is four.")]}, prompt="What is 2+2?\n\nShow work.")
    harness = "<context>\n[user id=event_abc123]\nfix the uploader\n</context>\n\n<available-tools>\nx\n</available-tools>\n"
    archive.save("model-a", "agent", {"messages": [
        reply('{"type":"tool","name":"read_file","arguments":{"path":"a.py"}}')]}, prompt=harness)
    delta = ("<new-events>\n[tool-call id=event_1]\n{}\n\n[tool-result id=event_2]\nfile body\n</new-events>\n")
    archive.save("model-a", "agent", {"messages": [
        reply('{"type":"text","content":"All **fixed**."}')]}, prompt=delta)
    (Path(root) / "creds.json").write_text("must never be opened")


def render(markdown_text, width):
    console = Console(file=io.StringIO(), width=width)
    console.print(tui_markdown(markdown_text))
    return console.file.getvalue()


class DiagramTests(unittest.TestCase):
    def test_mermaid_fence_becomes_a_picture(self):
        text = render("before\n\n```mermaid\ngraph TD\n A[Start] --> B[Finish]\n```\n\nafter", 60)
        self.assertIn("│  Start  │", text)
        self.assertNotIn("graph TD", text)
        self.assertIn("after", text)

    def test_wide_diagram_turns_to_fit(self):
        source = "```mermaid\ngraph LR\n A[First step]-->B[Second step]-->C[Third step]-->D[Fourth step]\n```"
        text = render(source, 30)
        self.assertIn("Fourth step", text)
        self.assertNotIn("graph LR", text)

    def test_undrawable_diagram_shows_its_source(self):
        text = render("```mermaid\nnot a diagram\n```", 60)
        self.assertIn("could not be drawn", text)
        self.assertIn("not a diagram", text)


class WideDiagramTests(unittest.IsolatedAsyncioTestCase):
    async def show(self, pilot, harness_app, text):
        harness_app._event_arrived(harness_app.harness.state.append(EventKind.MODEL, text))
        await pilot.pause()
        return harness_app.query_one("#event-log", TranscriptLog)

    async def test_wide_diagram_spills_and_pans_while_prose_stays(self):
        source = "```mermaid\nsequenceDiagram\n" + "".join(
            f" Participant{i}->>Participant{i + 1}: hello\n" for i in range(9)) + "```"
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            log = await self.show(pilot, harness_app, f"Leading prose.\n\n{source}\n\nAfter.")
            self.assertIn("Participant0", screen_text(harness_app))
            self.assertNotIn("sequenceDiagram", screen_text(harness_app))
            self.assertNotIn("Participant9", screen_text(harness_app))
            self.assertGreater(log.max_scroll_x, 0)
            sidebar = harness_app.query_one("#sidebar").region
            await pilot.press("up", *["right"] * 40)
            await pilot.pause()
            self.assertEqual(log.scroll_x, log.max_scroll_x)
            text = screen_text(harness_app)
            self.assertIn("Participant9", text)
            self.assertIn("▎ Leading prose.", text)
            self.assertEqual(harness_app.query_one("#sidebar").region, sidebar)
            self.assertIn("Attachments & pastes", text)
            await pilot.press(*["left"] * 40)
            self.assertEqual(log.scroll_x, 0)

    async def test_ordinary_messages_do_not_scroll_sideways(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            log = await self.show(pilot, harness_app, "word " * 200 + "\n\n```py\n" + "x" * 300 + "\n```")
            self.assertEqual(log.max_scroll_x, 0)

    async def test_wide_diagram_inside_a_list_is_still_whole(self):
        source = "```mermaid\nsequenceDiagram\n" + "".join(
            f" Participant{i}->>Participant{i + 1}: hello\n" for i in range(9)) + "```"
        nested = "1. Flow:\n\n" + "\n".join("   " + line for line in source.splitlines()) + "\n\n2. Next"
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            log = await self.show(pilot, harness_app, nested)
            self.assertGreater(log.max_scroll_x, 0)


class ArchiveReadingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def turns(self, name):
        found = {item.id: item for item in conversations(self.root)}
        return [(turn.role, turn.text) for turn in read(found[name])]

    def test_lists_newest_first_and_never_opens_credentials(self):
        fill(self.root)
        opened, real_open = [], Path.open

        def spy(path, *args, **kwargs):
            opened.append(path.name)
            return real_open(path, *args, **kwargs)

        with patch.object(Path, "open", spy):
            found = conversations(self.root)
            for item in found:
                read(item)
        self.assertEqual([item.title for item in found], ["fix the uploader", "What is 2+2? Show work."])
        self.assertTrue(opened)
        self.assertNotIn("creds.json", opened)

    def test_plain_and_harness_turns(self):
        fill(self.root)
        self.assertEqual(self.turns("plain"),
                         [("user", "What is 2+2?\n\nShow work."), ("assistant", "It is four.")])
        self.assertEqual(self.turns("agent"), [
            ("user", "fix the uploader"), ("tool", '{"path": "a.py"}'),
            ("tool", "file body"), ("assistant", "All **fixed**.")])

    def test_snapshot_replaces_earlier_saves_and_follows_the_active_branch(self):
        archive = ConversationArchive(self.root)
        archive.save("m", "c", {"messages": [reply("old")]}, prompt="q")
        archive.save("m", "c", {"title": "Named", "current_node": "b", "mapping": {
            "a": {"parent": None, "message": reply("question", "user")},
            "x": {"parent": "a", "message": reply("abandoned")},
            "b": {"parent": "a", "message": reply("answer")}}})
        self.assertEqual(self.turns("c"), [("user", "question"), ("assistant", "answer")])
        self.assertEqual(conversations(self.root)[0].title, "Named")

    def test_damaged_and_missing_archives_are_survivable(self):
        self.assertEqual(conversations(self.root / "missing"), [])
        fill(self.root)
        next(self.root.glob("*/plain/*-response.json")).write_text("{nope")
        self.assertEqual(self.turns("plain"), [])
        for item in self.root.glob("*/plain/*-log.txt"):
            item.unlink()
        self.assertEqual(len(conversations(self.root)), 2)


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_arrows_walk_messages_and_return_to_the_draft(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            state = harness_app.harness.state
            for kind, text in ((EventKind.USER, "one"), (EventKind.MODEL, "two"), (EventKind.MODEL, "three")):
                harness_app._event_arrived(state.append(kind, text))
            await pilot.pause()
            log = harness_app.query_one("#event-log", TranscriptLog)
            harness_app.composer.text = "draft"

            await pilot.press("up")
            self.assertIs(harness_app.focused, log)
            self.assertEqual(log.message.text, "three")
            self.assertIn("3/3", screen_text(harness_app))
            await pilot.press("up", "shift+tab")
            self.assertEqual(log.message.text, "one")
            await pilot.press("tab", "down")
            self.assertEqual(log.message.text, "three")
            await pilot.press("down")
            self.assertIs(harness_app.focused, harness_app.composer)
            self.assertIsNone(log.selected)
            self.assertEqual(harness_app.composer.text, "draft")

            await pilot.press("up", "up", "up", "enter")
            self.assertEqual(harness_app.composer.text, "draft\none")

    async def test_up_moves_within_a_multiline_draft_first(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            harness_app._event_arrived(harness_app.harness.state.append(EventKind.USER, "one"))
            harness_app.composer.text = "first\nsecond"
            harness_app.composer.move_cursor((1, 0))
            await pilot.press("up")
            self.assertIs(harness_app.focused, harness_app.composer)
            await pilot.press("up")
            self.assertIsInstance(harness_app.focused, TranscriptLog)

    async def test_every_line_of_a_long_message_is_reachable(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            state = harness_app.harness.state
            harness_app._event_arrived(state.append(EventKind.USER, "short"))
            harness_app._event_arrived(state.append(EventKind.SYSTEM, "\n".join(map(str, range(90)))))
            await pilot.pause()
            log = harness_app.query_one("#event-log", TranscriptLog)
            seen = set()
            for _ in range(12):
                await pilot.press("up")
                if log.message.text == "short":
                    break
                top = int(log.scroll_y)
                seen.update(range(top, top + log.size.height))
            start, end, _ = log._spans[1]
            self.assertEqual(log.message.text, "short")
            self.assertLessEqual(set(range(start, end)), seen)


class HistoryPanelTests(unittest.IsolatedAsyncioTestCase):
    async def browse(self, workspace_app, size=(100, 36)):
        with tempfile.TemporaryDirectory() as root:
            fill(root)
            with patch.object(type(workspace_app), "history_root", Path(root)):
                async with workspace_app.run_test(size=size) as pilot:
                    await pilot.pause()
                    await pilot.press("ctrl+r")
                    await workspace_app.workers.wait_for_complete()
                    await pilot.pause()
                    options = workspace_app.query_one("#history-list", OptionList)
                    self.assertEqual(options.option_count, 2)
                    await pilot.press("2", "+")
                    await pilot.pause()
                    self.assertEqual(options.option_count, 1)
                    await pilot.press("enter")
                    await workspace_app.workers.wait_for_complete()
                    for _ in range(4):
                        await pilot.pause()
                    log = workspace_app.query_one("#archive-log", TranscriptLog)
                    self.assertTrue(log.display)
                    self.assertFalse(workspace_app.query_one("#event-log").display)
                    self.assertIn("It is four.", screen_text(workspace_app))
                    self.assertEqual(log.message.text, "It is four.")
                    await pilot.press("escape", "escape")
                    await pilot.pause()
                    self.assertFalse(log.display)
                    self.assertTrue(workspace_app.query_one("#event-log").display)
                    self.assertIs(workspace_app.focused, workspace_app.composer)

    async def test_browse_in_harness(self):
        await self.browse(app())

    async def test_browse_in_chat(self):
        await self.browse(ChatApp(OfflineClient()))

    async def test_browse_on_a_narrow_terminal(self):
        await self.browse(app(), size=(50, 24))

    async def test_clearing_the_filter_leaves_the_draft_alone(self):
        harness_app = app()
        with tempfile.TemporaryDirectory() as root, patch.object(type(harness_app), "history_root", Path(root)):
            async with harness_app.run_test(size=(100, 36)) as pilot:
                harness_app.composer.text = "precious"
                await pilot.press("ctrl+r", "x", "ctrl+u")
                await harness_app.workers.wait_for_complete()
                self.assertEqual(harness_app.composer.text, "precious")
                self.assertEqual(harness_app.query_one("#history-filter").value, "")
                await pilot.press("ctrl+r")
                self.assertIs(harness_app.focused, harness_app.composer)

    async def test_resume_from_chat(self):
        class Resumable(OfflineClient):
            def resume_conversation(self, conversation_id, *, model=None):
                self.conversation_id = conversation_id
                self.resumed_messages = [reply("live again")]

        chat = ChatApp(Resumable())
        with tempfile.TemporaryDirectory() as root:
            fill(root)
            with patch.object(ChatApp, "history_root", Path(root)):
                async with chat.run_test(size=(100, 36)) as pilot:
                    await pilot.press("ctrl+r")
                    await chat.workers.wait_for_complete()
                    await pilot.pause()
                    await pilot.press("down", "enter")
                    await chat.workers.wait_for_complete()
                    for _ in range(4):
                        await pilot.pause()
                    await pilot.press("r")
                    await chat.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertEqual(chat.client.conversation_id, "plain")
                    self.assertIn("live again", screen_text(chat))
                    self.assertFalse(chat._busy)


if __name__ == "__main__":
    unittest.main()
