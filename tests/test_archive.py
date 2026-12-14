"""Offline persistence, attachment, and stream regressions."""
import contextlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gpty.archive import ConversationArchive, download
from gpty.chatgpt import ChatGPTClient, CONVERSATION, SentinelTokens
from gpty.sse import read_reply


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.archive = ConversationArchive(self.root / '.chatgpt')
        self.message = {'id': 'assistant-id', 'author': {'role': 'assistant'},
                        'content': {'content_type': 'text', 'parts': ['Hello 👋']},
                        'metadata': {'model_slug': 'actual-model'}}
        self.payload = {'messages': [self.message]}

    def test_logs_metadata_and_followups(self):
        first, _ = self.archive.save('model', 'chat', self.payload, prompt='Hi')
        second, _ = self.archive.save('model', 'chat', self.payload, prompt='Next')
        self.assertEqual(first, second)
        self.assertEqual(first, self.root / '.chatgpt/model/chat')
        logs = sorted(first.glob('*-log.txt'))
        self.assertEqual(len(logs), 2)
        self.assertIn('[user]\nHi', logs[0].read_text())
        self.assertIn('Hello 👋', logs[0].read_text())
        self.assertEqual(logs[0].stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(next(first.glob('*-response.json')).read_text()), self.payload)

    def test_paths_cannot_escape(self):
        directory, _ = self.archive.save('../../elsewhere', '../chat', self.payload)
        self.assertTrue(directory.is_relative_to(self.archive.root))
        self.assertEqual(len(directory.relative_to(self.archive.root).parts), 2)

    def test_assets_links_and_failures_are_preserved(self):
        self.message['content']['parts'] = ['![plot](https://example.org/chart.png) '
            '[source](https://example.org/article) [report](sandbox:/mnt/data/report.pdf)']
        resolve = Mock(return_value={'download_url': 'https://example.org/report.pdf'})
        with patch('gpty.archive.download', side_effect=['saved-image.png', OSError()]) as fetch:
            directory, manifest = self.archive.save('model', 'chat', self.payload,
                                                    resolve_sandbox=resolve)
        self.assertEqual(fetch.call_count, 2)
        resolve.assert_called_once_with('/mnt/data/report.pdf', 'assistant-id')
        self.assertEqual([item['status'] for item in manifest], ['saved', 'link', 'failed'])
        self.assertIn('https://example.org/article', next(directory.glob('*-urls.txt')).read_text())
        self.assertEqual(json.loads(next(directory.glob('*-files.json')).read_text()), manifest)

    def test_structured_attachment_resolution(self):
        self.message['content'] = {'content_type': 'multimodal_text', 'parts': [
            {'content_type': 'image_asset_pointer', 'asset_pointer': 'file-service://file_abc'}]}
        resolve = Mock(return_value={'download_url': 'https://example.org/signed', 'mime_type': 'image/png'})
        with patch('gpty.archive.download', return_value='image.png') as fetch:
            _, manifest = self.archive.save('model', 'chat', self.payload, resolve=resolve)
        resolve.assert_called_once_with('file_abc')
        self.assertEqual(fetch.call_args.kwargs['mime_hint'], 'image/png')
        self.assertEqual(manifest[0]['status'], 'saved')

    def test_real_file_write_uses_mime_and_separate_session(self):
        response = Mock(status_code=200, headers={'content-type': 'image/png'})
        response.iter_bytes.return_value = iter([b'PNG', b'bytes'])
        session = Mock()
        session.stream.return_value = contextlib.nullcontext(response)
        with patch('gpty.archive.public_url'), patch('gpty.archive.api.client', return_value=contextlib.nullcontext(session)):
            name = download('https://example.org/asset', self.root, 'timestamp')
        self.assertEqual(name, 'timestamp-image.png')
        self.assertEqual((self.root / name).read_bytes(), b'PNGbytes')
        session.stream.assert_called_once_with('GET', 'https://example.org/asset')

    def test_download_auth_stays_on_chatgpt_origin(self):
        redirect = Mock(status_code=302, headers={'location': 'https://example.org/image.png'})
        image = Mock(status_code=200, headers={'content-type': 'image/png'})
        image.iter_bytes.return_value = iter([b'PNG'])
        authenticated, anonymous = Mock(), Mock()
        authenticated.stream.return_value = contextlib.nullcontext(redirect)
        anonymous.stream.return_value = contextlib.nullcontext(image)
        headers = [('Authorization', 'Bearer fake')]
        with patch('gpty.archive.public_url'), patch('gpty.archive.api.client', return_value=contextlib.nullcontext(anonymous)):
            name = download('https://chatgpt.com/backend-api/estuary/content?id=fake', self.root, 'auth-test',
                            authenticated_session=authenticated, authenticated_headers=headers)
        self.assertEqual((self.root / name).read_bytes(), b'PNG')
        self.assertEqual(authenticated.stream.call_args.kwargs['headers'], headers)
        self.assertFalse(authenticated.stream.call_args.kwargs['follow_redirects'])
        anonymous.stream.assert_called_once_with('GET', 'https://example.org/image.png')

    def test_archive_uses_response_model_and_failure_does_not_raise(self):
        client = object.__new__(ChatGPTClient)
        client.model, client.archive = 'requested-model', self.archive
        client._archive_conversation('chat', self.payload, prompt='Hi')
        self.assertEqual(client.archive_path, self.root / '.chatgpt/actual-model/chat')
        client.archive = Mock()
        client.archive.save.side_effect = PermissionError()
        with self.assertLogs('gpty.chatgpt', level='WARNING') as logs:
            client._archive_conversation('chat', self.payload)
        self.assertIn('do not resend', logs.output[0])

    def test_image_only_stream_retains_payload(self):
        self.message['content'] = {'content_type': 'multimodal_text', 'parts': [
            {'asset_pointer': 'file-service://file_abc'}]}
        event = {'conversation_id': 'chat', 'message': self.message}
        reply = read_reply(['data: ' + json.dumps(event), '', 'data: [DONE]', ''])
        self.assertEqual(reply.text, '')
        self.assertEqual(reply.messages, [self.message])
        self.assertEqual(reply.events, [event])

    def test_image_generation_can_finish_on_tool_message(self):
        image = {'id': 'image-tool', 'author': {'role': 'tool', 'name': 'image_gen'},
                 'content': {'content_type': 'multimodal_text', 'parts': [
                     {'content_type': 'image_asset_pointer', 'asset_pointer': 'file-service://file_abc'}]}}
        event = {'conversation_id': 'generated-chat', 'message': image}
        reply = read_reply(['data: ' + json.dumps(event), '', 'data: [DONE]', ''])
        self.assertEqual(reply.conversation_id, 'generated-chat')
        self.assertEqual(reply.message_id, 'image-tool')
        self.assertEqual(reply.text, '')
        self.assertIn('[Attachment]', reply.display_text)
        resolve = Mock(return_value={'download_url': 'https://example.org/image.png'})
        with patch('gpty.archive.download', return_value='saved-image.png'):
            directory, manifest = self.archive.save('model', reply.conversation_id,
                                                     {'messages': reply.messages}, resolve=resolve)
        self.assertEqual(manifest[0]['status'], 'saved')
        self.assertTrue(list(directory.glob('*-log.txt')))

    def test_send_and_followup_archive_through_client(self):
        from tests.test_client import Session
        protocol = Mock()
        protocol.body.side_effect = lambda path, **kwargs: {'messages': [{}]} if path == CONVERSATION else {}
        provider = Mock(side_effect=[SentinelTokens('first', None, None), SentinelTokens('second', None, None)])
        with patch('gpty.chatgpt.WebProtocol', return_value=protocol):
            client = ChatGPTClient({'auth': 'fake', 'cookie': 'session=fake'}, session=Session(),
                                   token_provider=provider, archive_root=self.root)
        client.headers = Mock(return_value=[])
        with client:
            self.assertEqual(client.send('Hi'), 'Hello')
            self.assertEqual(client.send('Continue', client.conversation_id), 'Hello')
        logs = list((self.root / 'gpt-5-6-thinking/server-id').glob('*-log.txt'))
        self.assertEqual(len(logs), 2)
        self.assertTrue(any('Continue' in path.read_text() for path in logs))
