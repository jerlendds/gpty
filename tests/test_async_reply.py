"""Async image completion polls the existing turn without resending it."""
import json
import unittest
from unittest.mock import Mock, patch

from gpty.chatgpt import ChatGPTClient, ChatGPTError
from gpty.sse import ReplyPending, read_reply


class AsyncReplyTests(unittest.TestCase):
    def test_empty_completion_is_pending(self):
        event = {'conversation_id': 'chat', 'message': {'id': 'blank', 'author': {'role': 'assistant'},
                 'channel': 'final', 'content': {'content_type': 'text', 'parts': ['']}}}
        with self.assertRaises(ReplyPending) as error:
            read_reply(['data: ' + json.dumps(event), '', 'data: [DONE]', ''])
        self.assertEqual(error.exception.conversation_id, 'chat')
        self.assertEqual(error.exception.messages[0]['id'], 'blank')

    def test_polls_until_current_turn_image_arrives(self):
        old = {'id': 'old', 'author': {'role': 'assistant'}, 'channel': 'final',
               'content': {'content_type': 'text', 'parts': ['Previous answer']}}
        user = {'id': 'new-user', 'author': {'role': 'user'}, 'content': {'parts': ['Generate']}}
        image = {'id': 'image', 'author': {'role': 'tool'}, 'content': {'content_type': 'multimodal_text',
                 'parts': [{'asset_pointer': 'sediment://file_abc'}]}}
        mapping = {'old': {'message': old, 'parent': None},
                   'user': {'message': user, 'parent': 'old'}}
        client = object.__new__(ChatGPTClient)
        client._get = Mock(side_effect=[{'mapping': mapping},
            {'mapping': {**mapping, 'image': {'message': image, 'parent': 'user'}}}])
        client.send = Mock()
        with patch('gpty.chatgpt.time.sleep'), self.assertLogs('gpty.chatgpt'):
            reply = client._wait_for_reply(ReplyPending('chat', [], []), 'new-user')
        self.assertEqual(reply.message_id, 'image')
        self.assertEqual(client._get.call_count, 2)
        client.send.assert_not_called()
        self.assertNotIn(old, reply.messages)

    def test_timeout_keeps_conversation_id_and_archives_pending_data(self):
        client = object.__new__(ChatGPTClient)
        client._get = Mock(return_value={'mapping': {}})
        client._archive_conversation = Mock()
        with patch('gpty.chatgpt.time.monotonic', side_effect=[0, 0, 0, 1, 1]), \
             self.assertLogs('gpty.chatgpt'), self.assertRaisesRegex(ChatGPTError, 'read chat'):
            client._wait_for_reply(ReplyPending('chat', [], []), 'user', timeout=1)
        self.assertEqual(client.conversation_id, 'chat')
        client._archive_conversation.assert_called_once()
