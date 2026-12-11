"""Image upload through the real client with a fake transport; no network."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from gpty.attachments import LocalImage, upload_image
from gpty.chatgpt import ChatGPTClient, ChatGPTError


class ImageUploadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        buffer = io.BytesIO()
        Image.new('RGB', (3, 5), 'red').save(buffer, format='PNG')
        self.image = LocalImage('a.png', buffer.getvalue(), 'image/png', 3, 5)
        self.session = MagicMock()
        self.session.post.return_value = Mock(status_code=200, json=lambda: {
            'file_id': 'file-1', 'upload_url': 'https://storage.example/i?sig=secret'})
        done = Mock(status_code=200)
        done.iter_lines.return_value = [json.dumps(
            {'file_id': 'file-1', 'event': 'file.processing.completed'})]
        self.session.stream.side_effect = lambda *a, **k: contextlib.nullcontext(done)
        self.client = ChatGPTClient(
            {'auth': 'fake-auth', 'cookie': 'session=fake'}, session=self.session,
            token_provider=lambda client: None, archive_root=Path(temp.name))
        self.storage = MagicMock()
        self.storage.__enter__.return_value = self.storage
        self.storage.put.return_value = Mock(status_code=201)

    def upload(self):
        with patch('gpty.api.client', return_value=self.storage):
            return upload_image(self.client, self.image, referer='https://chatgpt.com/')

    def test_bytes_go_to_a_separate_session_without_credentials(self):
        part, attachment = self.upload()
        self.assertEqual(part['asset_pointer'], 'sediment://file-1')
        self.assertEqual(attachment['id'], 'file-1')
        self.session.put.assert_not_called()
        put = self.storage.put.call_args.kwargs
        self.assertEqual(put['content'], self.image.data)
        self.assertFalse({'authorization', 'cookie'} & {k.lower() for k in put['headers']})

    def test_failure_names_the_error_type_but_not_the_signed_url(self):
        self.storage.put.side_effect = RuntimeError('https://storage.example/i?sig=secret')
        with self.assertRaises(ChatGPTError) as error:
            self.upload()
        self.assertIn('RuntimeError', str(error.exception))
        self.assertNotIn('secret', str(error.exception))
