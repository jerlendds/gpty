"""The "⊕ new" button in both workspaces; no network."""
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock

from gpty.chat_tui import ChatApp
from gpty.harness.app import build_app
from gpty.history import Conversation
from tests.test_chat_tui import OfflineClient, log_text, screen_text
from tests.test_generated_files import FakeClient


def open_archive(app):
    app._archived = Conversation(id='old', title='Old chat', model='m',
                                 updated=datetime.now(UTC), saves=())
    app._show_archive(True)
    app.query_one('#archive-log').focus()


class NewChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_harness_leaves_history_for_an_empty_chat_and_keeps_the_draft(self):
        client = FakeClient(('{"type":"text","content":"FIRST ANSWER"}', []),
                            ('{"type":"text","content":"ok"}', []))
        app = build_app(client=client, ash_event_file='')
        async with app.run_test(size=(105, 28)) as pilot:
            app.composer.text = 'first question'
            await app.action_submit()
            await app._run_task
            first = app.harness.state.active_branch_id
            open_archive(app)
            app.composer.text = 'copied from history'
            await pilot.pause()
            await pilot.click('#new-chat')
            await pilot.pause()

            self.assertEqual(app._view, 'stream')
            self.assertIsNone(app._archived)
            self.assertEqual(app.harness.state.ancestry(), [])
            self.assertNotIn('FIRST ANSWER', log_text(app))
            self.assertEqual(app.composer.text, 'copied from history')
            self.assertTrue(app.composer.has_focus)

            # Pressing again on an empty chat does not pile up branches.
            await pilot.press('ctrl+n')
            self.assertEqual(len(app.harness.state.branches), 2)

            await app.action_submit()
            await app._run_task
            self.assertIn('copied from history', client.sent[1])
            self.assertNotIn('FIRST ANSWER', client.sent[1])
            # The earlier chat is still there to go back to.
            app.harness.switch_branch(first)
            self.assertEqual(len(app.harness.state.ancestry()), 2)

    async def test_harness_refuses_while_running(self):
        app = build_app(client=FakeClient(), ash_event_file='')
        async with app.run_test(size=(105, 28)):
            app.busy = True
            before = app.harness.state.active_branch_id
            app.action_new_chat()
            self.assertEqual(app.harness.state.active_branch_id, before)

    async def test_chat_starts_a_new_thread_and_keeps_the_draft(self):
        client = OfflineClient()
        client.new = Mock()
        app = ChatApp(client)
        async with app.run_test(size=(105, 28)) as pilot:
            app._write_message('You', 'earlier', 'red')
            open_archive(app)
            app.composer.text = 'copied'
            await pilot.pause()
            await pilot.click('#new-chat')
            await pilot.pause()
            client.new.assert_called_once()
            self.assertIsNone(app._archived)
            self.assertNotIn('earlier', log_text(app))
            self.assertEqual(app.composer.text, 'copied')
            self.assertTrue(app.composer.has_focus)

    async def test_button_is_visible_on_a_narrow_terminal(self):
        app = build_app(client=FakeClient(), ash_event_file='')
        async with app.run_test(size=(48, 18)) as pilot:
            await pilot.pause()
            self.assertIn('⊕ new', screen_text(app).splitlines()[0])
