import asyncio
import unittest
from unittest.mock import Mock, patch

from gpty.chatgpt import ChatGPTClient, ChatGPTError, RateLimitError, SentinelTokens
from gpty.harness import ChatGPTModel, Harness, HarnessConfig
from gpty.harness.context import ContextConfig
from gpty.harness.model import CallableModel
from gpty.harness.state import EventKind
from gpty.harness.tools import ToolRegistry


class HarnessModelContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_harness_requests_json_before_the_first_reply(self):
        def reply(prompt):
            if "Hi" not in prompt or '{"type":"text","content":' not in prompt:
                return "Hello!"
            return '{"type":"text","content":"Hello!"}'

        harness = Harness(
            model=CallableModel(reply),
            tools=ToolRegistry(),
            config=HarnessConfig(max_steps=1),
        )
        await harness.submit('Hi')

        events = harness.state.ancestry()
        self.assertEqual([event.kind for event in events], [EventKind.USER, EventKind.MODEL])
        self.assertEqual(events[-1].content, 'Hello!')

    async def test_paces_follow_up_submissions_after_a_reply(self):
        loop = asyncio.get_running_loop()
        sent = []

        def reply(prompt):
            sent.append(loop.time())
            return '{"type":"text","content":"Hello!"}'

        harness = Harness(
            model=CallableModel(reply),
            tools=ToolRegistry(),
            config=HarnessConfig(inference_interval_seconds=0.03),
        )
        await harness.submit('Hi')
        await harness.submit('And again')

        self.assertGreaterEqual(sent[1] - sent[0], 0.03)

    async def test_server_retry_delay_blocks_resubmission_but_is_cancelable(self):
        response = Mock(status_code=429, headers={'retry-after': '120'})
        attempts = []

        def reply(prompt):
            attempts.append(prompt)
            ChatGPTClient._check(response, '/prepare')

        harness = Harness(
            model=CallableModel(reply),
            tools=ToolRegistry(),
            config=HarnessConfig(max_retries=0),
        )
        with self.assertRaises(ChatGPTError):
            await harness.submit('Hi')
        retry = asyncio.create_task(harness.submit('Try again'))
        await asyncio.sleep(0)
        harness.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(retry, timeout=1)
        self.assertEqual(len(attempts), 1)


class ThreadClient:
    """ChatGPTClient stand-in recording which thread each message reached."""

    model = 'gpt-5-6-thinking'

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []
        self.opened = 0
        self.conversation_id = None

    def new(self):
        self.conversation_id = None

    def send(self, message, conversation_id=None, **kwargs):
        if not (conversation_id or self.conversation_id):
            self.opened += 1
            self.conversation_id = f'conv-{self.opened}'
        self.sent.append((self.conversation_id, message))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def text(content):
    return '{"type":"text","content":"%s"}' % content


class NoDuplicateHistoryTests(unittest.IsolatedAsyncioTestCase):
    def harness(self, client, **config):
        return Harness(ChatGPTModel(client), ToolRegistry(), config=HarnessConfig(**config))

    async def test_follow_up_sends_only_the_new_user_message(self):
        client = ThreadClient(text('FIRST ANSWER'), text('SECOND ANSWER'))
        harness = self.harness(client)
        await harness.submit('first question')
        await harness.submit('second question')

        (thread, first), (next_thread, second) = client.sent
        self.assertEqual(thread, next_thread)
        self.assertIn('first question', first)
        self.assertIn('second question', second)
        for repeated in ('first question', 'FIRST ANSWER', '\n<available-tools>\n'):
            self.assertNotIn(repeated, second)

    async def test_tool_step_sends_the_result_but_not_the_call(self):
        client = ThreadClient('{"type":"tool","name":"nope","arguments":{"k":"ARG"}}', text('ok'))
        await self.harness(client).submit('go')
        second = client.sent[1][1]
        self.assertIn('[tool-result ', second)
        self.assertNotIn('ARG', second)

    async def test_retry_after_failed_delta_resends_context_in_a_new_thread(self):
        client = ThreadClient(text('FIRST ANSWER'), RuntimeError('boom'), text('ok'), text('ok'))
        harness = self.harness(client, retry_base_seconds=0)
        await harness.submit('first question')
        await harness.submit('second question')
        await harness.submit('third question')
        self.assertEqual([thread for thread, _ in client.sent],
                         ['conv-1', 'conv-1', 'conv-2', 'conv-2'])
        for expected in ('first question', 'FIRST ANSWER', 'second question'):
            self.assertIn(expected, client.sent[2][1])
        self.assertNotIn('second question', client.sent[3][1])

    async def test_long_history_stays_in_one_thread(self):
        client = ThreadClient(*[text('x' * 400)] * 12)
        harness = self.harness(client, context=ContextConfig(max_chars=1_500, reserve_chars=200))
        for index in range(12):
            await harness.submit(f'question {index}')
        self.assertEqual({thread for thread, _ in client.sent}, {'conv-1'})
        self.assertFalse(any('xxxx' in message for _, message in client.sent))

    async def test_fork_resends_context_in_a_new_thread(self):
        client = ThreadClient(text('FIRST ANSWER'), text('ok'))
        harness = self.harness(client)
        await harness.submit('first question')
        harness.fork('alt')
        await harness.submit('second question')
        self.assertEqual([thread for thread, _ in client.sent], ['conv-1', 'conv-2'])
        self.assertIn('FIRST ANSWER', client.sent[1][1])


class PrepareResponseTests(unittest.TestCase):
    def test_rate_limit_parses_both_retry_after_formats(self):
        for value in ('120', 'Thu, 01 Jan 1970 00:04:00 GMT'):
            with self.subTest(value=value), patch('gpty.chatgpt.time.time', return_value=120):
                response = Mock(status_code=429, headers={'retry-after': value})
                with self.assertRaises(RateLimitError) as error:
                    ChatGPTClient._check(response, '/prepare')
                self.assertEqual(error.exception.retry_after, 120)

    def test_error_envelope_does_not_leak_content_or_submit_the_message(self):
        session = Mock()
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {
            'error': {'message': 'secret response data'},
        }
        with ChatGPTClient(
            {'auth': 'fake', 'cookie': 'session=fake'},
            session=session,
            token_provider=lambda client: SentinelTokens('fake-requirements', '', ''),
        ) as client:
            with self.assertRaises(ChatGPTError) as error:
                client.send('Hi')

        self.assertIn('returned an error without a conduit token', str(error.exception))
        self.assertNotIn('secret response data', str(error.exception))
        session.stream.assert_not_called()
