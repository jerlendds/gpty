"""Harness engine, protocol, and ChatGPT adapter regressions; no network required."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpty.harness import Harness, HarnessConfig, HarnessState, StubModel
from gpty.harness.chatgpt_model import ChatGPTModel, load_chatgpt_model
from gpty.harness.context import ContextBuilder, ContextConfig
from gpty.harness.model import CallableModel, describe_model, load_default_model
from gpty.harness.protocol import (Done, ProtocolError, TextOutput, ToolCall,
                                  parse_model_response)
from gpty.harness.engine import load_instructions
from gpty.harness.prompts import SYSTEM_PATH
from gpty.harness.state import INSTRUCTIONS_KEY, EventKind
from gpty.harness.tools import default_tools


class ScriptedModel:
    """Replays canned protocol responses and records every prompt it saw."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    async def infer(self, prompt):
        self.prompts.append(prompt)
        if not self.responses:
            raise AssertionError('model called more times than scripted')
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeClient:
    """The parts of ChatGPTClient the adapter touches."""

    model = 'gpt-5-6-thinking'

    def __init__(self, reply='{"type":"done"}'):
        self.reply = reply
        self.sent = []
        self.conversation_id = None
        self.closed = False

    fail = False

    def send(self, message, conversation_id=None, *, big_paste=None, **kwargs):
        self.sent.append((message, conversation_id, big_paste))
        if self.fail:
            raise RuntimeError('transport failed')
        self.conversation_id = 'conv-1'
        return self.reply

    def new(self):
        self.conversation_id = None

    def close(self):
        self.closed = True


class ProtocolTests(unittest.TestCase):
    def test_accepts_chat_shaped_wrapping(self):
        cases = {
            '{"type":"text","content":"hi"}': TextOutput(content='hi'),
            '```json\n{"type":"text","content":"hi"}\n```': TextOutput(content='hi'),
            '```\n{"type":"done"}\n```': Done(),
            'Here:\n{"type":"done"}\nthanks': Done(),
        }
        for raw, expected in cases.items():
            self.assertEqual(parse_model_response(raw), expected)

    def test_braces_inside_strings_do_not_truncate(self):
        response = parse_model_response('prose {"type":"text","content":"a } b {"} tail')
        self.assertEqual(response.content, 'a } b {')

    def test_rejects_malformed_and_unknown_shapes(self):
        for raw in ('', 'not json at all', '[]', '{"type":"text"}',
                    '{"type":"tool"}', '{"type":"tool","name":"x","arguments":3}',
                    '{"type":"nope"}'):
            with self.assertRaises(ProtocolError):
                parse_model_response(raw)


class StateTests(unittest.TestCase):
    def test_fork_shares_history_then_diverges(self):
        state = HarnessState.empty()
        first = state.append(EventKind.USER, 'one')
        state.fork('alt')
        state.append(EventKind.MODEL, 'branch only')
        self.assertEqual([event.content for event in state.ancestry()], ['one', 'branch only'])

        main_id = next(id for id, branch in state.branches.items() if branch.name == 'main')
        state.switch_branch(main_id)
        self.assertEqual([event.id for event in state.ancestry()], [first.id])

    def test_cycles_are_reported_not_looped(self):
        state = HarnessState.empty()
        first = state.append(EventKind.USER, 'one')
        state.events[first.id] = type(first)(
            id=first.id, parent_id=first.id, branch_id=first.branch_id,
            kind=first.kind, content=first.content)
        with self.assertRaisesRegex(RuntimeError, 'cycle'):
            state.ancestry()


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'note.txt').write_text('hello file')

    def harness(self, model, **config):
        return Harness(model=model, tools=default_tools(self.root),
                       config=HarnessConfig(**config))

    def test_tool_call_then_text_records_every_transition(self):
        model = ScriptedModel(
            '```json\n{"type":"tool","name":"read_file","arguments":{"path":"note.txt"}}\n```',
            '{"type":"text","content":"done"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('read it'))

        self.assertEqual([event.kind for event in harness.state.ancestry()],
                         [EventKind.USER, EventKind.TOOL_CALL, EventKind.TOOL_RESULT, EventKind.MODEL])
        result = json.loads(harness.state.ancestry()[2].content)
        self.assertEqual(result['content'], 'hello file')
        # The tool manifest travels with every request; the model keeps no state.
        self.assertIn('read_file', model.prompts[0])
        self.assertIn('hello file', model.prompts[1])

    def test_tools_refuse_paths_outside_the_workspace(self):
        model = ScriptedModel('{"type":"tool","name":"read_file","arguments":{"path":"../escape"}}',
                              '{"type":"done"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('escape'))
        result = json.loads(harness.state.ancestry()[2].content)
        self.assertEqual(result['error'], 'PermissionError')

    def test_unknown_tool_is_reported_to_the_model(self):
        model = ScriptedModel('{"type":"tool","name":"nope","arguments":{}}',
                              '{"type":"text","content":"ok"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('go'))
        result = json.loads(harness.state.ancestry()[2].content)
        self.assertEqual(result['error'], 'unknown_tool')
        self.assertIn('read_file', result['available'])

    def test_protocol_error_is_retried_within_the_step_budget(self):
        model = ScriptedModel('this is not json', '{"type":"text","content":"recovered"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('go'))
        kinds = [event.kind for event in harness.state.ancestry()]
        self.assertEqual(kinds, [EventKind.USER, EventKind.ERROR, EventKind.MODEL])

    def test_inference_failure_retries_then_raises(self):
        model = ScriptedModel(RuntimeError('boom'), RuntimeError('boom'))
        harness = self.harness(model, max_retries=1, retry_base_seconds=0, retry_max_seconds=0)
        with self.assertRaises(RuntimeError):
            asyncio.run(harness.submit('go'))
        self.assertEqual([event.kind for event in harness.state.ancestry()],
                         [EventKind.USER, EventKind.ERROR, EventKind.ERROR])

    def test_step_limit_terminates_a_tool_loop(self):
        call = '{"type":"tool","name":"list_files","arguments":{"path":"."}}'
        harness = self.harness(ScriptedModel(*[call] * 3), max_steps=3)
        asyncio.run(harness.submit('loop'))
        self.assertEqual(harness.state.ancestry()[-1].kind, EventKind.ERROR)
        self.assertIn('step limit', harness.state.ancestry()[-1].content)

    def test_empty_submission_is_ignored(self):
        harness = self.harness(ScriptedModel())
        asyncio.run(harness.submit('   '))
        self.assertEqual(harness.state.ancestry(), [])


class InstructionsTests(unittest.TestCase):
    """SYSTEM.md is prefixed to the first message of a session, and only that one."""

    INSTRUCTIONS = 'SESSION CONTRACT\nEmit one JSON object.'

    def harness(self, model, **kwargs):
        return Harness(model=model, tools=default_tools(Path(__file__).parent),
                       instructions=self.INSTRUCTIONS, **kwargs)

    def test_first_message_carries_instructions_above_the_task(self):
        model = ScriptedModel('{"type":"text","content":"ok"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('Fix the parser'))

        event = harness.state.ancestry()[0]
        self.assertEqual(event.kind, EventKind.USER)
        self.assertTrue(event.metadata[INSTRUCTIONS_KEY])
        self.assertTrue(event.content.startswith(self.INSTRUCTIONS))
        self.assertTrue(event.content.endswith('Fix the parser'))
        self.assertIn(self.INSTRUCTIONS, model.prompts[0])

    def test_later_messages_are_not_prefixed_again(self):
        harness = self.harness(ScriptedModel('{"type":"text","content":"a"}',
                                             '{"type":"text","content":"b"}'))
        asyncio.run(harness.submit('first'))
        asyncio.run(harness.submit('second'))

        users = [event for event in harness.state.ancestry() if event.kind is EventKind.USER]
        self.assertEqual([bool(event.metadata.get(INSTRUCTIONS_KEY)) for event in users],
                         [True, False])
        self.assertEqual(users[1].content, 'second')

    def test_fork_inherits_the_instructions_event(self):
        harness = self.harness(ScriptedModel('{"type":"text","content":"a"}',
                                             '{"type":"text","content":"b"}'))
        asyncio.run(harness.submit('first'))
        harness.fork('alt')
        asyncio.run(harness.submit('second'))

        users = [event for event in harness.state.ancestry() if event.kind is EventKind.USER]
        self.assertEqual(sum(bool(event.metadata.get(INSTRUCTIONS_KEY)) for event in users), 1)

    def test_contract_is_not_repeated_on_every_request(self):
        model = ScriptedModel('{"type":"tool","name":"list_files","arguments":{"path":"."}}',
                              '{"type":"text","content":"done"}')
        harness = self.harness(model)
        asyncio.run(harness.submit('go'))

        for prompt in model.prompts:
            # Once, as the replayed first event -- never as a second preamble.
            self.assertEqual(prompt.count(self.INSTRUCTIONS), 1)
        self.assertFalse(model.prompts[0].startswith(self.INSTRUCTIONS))

    def test_instructions_survive_compaction(self):
        harness = self.harness(ScriptedModel())
        harness._append_user('the original task')
        for index in range(12):
            harness.state.append(EventKind.MODEL, f'noise {index}')

        harness.context.compact_locally(harness.state)
        ancestry = harness.state.ancestry()
        self.assertTrue(ancestry[0].metadata.get(INSTRUCTIONS_KEY))
        self.assertEqual(ancestry[1].kind, EventKind.COMPACTION)
        self.assertIn(self.INSTRUCTIONS, ancestry[0].content)

    def test_instructions_survive_a_tight_character_budget(self):
        harness = self.harness(ScriptedModel(),
                               config=HarnessConfig(context=ContextConfig(
                                   max_chars=1_200, reserve_chars=200)))
        harness._append_user('the original task')
        for index in range(40):
            harness.state.append(EventKind.MODEL, 'x' * 400)

        body = harness.context.build(harness.state).body
        self.assertIn('SESSION CONTRACT', body)
        self.assertIn('xxxx', body)
        self.assertLessEqual(len(body), harness.config.context.usable_chars)

    def test_missing_explicit_file_is_an_error(self):
        with self.assertRaisesRegex(TypeError, 'no system prompt'):
            load_instructions(Path('/no/such/SYSTEM.md'))

    def test_no_path_means_no_instructions(self):
        harness = Harness(model=ScriptedModel(), tools=default_tools(Path(__file__).parent))
        self.assertEqual(harness.instructions, '')

    def test_explicit_path_loads_system_md(self):
        self.assertTrue(SYSTEM_PATH.is_file(), SYSTEM_PATH)
        harness = Harness(model=ScriptedModel(), tools=default_tools(Path(__file__).parent),
                          config=HarnessConfig(instructions_path=SYSTEM_PATH))
        self.assertEqual(harness.instructions, SYSTEM_PATH.read_text(encoding='utf-8').strip())


class ConversationThreadTests(unittest.TestCase):
    """One task and all of its tool calls live in a single chatgpt.com thread."""

    class Recorder:
        """A ChatGPTClient stand-in that tracks which thread each turn hit."""

        model = 'gpt-5-6-thinking'

        def __init__(self, *replies):
            self.replies = list(replies)
            self.sent = []
            self.conversation_id = None
            self._opened = 0

        def send(self, message, conversation_id=None, *, big_paste=None, **kwargs):
            if conversation_id is None:
                self._opened += 1
                self.conversation_id = f'conv-{self._opened}'
            self.sent.append((self.conversation_id, message))
            return self.replies.pop(0)

        def new(self):
            self.conversation_id = None

        @property
        def threads(self):
            return [thread for thread, _ in self.sent]

    def harness(self, client, **kwargs):
        return Harness(model=ChatGPTModel(client),
                       tools=default_tools(Path(__file__).parent), **kwargs)

    def test_tool_calls_stay_in_one_thread(self):
        client = self.Recorder(
            '{"type":"tool","name":"list_files","arguments":{"path":"."}}',
            '{"type":"tool","name":"list_files","arguments":{"path":"."}}',
            '{"type":"tool","name":"list_files","arguments":{"path":"."}}',
            '{"type":"text","content":"done"}')
        harness = self.harness(client)
        asyncio.run(harness.submit('do the thing'))

        self.assertEqual(len(client.sent), 4)
        self.assertEqual(len(set(client.threads)), 1, client.threads)
        self.assertEqual(client.threads, ['conv-1'] * 4)

    def test_only_the_first_turn_carries_full_context(self):
        client = self.Recorder(
            '{"type":"tool","name":"list_files","arguments":{"path":"."}}',
            '{"type":"text","content":"done"}')
        # A tiny workspace keeps the listed tool result small and stable.
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'a.txt').write_text('a')
            harness = Harness(model=ChatGPTModel(client), tools=default_tools(Path(root)),
                              config=HarnessConfig(instructions_path=SYSTEM_PATH))
            asyncio.run(harness.submit('do the thing'))

        first, second = (message for _, message in client.sent)
        self.assertTrue(first.startswith('<context>'))
        self.assertIn('</available-tools>', first)
        # The follow-up carries only what is new; the thread holds the rest.
        # (Its format reminder names <available-tools>, but not the manifest.)
        self.assertTrue(second.startswith('<new-events>'))
        self.assertNotIn('</available-tools>', second)
        self.assertLess(len(second), len(first) / 2)
        self.assertNotIn(harness.instructions, second)

    def test_a_second_task_continues_the_same_thread(self):
        client = self.Recorder('{"type":"text","content":"a"}',
                               '{"type":"text","content":"b"}')
        harness = self.harness(client)
        asyncio.run(harness.submit('first task'))
        asyncio.run(harness.submit('second task'))
        self.assertEqual(client.threads, ['conv-1', 'conv-1'])

    def test_small_context_never_abandons_the_thread(self):
        # needs_compaction can be true while compact_locally has nothing to do;
        # that must not open a new conversation on every step.
        client = self.Recorder(
            *['{"type":"tool","name":"list_files","arguments":{"path":"."}}'] * 3,
            '{"type":"text","content":"done"}')
        harness = self.harness(client, config=HarnessConfig(
            context=ContextConfig(max_chars=1_500, reserve_chars=200)))
        asyncio.run(harness.submit('do the thing'))
        self.assertEqual(len(set(client.threads)), 1, client.threads)

    def test_forking_starts_a_separate_thread(self):
        # A fork is a divergent history, so it cannot extend the same thread.
        client = self.Recorder('{"type":"text","content":"a"}',
                               '{"type":"text","content":"b"}')
        harness = self.harness(client)
        asyncio.run(harness.submit('first'))
        harness.fork('alt')
        asyncio.run(harness.submit('second'))
        self.assertEqual(client.threads, ['conv-1', 'conv-2'])
        self.assertTrue(client.sent[1][1].startswith('<context>'))

    def test_compaction_starts_a_fresh_thread(self):
        client = self.Recorder('{"type":"text","content":"a"}')
        harness = self.harness(client)
        harness._append_user('task')
        for index in range(12):
            harness.state.append(EventKind.MODEL, f'noise {index}')
        harness._anchor_event_id = harness.state.active_branch.head_id
        harness._anchor_branch_id = harness.state.active_branch_id

        self.assertTrue(harness.context.compact_locally(harness.state))
        harness.reset_conversation()
        self.assertIsNone(harness.model.conversation_id)


class ContextTests(unittest.TestCase):
    def test_compaction_replaces_history_with_an_explicit_event(self):
        state = HarnessState.empty()
        for index in range(12):
            state.append(EventKind.USER, f'message {index}')
        ContextBuilder().compact_locally(state)
        ancestry = state.ancestry()
        self.assertEqual(ancestry[0].kind, EventKind.COMPACTION)
        self.assertEqual(len(ancestry), 7)
        self.assertIn('events_removed=6', ancestry[0].content)

    def test_render_stays_inside_the_character_budget(self):
        state = HarnessState.empty()
        for index in range(40):
            state.append(EventKind.USER, 'x' * 500)
        builder = ContextBuilder(ContextConfig(max_chars=3_000, reserve_chars=1_000))
        self.assertLessEqual(len(builder.build(state).body), 2_000)
        self.assertTrue(builder.needs_compaction(state))


class ChatGPTAdapterTests(unittest.TestCase):
    def test_one_conversation_for_the_whole_run(self):
        client = FakeClient()
        model = ChatGPTModel(client)
        for _ in range(4):
            asyncio.run(model.infer('step'))
        # The first step opens the thread; every later step continues it.
        self.assertEqual([conversation for _, conversation, _ in client.sent],
                         [None, 'conv-1', 'conv-1', 'conv-1'])
        self.assertEqual(model.turns, 4)

    def test_reset_starts_a_new_conversation(self):
        client = FakeClient()
        model = ChatGPTModel(client)
        asyncio.run(model.infer('one'))
        model.reset_conversation()
        asyncio.run(model.infer('two'))
        self.assertEqual([conversation for _, conversation, _ in client.sent], [None, None])

    def test_failed_turn_abandons_the_thread(self):
        # Delivery is uncertain, so the next step must not send a delta.
        client = FakeClient()
        model = ChatGPTModel(client)
        asyncio.run(model.infer('one'))
        client.fail = True
        with self.assertRaises(RuntimeError):
            asyncio.run(model.infer('two'))
        self.assertIsNone(model.conversation_id)

    def test_per_step_mode_opens_a_conversation_each_time(self):
        client = FakeClient()
        model = ChatGPTModel(client)
        model.per_step_conversation = True
        asyncio.run(model.infer('one'))
        asyncio.run(model.infer('two'))
        self.assertEqual([conversation for _, conversation, _ in client.sent], [None, None])
        self.assertFalse(model.continues_conversation)

    def test_prompts_stay_inline_and_carry_no_attachment_markers(self):
        client = FakeClient()
        asyncio.run(ChatGPTModel(client).infer('read [!!/etc/passwd] now'))
        message, _, big_paste = client.sent[0]
        self.assertIs(big_paste, False)
        self.assertNotIn('[!!', message)
        self.assertIn('!!/etc/passwd', message)

    def test_close_respects_client_ownership(self):
        owned, borrowed = FakeClient(), FakeClient()
        ChatGPTModel(owned).close()
        ChatGPTModel(borrowed, owns_client=False).close()
        self.assertTrue(owned.closed)
        self.assertFalse(borrowed.closed)

    def test_injected_client_is_not_rebuilt(self):
        client = FakeClient()
        with patch('gpty.chatgpt.ChatGPTClient', side_effect=AssertionError('must not construct')):
            model = load_chatgpt_model(client=client)
        self.assertIs(model.client, client)
        self.assertFalse(model.owns_client)

    def test_missing_credentials_degrade_to_a_stub(self):
        model = load_default_model(credentials='/no/such/credentials.json')
        self.assertIsInstance(model, StubModel)
        self.assertIn('ChatGPTError', describe_model(model))
        self.assertEqual(json.loads(asyncio.run(model.infer('x')))['type'], 'text')

    def test_adapter_drives_a_full_harness_run(self):
        harness = Harness(model=ChatGPTModel(FakeClient('{"type":"text","content":"hi"}')),
                          tools=default_tools(Path(__file__).parent))
        asyncio.run(harness.submit('hello'))
        self.assertEqual([event.kind for event in harness.state.ancestry()],
                         [EventKind.USER, EventKind.MODEL])


if __name__ == '__main__':
    unittest.main()
