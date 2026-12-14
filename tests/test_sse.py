"""Stream protocol recovery without submitting another turn."""
import json
import unittest
from unittest.mock import Mock, patch

from gpty.chatgpt import ChatGPTClient
from gpty.sse import ReplyPending, StreamError, UnsupportedPatch, patch as apply_patch, read_reply


def frames(*items):
    return [line for item in items
            for line in ['data: ' + (item if item == '[DONE]' else json.dumps(item)), '']]


def initial():
    return {'p': '', 'o': 'add', 'v': {
        'conversation_id': 'chat', 'message': {
            'id': 'answer', 'author': {'role': 'assistant'}, 'channel': 'final',
            'status': 'in_progress',
            'content': {'content_type': 'text', 'parts': ['Partial']}}}}


class StreamRecoveryTests(unittest.TestCase):
    def test_unknown_operations_require_snapshot_even_with_partial_answer(self):
        for delta in [
            {'p': '/message/content/parts/0', 'o': 'future-op', 'v': 3},
            {'p': '/not/created/yet', 'o': 'future-op', 'v': None},
            {'p': '', 'o': 'future-op', 'v': {}},
            {'p': '', 'o': 'patch', 'v': [
                {'p': '/message/content/parts/0', 'o': 'append', 'v': ' changed'},
                {'p': '/message/content', 'o': 'future-op', 'v': {}}]},
        ]:
            with self.subTest(delta=delta), self.assertRaises(ReplyPending) as error:
                read_reply(frames('v1', initial(), delta, {'v': 'later delta'}, '[DONE]'))
            self.assertEqual(error.exception.conversation_id, 'chat')
            self.assertEqual(error.exception.messages[0]['content']['parts'], ['Partial'])
            self.assertIn(delta, error.exception.events)
            self.assertEqual(error.exception.events[-1], {'v': 'later delta'})

    def test_unknown_operation_does_not_hide_truncation_or_server_errors(self):
        delta = {'p': '/message', 'o': 'future-op', 'v': None}
        for tail, message in [([], 'ended before completion'),
                              ([{'type': 'error'}], 'Server reported an error')]:
            with self.subTest(tail=tail), self.assertRaisesRegex(StreamError, message):
                read_reply(frames(initial(), delta, *tail))

    def test_unknown_operation_reports_its_name(self):
        with self.assertRaisesRegex(UnsupportedPatch, 'future-op'):
            apply_patch({}, '/missing/field', 'future-op', None)

    def test_recovery_waits_for_finished_current_turn(self):
        delta = {'p': '/message', 'o': 'future-op', 'v': None}
        with self.assertRaises(ReplyPending) as error:
            read_reply(frames(initial(), delta, '[DONE]'))
        partial = initial()['v']['message']
        final = {**partial, 'status': 'finished_successfully',
                 'content': {'content_type': 'text', 'parts': ['Complete answer']}}
        user = {'id': 'submitted-user', 'author': {'role': 'user'}}
        def history(answer):
            return {'mapping': {'user': {'message': user, 'parent': None},
                                'answer': {'message': answer, 'parent': 'user'}}}
        client = object.__new__(ChatGPTClient)
        client._get = Mock(side_effect=[history(partial), history(final)])
        client.send = Mock()
        with patch('gpty.chatgpt.time.sleep'), self.assertLogs('gpty.chatgpt'):
            reply = client._wait_for_reply(error.exception, 'submitted-user')
        self.assertEqual(reply.text, 'Complete answer')
        self.assertEqual(client._get.call_count, 2)
        self.assertIn(delta, reply.events)
        client.send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
