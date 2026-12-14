"""Returned thinking summaries stay visible in replies, history, and archives."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpty.archive import ConversationArchive
from gpty.main import main
from gpty.rendering import print_history, transcript_lines
from gpty.sse import read_reply


def reply_fixture():
    messages = [
        {'id': 'thinking', 'author': {'role': 'assistant'},
         'content': {'content_type': 'reasoning_recap', 'content': 'Checked the available sources.'},
         'metadata': {'finished_duration_sec': 15}},
        {'id': 'progress', 'author': {'role': 'assistant'}, 'channel': 'commentary',
         'content': {'content_type': 'text', 'parts': ['Using the survey category.']}},
        {'id': 'answer', 'author': {'role': 'assistant'}, 'channel': 'final',
         'content': {'content_type': 'text', 'parts': ['```python\nprint("Hello")\n```']}},
    ]
    lines = []
    for message in messages:
        lines.extend(['data: ' + json.dumps({'conversation_id': 'chat', 'message': message}), ''])
    lines.extend(['data: [DONE]', ''])
    return read_reply(lines)


class TranscriptTests(unittest.TestCase):
    def test_stream_and_tui_layout(self):
        reply = reply_fixture()
        self.assertEqual(len(reply.traces), 2)
        self.assertIn('worked for 15s', reply.display_text)
        self.assertIn('Using the survey', reply.display_text)
        self.assertTrue(reply.text.startswith('```python'))
        lines = transcript_lines('Assistant: ' + reply.display_text, 80)
        text = '\n'.join(''.join(s.text for s in line) for line in lines)
        self.assertIn('Checked the available sources.', text)
        self.assertIn('print', text)

    def test_archive_and_history_recap(self):
        reply = reply_fixture()
        with tempfile.TemporaryDirectory() as root:
            directory, _ = ConversationArchive(root).save('model', 'chat', {'messages': reply.messages})
            log = next(Path(directory).glob('*-log.txt')).read_text()
            self.assertIn('[Thinking · worked for 15s]', log)
            self.assertIn('Checked the available sources.', log)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            print_history({'mapping': {m['id']: {'message': m} for m in reply.messages}})
        self.assertIn('Checked the available sources.', output.getvalue())

    def test_cli_text_and_json_include_traces(self):
        reply = reply_fixture()
        with patch('gpty.main.ChatGPTClient') as cls:
            client = cls.return_value.__enter__.return_value
            client.send.return_value = reply.text
            client.last_reply = reply
            client.conversation_id, client.message_id, client.conversation_url = 'chat', 'answer', 'url'
            for flags in ([], ['--json']):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(main(['send', 'hello', *flags]), 0)
                if flags:
                    data = json.loads(output.getvalue())
                    self.assertEqual(data['text'], reply.text)
                    self.assertEqual(len(data['traces']), 2)
                else:
                    self.assertIn('Checked the available sources.', output.getvalue())
