"""Offline image upload and clipboard regressions; no credentials or network required."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from src.attachments import (big_paste, clipboard_paste, document_data, document_mime_type,
                             extract_images)
from src.chatgpt import BIG_PASTE_CHARS, ChatGPTClient, ChatGPTError, CONVERSATION, SentinelTokens
from tests.test_client import Response, Session
from src.tui import PasteInput


def png():
    output = io.BytesIO()
    Image.new('RGB', (3, 5), 'red').save(output, format='PNG')
    return output.getvalue()


class UploadSession(Session):
    fail_processing = False

    def post(self, path, **kwargs):
        if path == '/backend-api/files':
            self.calls.append((path, kwargs))
            return Response({'file_id': 'file-test', 'upload_url': 'https://storage.example/image?sig=private'})
        return super().post(path, **kwargs)

    @contextlib.contextmanager
    def stream(self, method, path, **kwargs):
        if path.endswith('process_upload_stream'):
            self.calls.append((path, kwargs))
            event = 'file.processing.failed' if self.fail_processing else 'file.processing.completed'
            yield Response(text=json.dumps({'file_id': 'file-test', 'event': event,
                                            'extra': {'metadata_object_id': 'lib-test'}}))
        else:
            with super().stream(method, path, **kwargs) as response:
                yield response


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'an image.png'
        self.path.write_bytes(png())
        self.reference = f'[!!{self.path}]'
        self.storage = Mock()
        self.storage.__enter__ = Mock(return_value=self.storage)
        self.storage.__exit__ = Mock(return_value=False)
        self.storage.put.return_value = Response(status=201)
        self.patch = patch('src.attachments.http.client', return_value=self.storage)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def client(self):
        credentials = {key: 'test' for key in ('auth', 'device', 'version', 'build', 'session',
                                              'lang', 'echo', 'telemetry', 'genui', 'account')}
        credentials['cookie'] = 'test=cookie'
        count = iter(range(10))
        return ChatGPTClient(credentials, session=UploadSession(),
                             archive_root=self.temp.name,
                             token_provider=lambda _: SentinelTokens(f'req-{next(count)}', None, None))

    def test_relative_multiple_and_exact_text_removal(self):
        with patch('src.attachments.Path.open', return_value=io.BytesIO(png())):
            text, images = extract_images('a[!!relative/image.png] b')
        self.assertEqual(text, 'a b')
        self.assertEqual(images[0].name, 'image.png')
        text, images = extract_images(' a ' + self.reference + '  b' + self.reference)
        self.assertEqual(text, ' a   b')
        self.assertEqual(len(images), 2)
        self.assertEqual((images[0].width, images[0].height), (3, 5))

    def test_new_image_only_and_followup(self):
        client = self.client()
        for message, conversation in ((self.reference, None), ('Describe ' + self.reference, 'server-id')):
            self.assertEqual(client.send(message, conversation), 'Hello')
            calls = client.session.calls[-4:]
            self.assertEqual([p for p, _ in calls], ['/backend-api/files', '/backend-api/files/process_upload_stream',
                                                   CONVERSATION + '/prepare', CONVERSATION])
            body = json.loads(calls[-1][1]['content'])
            sent = body['messages'][0]
            self.assertEqual(sent['content']['content_type'], 'multimodal_text')
            self.assertEqual(sent['content']['parts'][0]['asset_pointer'], 'sediment://file-test')
            self.assertEqual(sent['metadata']['attachments'][0]['library_file_id'], 'lib-test')
            self.assertNotIn('[!!', json.dumps(sent))
            if conversation:
                self.assertEqual(body['conversation_id'], conversation)
                self.assertEqual(body['parent_message_id'], 'assistant-id')
                self.assertEqual(sent['content']['parts'][1], 'Describe ')
            else:
                self.assertNotIn('conversation_id', body)
                self.assertEqual(len(sent['content']['parts']), 1)
        put = self.storage.put.call_args.kwargs
        self.assertEqual(put['content'], png())
        self.assertFalse({'authorization', 'cookie'} & {key.lower() for key in put['headers']})

    def test_all_files_validated_before_network_or_tokens(self):
        client = self.client()
        client.token_provider = Mock()
        with self.assertRaisesRegex(ChatGPTError, 'Cannot read image'):
            client.send(self.reference + '[!!/no/such/image.png]')
        self.assertEqual(client.session.calls, [])
        client.token_provider.assert_not_called()
        self.path.write_bytes(b'not an image')
        with self.assertRaisesRegex(ChatGPTError, 'Invalid or unsupported'):
            client.send(self.reference)
        self.assertEqual(client.session.calls, [])

    def test_upload_failure_does_not_send_or_consume_tokens(self):
        client = self.client()
        client.session.fail_processing = True
        client.token_provider = Mock()
        with self.assertRaisesRegex(ChatGPTError, 'processing failed'):
            client.send(self.reference)
        client.token_provider.assert_not_called()
        self.assertEqual(len(client.session.calls), 2)
        self.assertIsNone(client.conversation_id)

    def test_put_failure_redacts_signed_url(self):
        client = self.client()
        self.storage.put.side_effect = RuntimeError('https://storage.example?sig=secret')
        with self.assertRaises(ChatGPTError) as raised:
            client.send(self.reference)
        self.assertNotIn('secret', str(raised.exception))
        self.assertEqual(len(client.session.calls), 1)

    def test_plain_text_after_image_has_no_attachments(self):
        client = self.client()
        client.send(self.reference)
        client.send('hello', client.conversation_id)
        body = json.loads(client.session.calls[-1][1]['content'])
        self.assertEqual(body['messages'][0]['content'], {'content_type': 'text', 'parts': ['hello']})
        self.assertNotIn('attachments', body['messages'][0]['metadata'])

    def test_clipboard_image_snapshot_and_text(self):
        with patch.dict('os.environ', {'WAYLAND_DISPLAY': ''}), patch('shutil.which', return_value='/usr/bin/xclip'), patch('subprocess.run') as run:
            run.side_effect = [SimpleNamespace(stdout=b'image/png\nUTF8_STRING\n'), SimpleNamespace(stdout=png())]
            marker = clipboard_paste(self.temp.name)
            self.assertEqual(extract_images(marker)[1][0].data, png())
            self.assertEqual(run.call_args.args[0][-1], 'image/png')
            run.side_effect = [SimpleNamespace(stdout=b'UTF8_STRING\n'), SimpleNamespace(stdout=b'hello\nworld')]
            self.assertEqual(clipboard_paste(self.temp.name), 'hello\nworld')
        with patch.dict('os.environ', {'WAYLAND_DISPLAY': 'wayland-0'}), patch('shutil.which', return_value='/usr/bin/wl-paste'), patch('subprocess.run') as run:
            run.side_effect = [SimpleNamespace(stdout=b'image/png\n'), SimpleNamespace(stdout=png())]
            self.assertTrue(clipboard_paste(self.temp.name).startswith('[!!'))
            self.assertEqual(run.call_args.args[0][:2], ['wl-paste', '--no-newline'])

    def test_cli_send_resolves_existing_parent_and_uploads(self):
        from src.main import main
        client = self.client()
        client.resume_conversation = Mock(side_effect=lambda conversation, **_: client.parents.update({conversation: 'saved-parent'}))
        with patch('src.main.ChatGPTClient', return_value=client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--no-images', 'send', 'Look ' + self.reference,
                                   '--conversation-id', 'existing']), 0)
        client.resume_conversation.assert_called_once_with('existing', model=None)
        body = json.loads(client.session.calls[-1][1]['content'])
        self.assertEqual(body['parent_message_id'], 'saved-parent')
        self.assertEqual(body['conversation_id'], 'existing')
        self.assertEqual(body['messages'][0]['content']['parts'][1], 'Look ')

    def test_explicit_parent_skips_history_lookup(self):
        from src.main import main
        client = self.client()
        client.resume_conversation = Mock()
        with patch('src.main.ChatGPTClient', return_value=client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--no-images', 'send', self.reference, '--conversation-id', 'existing',
                                   '--parent-message-id', 'explicit-parent']), 0)
        client.resume_conversation.assert_not_called()
        body = json.loads(client.session.calls[-1][1]['content'])
        self.assertEqual(body['parent_message_id'], 'explicit-parent')

    def test_bracketed_paste_never_emits_enter(self):
        paste = PasteInput()
        result = None
        for key in '\x1b[200~hello\n[!!/tmp/file.png]\x1b[201~':
            consumed, result = paste.feed(key)
            self.assertTrue(consumed)
        self.assertEqual(result, 'hello\n[!!/tmp/file.png]')
        self.assertEqual(paste.feed('\n'), (False, None))


if __name__ == '__main__':
    unittest.main()

class DocumentSession(Session):
    """Mimics the captured document upload: indexing carries the library identity."""
    file_ids = None

    def post(self, path, **kwargs):
        if path == '/backend-api/files':
            self.calls.append((path, kwargs))
            body = json.loads(kwargs['content'])
            file_id = f'file-{len(self.calls)}'
            (self.file_ids if self.file_ids is not None else []).append(file_id)
            self.last_create = body
            return Response({'file_id': file_id, 'upload_url': 'https://storage.example/doc?sig=private'})
        return super().post(path, **kwargs)

    @contextlib.contextmanager
    def stream(self, method, path, **kwargs):
        if path.endswith('process_upload_stream'):
            self.calls.append((path, kwargs))
            file_id = json.loads(kwargs['content'])['file_id']
            yield Response(text='\n'.join([
                json.dumps({'file_id': file_id, 'event': 'file.processing.started', 'extra': None}),
                json.dumps({'file_id': file_id, 'event': 'file.indexing.completed', 'extra': {
                    'mime_type': 'text/markdown', 'metadata_object_id': f'lib-{file_id}',
                    'library_file_name': 'Pasted markdown(20260910-201318).md'}}),
                json.dumps({'file_id': file_id, 'event': 'file.processing.completed', 'extra': None}),
            ]))
        else:
            with super().stream(method, path, **kwargs) as response:
                yield response


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.storage = Mock()
        self.storage.__enter__ = Mock(return_value=self.storage)
        self.storage.__exit__ = Mock(return_value=False)
        self.storage.put.return_value = Response(status=201)
        self.patch = patch('src.attachments.http.client', return_value=self.storage)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def client(self, **kwargs):
        credentials = {key: 'test' for key in ('auth', 'device', 'version', 'build', 'session',
                                               'lang', 'echo', 'telemetry', 'genui', 'account')}
        credentials['cookie'] = 'test=cookie'
        count = iter(range(10))
        return ChatGPTClient(credentials, session=DocumentSession(),
                             archive_root=self.temp.name,
                             token_provider=lambda _: SentinelTokens(f'req-{next(count)}', None, None),
                             **kwargs)

    def sent_body(self, client):
        return json.loads(client.session.calls[-1][1]['content'])

    def test_big_paste_upload_matches_capture(self):
        client = self.client()
        paste = 'x' * (BIG_PASTE_CHARS + 1)
        self.assertEqual(client.send(paste), 'Hello')

        paths = [path for path, _ in client.session.calls]
        self.assertEqual(paths, ['/backend-api/files', '/backend-api/files/process_upload_stream',
                                 CONVERSATION + '/prepare', CONVERSATION])

        create = json.loads(client.session.calls[0][1]['content'])
        self.assertEqual(create['file_name'], 'Pasted markdown.md')
        self.assertEqual(create['use_case'], 'my_files')
        self.assertEqual(create['selection_method'], 'generated_big_paste')
        self.assertEqual(create['mime_type'], 'text/markdown')
        self.assertEqual(create['client_resolved_mime_type'], 'text/markdown')
        self.assertEqual(create['mime_resolution_source'], 'filename_extension')
        self.assertEqual(create['file_size'], len(paste))
        self.assertTrue(create['store_in_library'])

        process = json.loads(client.session.calls[1][1]['content'])
        self.assertEqual(process['use_case'], 'my_files')
        self.assertTrue(process['index_for_retrieval'])
        # A brand-new conversation has no thread to originate from.
        self.assertNotIn('library_file_info', process['metadata'])

        prepare = json.loads(client.session.calls[2][1]['content'])
        self.assertEqual(prepare['attachment_mime_types'], ['text/markdown'])
        self.assertEqual(prepare['client_prepare_source'], 'file_picker')

        sent = self.sent_body(client)['messages'][0]
        # Documents contribute no part: the message stays plain text.
        self.assertEqual(sent['content']['content_type'], 'text')
        self.assertNotIn(paste, sent['content']['parts'][0])
        attachment = sent['metadata']['attachments'][0]
        self.assertEqual(attachment, {
            'id': 'file-1', 'size': len(paste),
            'name': 'Pasted markdown(20260910-201318).md', 'mime_type': 'text/markdown',
            'source': 'local', 'is_big_paste': True, 'library_file_id': 'lib-file-1',
        })

        put = self.storage.put.call_args.kwargs
        self.assertEqual(put['content'], paste.encode())
        self.assertEqual(put['headers']['Content-Type'], 'text/markdown')
        self.assertFalse({'authorization', 'cookie'} & {key.lower() for key in put['headers']})

    def test_followup_paste_records_originating_thread(self):
        client = self.client()
        client.send('short')
        client.send('y' * (BIG_PASTE_CHARS + 1), client.conversation_id)
        process = json.loads([kwargs for path, kwargs in client.session.calls
                              if path.endswith('process_upload_stream')][-1]['content'])
        self.assertEqual(process['metadata']['library_file_info'], {
            'origination_message_id': 'assistant-id',
            'origination_thread_id': client.conversation_id,
            'library_artifact_type': 'writing_block',
        })

    def test_threshold_disabled_inlines_text(self):
        for client in (self.client(big_paste_chars=0), self.client()):
            paste = 'z' * (BIG_PASTE_CHARS + 1)
            if client.big_paste_chars:
                client.send(paste, big_paste=False)
            else:
                client.send(paste)
            self.assertEqual([path for path, _ in client.session.calls],
                             [CONVERSATION + '/prepare', CONVERSATION])
            sent = self.sent_body(client)['messages'][0]
            self.assertEqual(sent['content']['parts'], [paste])
            self.assertNotIn('attachments', sent['metadata'])

    def test_explicit_documents_are_picked_not_pasted(self):
        path = Path(self.temp.name) / 'notes.md'
        path.write_text('# notes\n')
        client = self.client()
        client.send('read this', documents=[path])
        create = json.loads(client.session.calls[0][1]['content'])
        self.assertEqual(create['selection_method'], 'file_picker')
        self.assertEqual(create['file_name'], 'notes.md')
        self.assertEqual(create['mime_type'], 'text/markdown')
        sent = self.sent_body(client)['messages'][0]
        self.assertEqual(sent['content']['parts'], ['read this'])
        self.assertFalse(sent['metadata']['attachments'][0]['is_big_paste'])

    def test_missing_document_never_reaches_the_network(self):
        client = self.client()
        client.token_provider = Mock()
        with self.assertRaisesRegex(ChatGPTError, 'Cannot read document'):
            client.send('hi', documents=['/no/such/file.md'])
        self.assertEqual(client.session.calls, [])
        client.token_provider.assert_not_called()

    def test_document_mime_types_from_extension(self):
        self.assertEqual(document_mime_type('a.md'), 'text/markdown')
        self.assertEqual(document_mime_type('a.py'), 'text/x-python')
        self.assertEqual(document_mime_type('a.unknown-ext'), 'application/octet-stream')
        self.assertEqual(big_paste('x', index=2).name, 'Pasted markdown (2).md')
        with self.assertRaisesRegex(ChatGPTError, 'empty'):
            document_data('a.md', b'')
