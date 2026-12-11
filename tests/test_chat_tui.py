"""Offline coverage of the direct chat workspace and its normal entry point."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from textual import events
from textual.widgets import OptionList, RichLog, TextArea

from gpty.chatgpt import ChatGPTError
from gpty.harness.app import build_app
from gpty.harness import main


class OfflineClient:
    model = "test-model"
    thinking = "medium"
    big_paste_chars = 20
    resumed_messages = ()
    last_reply = None
    conversation_id = None
    message_id = None

    def __init__(self):
        self.sent = []
        self.fail = False

    def send(self, text, *, documents=(), **kwargs):
        self.sent.append((text, [(doc.name, doc.data) for doc in documents]))
        if self.fail:
            raise ChatGPTError("Network unavailable")
        return "A reply with `code`"


def log_text(app):
    return "\n".join(
        "".join(segment.text for segment in line)
        for line in app.query_one("#event-log", RichLog).lines
    )


def screen_text(app):
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


class ChatWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_tui_launches_from_installed_command(self):
        with patch("gpty.main.ChatGPTClient") as client, patch("sys.stdin.isatty", return_value=True), patch(
            "gpty.main.credentials_path", return_value="/unused"
        ), patch("sys.stdout.isatty", return_value=True):
            from gpty.chat_tui import ChatApp

            with patch.object(ChatApp, "run") as run:
                self.assertEqual(main(["tui"]), 0)
                run.assert_called_once()
                client.assert_called_once()

    async def test_draft_attachment_preview_and_failed_send_are_retryable(self):
        from gpty.chat_tui import ChatApp

        client = OfflineClient()
        client.fail = True
        app = ChatApp(client)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "notes.md"
            path.write_text("Attachment sample")
            async with app.run_test(size=(106, 29)) as pilot:
                composer = app.query_one("#composer", TextArea)
                history = app.query_one("#event-log", RichLog)
                self.assertEqual(history.region.x, composer.region.x)
                self.assertLess(history.region.y, composer.region.y)
                await pilot.press("ctrl+o")
                app.screen.query_one("Input").value = str(path)
                await pilot.press("enter")
                await pilot.pause()
                composer.text = "Check this"
                await pilot.press("tab")
                self.assertIs(app.focused, app.query_one("#draft-list", OptionList))
                self.assertIn("Attachment sample", screen_text(app))
                await pilot.press("escape", "enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(composer.text, "Check this")
                self.assertNotIn("A reply", log_text(app))
                client.fail = False
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(client.sent, [("Check this", [("notes.md", b"Attachment sample")])] * 2)
                self.assertEqual(composer.text, "")
                self.assertIn("A reply with code", log_text(app))

    async def test_harness_keeps_plain_enter_and_exposes_paste_preview(self):
        client = OfflineClient()
        app = build_app(client=client, ash_event_file="")
        async with app.run_test(size=(105, 28)) as pilot:
            composer = app.query_one("#composer", TextArea)
            app.post_message(events.Paste("A pasted snippet"))
            await pilot.pause()
            await pilot.press("tab")
            self.assertIs(app.focused, app.query_one("#draft-list", OptionList))
            self.assertIn("A pasted snippet", screen_text(app))
            await pilot.press("escape", "enter")
            await pilot.pause()
            self.assertTrue(composer.text.endswith("\n"))
            self.assertFalse(client.sent)

    async def test_narrow_terminal_opens_image_preview_without_losing_draft(self):
        from PIL import Image

        from gpty.chat_tui import ChatApp

        app = ChatApp(OfflineClient())
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.png"
            Image.new("RGB", (40, 20), "orange").save(path)
            async with app.run_test(size=(48, 18)) as pilot:
                composer = app.query_one("#composer", TextArea)
                sidebar = app.query_one("#sidebar")
                self.assertFalse(sidebar.display)
                composer.text = f"Describe [!!{path}]"
                await pilot.press("tab")
                await pilot.pause()
                self.assertTrue(sidebar.display)
                self.assertIn("40×20", screen_text(app))
                await pilot.press("escape")
                await pilot.pause(0.4)
                self.assertFalse(sidebar.display)
                self.assertIn("[!!", composer.text)
                self.assertIs(app.focused, composer)

    async def test_upload_sends_only_explicitly_staged_harness_image(self):
        from PIL import Image

        class OfflineHarnessClient(OfflineClient):
            def send(self, text, conversation_id=None, *, documents=(), **kwargs):
                super().send(text, documents=documents, **kwargs)
                return '{"type": "text", "content": "Observed"}'

        client = OfflineHarnessClient()
        app = build_app(client=client, ash_event_file="")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.png"
            Image.new("RGB", (4, 4), "orange").save(path)
            async with app.run_test(size=(106, 30)) as pilot:
                composer = app.query_one("#composer", TextArea)
                composer.text = "Compare with [!!not-selected.png]\n"
                composer.move_cursor(composer.document.end)
                await pilot.press("ctrl+o")
                app.screen.query_one("Input").value = str(path)
                await pilot.press("enter")
                await pilot.pause()
                await pilot.press("ctrl+s")
                for _ in range(15):
                    await pilot.pause()
                    if not app.busy:
                        break
                self.assertFalse(app.busy)
                prompt, _ = client.sent[0]
                self.assertTrue(prompt.endswith(f"[!!{path}]"))
                self.assertNotIn("[!!not-selected.png]", prompt)
                self.assertIn("Observed", log_text(app))

    async def test_resume_command_opens_history_without_sending_a_new_turn(self):
        messages = [
            {"author": {"role": "user"}, "content": {"parts": ["Previous question"]}},
            {
                "author": {"role": "assistant"},
                "channel": "analysis",
                "content": {"parts": ["Server-provided recap"]},
            },
            {
                "author": {"role": "assistant"},
                "content": {"parts": ["Previous answer"]},
            },
        ]

        class ResumableClient(OfflineClient):
            def resume_conversation(self, conversation_id, *, model=None):
                self.conversation_id = conversation_id
                self.resumed_messages = messages

        client = ResumableClient()
        with patch("gpty.main.ChatGPTClient") as factory, patch("sys.stdin.isatty", return_value=True), patch(
            "gpty.main.credentials_path", return_value="/unused"
        ), patch("sys.stdout.isatty", return_value=True):
            from gpty.chat_tui import ChatApp

            factory.return_value.__enter__.return_value = client
            ready = []
            with patch.object(ChatApp, "run", lambda running_app: ready.append(running_app)):
                self.assertEqual(main(["resume", "chat-id"]), 0)
            app = ready[0]

        async with app.run_test() as pilot:
            await pilot.pause()
            self.assertEqual(client.conversation_id, "chat-id")
            self.assertEqual(client.sent, [])
            self.assertIn("Previous question", log_text(app))
            self.assertIn("Server-provided recap", log_text(app))
            self.assertIn("Previous answer", log_text(app))
