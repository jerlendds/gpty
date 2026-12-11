"""Replies print into the transcript line by line as they stream; no network."""
import asyncio
import json
import threading
import unittest

from gpty.chat_tui import ChatApp
from gpty.harness.app import build_app
from gpty.harness.protocol import partial_text
from gpty.rendering import without_open_diagram
from gpty.sse import read_reply
from tests.test_chat_tui import OfflineClient, log_text
from tests.test_generated_files import FakeClient

LINES = [f'line number {index}' for index in range(1, 31)]


class StreamingClient(FakeClient):
    """Sends each piece, then waits to be told to carry on."""

    def __init__(self, *pieces, result=None):
        super().__init__()
        self.pieces, self.result = pieces, result
        self.gate = threading.Semaphore(0)

    def send(self, message, conversation_id=None, *, on_text=None, **kwargs):
        self.conversation_id, self.files = 'conv-1', []
        for piece in self.pieces:
            on_text(piece)
            if not self.gate.acquire(timeout=10):
                raise AssertionError('test never continued')
        if isinstance(self.result, Exception):
            raise self.result
        return self.result or self.pieces[-1]


def reply(text):
    return json.dumps({'type': 'text', 'content': text})


async def until(check, seconds=8):
    for _ in range(int(seconds / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError('condition never met')


class ParsingTests(unittest.TestCase):
    def test_every_prefix_of_a_reply_decodes_to_a_prefix_of_its_text(self):
        text = 'say "hi"\n\tback\\slash é \U0001f680 [x](y)'
        raw = json.dumps({'type': 'text', 'content': text})
        for size in range(len(raw) + 1):
            self.assertTrue(text.startswith(partial_text(raw[:size])), raw[:size])
        self.assertEqual(partial_text(raw), text)
        self.assertEqual(partial_text('```json\n' + raw), text)

    def test_tool_calls_and_prose_show_nothing(self):
        for raw in ('', '{"type":"tool","name":"x"', '{"type":"done"}', 'Sure, here'):
            self.assertEqual(partial_text(raw), '')

    def test_an_unfinished_diagram_is_held_back(self):
        self.assertEqual(without_open_diagram('a\n```mermaid\ngraph TD'), 'a\n')
        whole = 'a\n```mermaid\ngraph TD\n```\nb'
        self.assertEqual(without_open_diagram(whole), whole)

    def test_read_reply_reports_the_answer_as_it_grows(self):
        frames = [{'p': '', 'o': 'add', 'v': {'conversation_id': 'c', 'message': {
            'id': 'm', 'author': {'role': 'assistant'}, 'channel': 'final',
            'content': {'content_type': 'text', 'parts': ['']}}}},
            {'p': '/message/content/parts/0', 'o': 'append', 'v': 'He'}, {'v': 'llo'}]
        lines = [part for frame in [*map(json.dumps, frames), '[DONE]']
                 for part in ('data: ' + frame, '')]
        seen = []
        self.assertEqual(read_reply(lines, seen.append).text, 'Hello')
        self.assertEqual(seen, ['He', 'Hello'])


class HarnessStreamTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, app):
        app.composer.text = 'go'
        await app.action_submit()
        return app.query_one('#event-log')

    async def test_prints_one_line_at_a_time_then_becomes_a_message(self):
        text = '\n\n'.join(LINES)
        client = StreamingClient(reply(text))
        app = build_app(client=client, ash_event_file='')
        async with app.run_test(size=(105, 28)) as pilot:
            log = await self.start(app)
            counts = []

            def sample():
                counts.append(log_text(app).count('line number'))
                return log._printout and log._printout.lines and log._printout.position >= len(log._printout.lines) - 1
            await until(sample)
            # It built up gradually, and is readable before the reply finishes.
            self.assertGreater(len(set(counts)), 5)
            self.assertEqual(counts, sorted(counts))
            self.assertTrue(app.busy)
            self.assertIn('line number 29', log_text(app))
            self.assertIn('█', log_text(app))
            self.assertEqual(log.scroll_y, log.max_scroll_y)
            self.assertEqual(log.message_count, 1)

            client.gate.release()
            await until(lambda: not app.busy and log._printout is None)
            await pilot.pause()
            self.assertNotIn('█', log_text(app))
            self.assertEqual(log_text(app).count('line number'), 30)
            self.assertEqual(log.message_count, 2)
            self.assertEqual(log._spans[1][2].text, text)
            self.assertEqual(log.scroll_y, log.max_scroll_y)
            printed = log_text(app)
            app._render_all_events()
            self.assertEqual(log_text(app), printed)

    async def test_a_held_last_line_appears_when_the_stream_pauses(self):
        client = StreamingClient('{"type":"text","content":"only line')
        client.result = reply('only line')
        app = build_app(client=client, ash_event_file='')
        async with app.run_test(size=(105, 28)):
            await self.start(app)
            await until(lambda: 'only line' in log_text(app))
            self.assertTrue(app.busy)
            client.gate.release()
            await until(lambda: not app.busy)

    async def test_a_failed_reply_is_taken_back(self):
        client = StreamingClient(reply('\n\n'.join(LINES)), result=RuntimeError('boom'))
        app = build_app(client=client, ash_event_file='')
        app.harness.config = type(app.harness.config)(max_retries=0)
        async with app.run_test(size=(105, 28)) as pilot:
            log = await self.start(app)
            await until(lambda: 'line number 3' in log_text(app))
            client.gate.release()
            await until(lambda: not app.busy)
            await pilot.pause()
            self.assertIsNone(log._printout)
            self.assertNotIn('line number', log_text(app))
            self.assertIn('boom', log_text(app))

    async def test_scrolling_up_is_not_fought_and_resizing_survives(self):
        client = StreamingClient(reply('\n\n'.join(LINES)))
        app = build_app(client=client, ash_event_file='')
        async with app.run_test(size=(105, 28)) as pilot:
            log = await self.start(app)
            await until(lambda: log.max_scroll_y > 8)
            log.scroll_to(y=2, animate=False, immediate=True)
            await pilot.resize_terminal(70, 26)
            log.scroll_to(y=1, animate=False, immediate=True)
            client.gate.release()
            await until(lambda: not app.busy and log._printout is None)
            await pilot.pause()
            self.assertLess(log.scroll_y, log.max_scroll_y)
            self.assertEqual(log_text(app).count('line number'), 30)

    async def test_other_views_and_the_next_message_do_not_wait_for_printing(self):
        client = StreamingClient(reply('\n\n'.join(LINES)))
        app = build_app(client=client, ash_event_file='')
        async with app.run_test(size=(105, 28)) as pilot:
            log = await self.start(app)
            app.action_show_view('graph')
            await until(lambda: app._stream_shown)
            client.gate.release()
            await until(lambda: not app.busy and log._printout is None)
            app.action_show_view('stream')
            await until(lambda: log_text(app).count('line number') == 30)
            client.gate.release()
            await self.start(app)
            await until(lambda: not app.busy)
            await pilot.pause()
            self.assertGreaterEqual(log_text(app).count('line number'), 30)

    async def test_reduced_motion_shows_lines_without_animating(self):
        client = StreamingClient(reply('\n\n'.join(LINES)))
        app = build_app(client=client, ash_event_file='')
        app.animation_level = 'none'
        async with app.run_test(size=(105, 28)):
            log = await self.start(app)
            await until(lambda: 'line number' in log_text(app))
            self.assertGreaterEqual(log_text(app).count('line number'), 29)
            client.gate.release()
            await until(lambda: not app.busy and log._printout is None)


class ChatStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_prints_under_the_message_it_answers(self):
        class Client(OfflineClient, StreamingClient):
            def __init__(self, *pieces):
                StreamingClient.__init__(self, *pieces)
                self.sent = []
            send = StreamingClient.send
            archive_path, archive_manifest = None, []

        client = Client('\n\n'.join(LINES))
        app = ChatApp(client)
        async with app.run_test(size=(105, 28)) as pilot:
            app.composer.text = 'my question'
            app._submit()
            await until(lambda: 'line number 3' in log_text(app))
            self.assertLess(log_text(app).index('my question'), log_text(app).index('line number 1'))
            client.gate.release()
            log = app.query_one('#event-log')
            await until(lambda: not app._busy and log._printout is None)
            await pilot.pause()
            self.assertEqual(log_text(app).count('my question'), 1)
            self.assertEqual(log_text(app).count('line number'), 30)
