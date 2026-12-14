"""Offline conversation reads and CLI routing."""
import contextlib
import io
import json
import unittest
from unittest.mock import Mock, patch

from gpty.chatgpt import ChatGPTClient, ChatGPTError
from gpty.main import main


class ConversationTests(unittest.TestCase):
    def test_pagination_preserves_metadata_and_short_pages(self):
        client = object.__new__(ChatGPTClient)
        client.list_conversations = Mock(side_effect=[
            {'items': [{'id': 'a', 'title': 'First', 'extra': 42}], 'total': 2},
            {'items': [{'id': 'b', 'title': 'Second'}], 'total': 2},
        ])
        result = client.all_conversations(limit=100, archived=True)
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['items'][0]['extra'], 42)
        self.assertEqual(client.list_conversations.call_args.kwargs,
                         {'offset': 1, 'limit': 100, 'archived': True})

    def test_repeated_page_fails(self):
        client = object.__new__(ChatGPTClient)
        client.list_conversations = Mock(return_value={'items': [{'id': 'a'}], 'total': 3})
        with self.assertRaisesRegex(ChatGPTError, 'repeated'):
            client.all_conversations()

    def test_history_encodes_id_and_retains_tree(self):
        client = object.__new__(ChatGPTClient)
        client._archive_conversation = Mock()
        client._get = Mock(return_value={'mapping': {'node': {'message': None}}})
        self.assertIn('mapping', client.get_conversation('WEB:a/b?c'))
        client._get.assert_called_once_with('/backend-api/conversation/a%2Fb%3Fc')

    def test_get_auth_errors_are_safe(self):
        client = object.__new__(ChatGPTClient)
        client.headers = Mock(return_value=[])
        client.session = Mock()
        client.session.get.return_value.status_code = 401
        with self.assertRaisesRegex(ChatGPTError, 'HTTP 401'):
            client._get('/backend-api/conversations')

    def test_cli_list_and_history(self):
        with patch('gpty.main.ChatGPTClient') as cls:
            client = cls.return_value.__enter__.return_value
            client.list_conversations.return_value = {'items': [{'id': 'a', 'title': 'Hello'}]}
            client.get_conversation.return_value = {'mapping': {'a': {}}}
            for args, expected in [(['list', '--titles'], 'a\tHello'),
                                   (['read', 'a'], None),
                                   (['history', 'a'], None)]:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main(args), 0)
                if expected:
                    self.assertEqual(output.getvalue().strip(), expected)
                else:
                    self.assertIn('mapping', json.loads(output.getvalue()))
                    client.get_conversation.assert_called_with('a')
            client.send.assert_not_called()
            client.list_conversations.assert_called_once_with(offset=0, limit=100, archived=False)
            client.all_conversations.assert_not_called()

    def test_all_is_not_supported(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(['list', '--all'])
        self.assertEqual(error.exception.code, 2)
