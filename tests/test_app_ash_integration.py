"""HarnessApp wiring for ash: paste-then-Enter submit, bind-marker stripping,
and automatic ASH_EVENT_FILE pickup. No credentials or network required.

ash spawns this TUI attached to a PTY and, for the first message of a
session, writes a bracketed paste ("\\x1b[200~...\\x1b[201~") immediately
followed by a raw "\\r" -- there is no separate submit keystroke it can send.
Textual reports that as an events.Paste followed by a plain Enter Key event,
which is exactly what these tests simulate.
"""
import json
import tempfile
import unittest
from pathlib import Path

from textual import events
from textual.widgets import TextArea

from gpty.harness.app import build_app
from gpty.harness.state import EventKind

WORKSPACE = Path(__file__).resolve().parent


class FakeClient:
    """The minimal surface ChatGPTModel touches; no network, no credentials."""

    model = "gpt-5-6-thinking"

    def __init__(self, reply='{"type":"text","content":"ok"}'):
        self.reply = reply
        self.sent = []
        self.conversation_id = None

    def send(self, message, conversation_id=None, *, big_paste=None, **kwargs):
        self.sent.append(message)
        self.conversation_id = "conv-1"
        return self.reply

    def new(self):
        self.conversation_id = None

    def close(self):
        pass


def app(**kwargs):
    return build_app(client=FakeClient(), workspace=WORKSPACE, **kwargs)


async def settle(pilot, harness_app, limit=60):
    for _ in range(limit):
        await pilot.pause()
        if not harness_app.busy:
            return
    raise AssertionError("run never finished")


class PasteSubmitTests(unittest.IsolatedAsyncioTestCase):
    async def test_paste_then_bare_enter_submits(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            composer = harness_app.query_one("#composer", TextArea)
            composer.focus()
            harness_app.on_paste(events.Paste("pasted task"))
            composer.text = "pasted task"
            await harness_app.on_key(events.Key("enter", "\r"))
            await settle(pilot, harness_app)

            users = [e for e in harness_app.harness.state.ancestry() if e.kind is EventKind.USER]
            self.assertEqual(len(users), 1)
            self.assertEqual(users[0].content, "pasted task")
            self.assertEqual(composer.text, "")

    async def test_bare_enter_without_a_preceding_paste_still_inserts_a_newline(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            composer = harness_app.query_one("#composer", TextArea)
            composer.focus()
            composer.text = "draft"
            composer.move_cursor(composer.document.end)
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("\n", composer.text)
            self.assertEqual(harness_app.harness.state.ancestry(), [])

    async def test_paste_flag_is_consumed_by_only_the_next_enter(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            harness_app.on_paste(events.Paste("x"))
            self.assertTrue(harness_app._just_pasted)
            await harness_app.on_key(events.Key("a", "a"))
            self.assertFalse(harness_app._just_pasted)

            composer = harness_app.query_one("#composer", TextArea)
            composer.text = "not a submit"
            await harness_app.on_key(events.Key("enter", "\r"))
            await pilot.pause()
            self.assertEqual(harness_app.harness.state.ancestry(), [])


class AshWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_ash_bind_marker_is_stripped_before_the_harness_sees_it(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            # Fake an ash_sink so action_submit knows to strip the marker,
            # without needing a real ASH_EVENT_FILE for this assertion.
            tmp = tempfile.TemporaryDirectory()
            self.addAsyncCleanup(tmp.cleanup)
            from gpty.harness.ash_adapter import AshEventSink

            harness_app.ash_sink = AshEventSink(Path(tmp.name, "events.jsonl"))
            self.addAsyncCleanup(harness_app.ash_sink.close)

            composer = harness_app.query_one("#composer", TextArea)
            composer.text = "[ASH_BIND:abc-123; session metadata only]\nfix the bug"
            await pilot.press("ctrl+s")
            await settle(pilot, harness_app)

            users = [e for e in harness_app.harness.state.ancestry() if e.kind is EventKind.USER]
            self.assertEqual(users[0].content, "fix the bug")

    async def test_status_idle_is_emitted_to_the_sink_after_a_run(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            tmp = tempfile.TemporaryDirectory()
            self.addAsyncCleanup(tmp.cleanup)
            from gpty.harness.ash_adapter import AshEventSink

            path = Path(tmp.name, "events.jsonl")
            harness_app.ash_sink = AshEventSink(path)

            composer = harness_app.query_one("#composer", TextArea)
            composer.text = "do the thing"
            await pilot.press("ctrl+s")
            await settle(pilot, harness_app)
            harness_app.ash_sink.close()

            records = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(records[-1], {"kind": "status", "data": {"state": "idle"}})

    def test_build_app_picks_up_ash_event_file_from_the_environment(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        event_file = Path(tmp.name, "events.jsonl")
        import os

        old = os.environ.get("ASH_EVENT_FILE")
        os.environ["ASH_EVENT_FILE"] = str(event_file)
        try:
            harness_app = build_app(client=FakeClient(), workspace=WORKSPACE)
        finally:
            if old is None:
                os.environ.pop("ASH_EVENT_FILE", None)
            else:
                os.environ["ASH_EVENT_FILE"] = old

        try:
            self.assertIsNotNone(harness_app.ash_sink)
            self.assertEqual(harness_app.state_path, event_file.with_name("harness-state.json"))
        finally:
            harness_app.ash_sink.close()


if __name__ == "__main__":
    unittest.main()
