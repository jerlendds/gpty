"""Resume routing and active-branch selection, with no network requests."""
import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from gpty.chatgpt import ChatGPTClient, ChatGPTError
from gpty.main import main


def history():
    return {'current_node': 'current', 'mapping': {
        'root': {'parent': None, 'message': None},
        'question': {'parent': 'root', 'message': {'id': 'question', 'author': {'role': 'user'},
                                                 'content': {'parts': ['Hi']}}},
        'current': {'parent': 'question', 'message': {'id': 'parent-id', 'author': {'role': 'assistant'},
                                                     'metadata': {'model_slug': 'original-model'},
                                                     'content': {'parts': ['Hello']}}},
        'other': {'parent': 'question', 'message': {'id': 'other', 'author': {'role': 'assistant'}}},
    }}


class ResumeTests(unittest.TestCase):
    def client(self):
        client = object.__new__(ChatGPTClient)
        client.get_conversation = Mock(return_value=history())
        client.parents, client.model = {}, 'default-model'
        return client

    def test_resume_uses_active_branch_and_server_message_id(self):
        client = self.client()
        client.resume_conversation('WEB:chat')
        self.assertEqual(client.conversation_id, 'chat')
        self.assertEqual(client.parents, {'chat': 'parent-id'})
        self.assertEqual(client.model, 'original-model')
        self.assertEqual([m['id'] for m in client.resumed_messages], ['question', 'parent-id'])

    def test_model_override_and_invalid_branch(self):
        client = self.client()
        client.resume_conversation('chat', model='override')
        self.assertEqual(client.model, 'override')
        client.get_conversation.return_value['mapping']['question']['parent'] = 'current'
        with self.assertRaisesRegex(ChatGPTError, 'invalid active branch'):
            client.resume_conversation('chat')

    def test_append_cli(self):
        with patch('gpty.main.ChatGPTClient') as cls:
            client = cls.return_value.__enter__.return_value
            client.send.return_value = 'Appended'
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(['resume', 'chat', 'Next message']), 0)
            client.resume_conversation.assert_called_once_with('chat', model=None)
            client.send.assert_called_once_with('Next message', 'chat', parent_message_id=None, documents=[])
            self.assertEqual(output.getvalue().strip(), 'Appended')

    def test_interactive_cli(self):
        with patch('gpty.main.ChatGPTClient') as cls, patch('gpty.chat_tui.ChatApp') as app, \
                patch('sys.stdin.isatty', return_value=True), patch('sys.stdout.isatty', return_value=True):
            self.assertEqual(main(['resume', 'chat']), 0)
            client = cls.return_value.__enter__.return_value
            client.resume_conversation.assert_called_once_with('chat', model=None)
            app.assert_called_once_with(client, show_inline_images=True)
            app.return_value.run.assert_called_once_with()
            client.send.assert_not_called()
