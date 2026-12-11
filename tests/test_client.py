"""Offline protocol regression tests: python -m unittest tests.test_client -v."""
import contextlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch as mock_patch

from src.chatgpt import (ChatGPTClient, ChatGPTError, ChallengeRequired, CONVERSATION,
                         DEFAULT_HAR, FileTokenProvider, HARProtocol, PREPARE, SentinelTokens)
from src.http import client as http_client
from src.protocol import WebProtocol
from src.sse import StreamError, read_reply


def stream(text='Hello', conversation='server-id', message='assistant-id'):
    frames = ['"v1"', json.dumps({'p': '', 'o': 'add', 'v': {
        'conversation_id': conversation, 'message': {'id': message,
        'author': {'role': 'assistant'}, 'channel': 'final', 'recipient': 'all',
        'content': {'content_type': 'text', 'parts': ['']}}}}),
        json.dumps({'p': '/message/content/parts/0', 'o': 'append', 'v': text[:2]}),
        json.dumps({'v': text[2:]}), '[DONE]']
    return '\n\n'.join('data: ' + frame for frame in frames) + '\n\n'


class Response:
    def __init__(self, data=None, text='', status=200):
        self.data, self.text, self.status_code = data, text, status
        self.headers = {'content-type': 'text/event-stream'}

    def json(self):
        return self.data

    def iter_lines(self):
        return iter(self.text.splitlines())


class Cookies:
    def set(self, *args, **kwargs):
        pass


class Session:
    def __init__(self, status=200, text=None):
        self.headers, self.cookies, self.calls = {}, Cookies(), []
        self.status = status
        self.text = stream() if text is None else text

    def post(self, path, **kwargs):
        self.calls.append((path, kwargs))
        return Response({'conduit_token': 'fresh-conduit'})

    @contextlib.contextmanager
    def stream(self, method, path, **kwargs):
        self.calls.append((path, kwargs))
        yield Response(text=self.text, status=self.status)


class ClientTests(unittest.TestCase):
    def make_client(self, session=None, provider=None):
        archive = tempfile.TemporaryDirectory()
        self.addCleanup(archive.cleanup)
        credentials = {k: 'test-value' for k in ('auth', 'device', 'version', 'build', 'session',
                                               'lang', 'echo', 'telemetry', 'genui', 'account')}
        credentials['cookie'] = 'session=test-cookie'
        with mock_patch('src.chatgpt.HARProtocol', side_effect=AssertionError('HAR must not be loaded')):
            return ChatGPTClient(credentials, session=session or Session(), token_provider=provider,
                                 archive_root=archive.name)

    def test_transport_options_and_firefox_headers(self):
        with http_client() as session:
            client = self.make_client(session=session)
            headers = client.headers(CONVERSATION)
            request = session.build_request('POST', 'https://chatgpt.com' + CONVERSATION,
                                             headers=headers, content=b'{}')
            self.assertIn('Firefox/156.0', request.headers['user-agent'])
            self.assertEqual(request.headers['accept'], 'text/event-stream')
            self.assertFalse(any(k.startswith('sec-ch-') for k in request.headers))
            self.assertEqual(request.headers['cookie'], 'session=test-cookie')

    def test_explicit_headers_use_only_current_tokens(self):
        client = self.make_client()
        changes = SentinelTokens('fresh-req', 'fresh-ts', 'fresh-proof').request_headers()
        actual = {k.lower(): v for k, v in client.headers(CONVERSATION, extra=changes)}
        self.assertEqual(actual['openai-sentinel-turnstile-token'], 'fresh-ts')
        self.assertEqual(actual['authorization'], 'Bearer test-value')
        self.assertEqual(actual['x-openai-target-path'], CONVERSATION)
        self.assertNotIn('x-oai-is-client-observation', actual)
        self.assertNotIn('cookie', actual)

    def test_bodies_are_independent_and_timezone_is_consistent(self):
        protocol = WebProtocol()
        with mock_patch.dict('os.environ', {'TZ': 'America/Edmonton'}):
            body = protocol.body(CONVERSATION)
        self.assertEqual(body['timezone'], 'America/Edmonton')
        self.assertIn(body['timezone_offset_min'], (360, 420))
        body['messages'][0]['metadata']['selected_sources'].append('old-source')
        self.assertEqual(protocol.body(CONVERSATION)['messages'][0]['metadata']['selected_sources'], [])
        self.assertNotIn('messages', protocol.body(PREPARE))

    def test_cli_sends_without_opening_any_har(self):
        import contextlib
        import io
        from src.main import main
        client = self.make_client(provider=lambda _: SentinelTokens('req', 'ts', 'proof'))
        original_read = Path.read_text
        def read(path, *args, **kwargs):
            if path.suffix == '.har':
                raise AssertionError('CLI tried to read a HAR')
            return original_read(path, *args, **kwargs)
        with mock_patch.object(Path, 'read_text', read), mock_patch('src.main.ChatGPTClient', return_value=client) as factory:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(['--credentials', 'unused.json', '--no-images', 'send', 'hello', '--json']), 0)
        self.assertEqual(json.loads(output.getvalue())['text'], 'Hello')
        self.assertNotIn('har', factory.call_args.kwargs)

    def test_new_and_followup(self):
        count = iter(range(3))
        client = self.make_client(provider=lambda _: SentinelTokens('req', f'ts-{next(count)}', 'proof'))
        self.assertEqual(client.send('hello'), 'Hello')
        calls = client.session.calls
        first_prepare = json.loads(calls[0][1]['content'])
        first_body = json.loads(calls[1][1]['content'])
        self.assertNotIn('conversation_id', first_prepare)
        self.assertNotIn('conversation_id', first_body)
        self.assertEqual(first_body['parent_message_id'], 'client-created-root')
        self.assertEqual(first_body['messages'][0]['content']['parts'], ['hello'])
        self.assertEqual(client.conversation_id, 'server-id')
        self.assertEqual(client.send('next', client.conversation_id), 'Hello')
        followup = json.loads(calls[3][1]['content'])
        self.assertEqual(followup['conversation_id'], 'server-id')
        self.assertEqual(followup['parent_message_id'], 'assistant-id')
        trace1 = dict(calls[0][1]['headers'])['x-oai-turn-trace-id']
        trace2 = dict(calls[1][1]['headers'])['x-oai-turn-trace-id']
        self.assertEqual(trace1, trace2)
        for path, request in calls:
            self.assertEqual(int(dict(request['headers'])['Content-Length']), len(request['content']))

    def test_mint_flow_uses_fresh_tokens_and_no_har_one_shot_headers(self):
        from src import _pow
        client = self.make_client()
        client.credentials['p'] = _pow.requirements_token_blocking(json.dumps([0] * 25))
        def post(path, **kwargs):
            client.session.calls.append((path, kwargs))
            if path.endswith('/prepare'):
                return Response({'prepare_token': 'fresh-prepare',
                                 'proofofwork': {'required': True, 'seed': 'test-seed', 'difficulty': 'ffffffff'},
                                 'turnstile': {'required': True}})
            if path.endswith('/finalize'):
                return Response({'token': 'fresh-chatreq'})
            self.fail('The application finalize flow must not call sentinel/req')
        client.session.post = post
        tokens = client.mint_tokens('fresh-turnstile')
        self.assertEqual(tokens.chat_requirements, 'fresh-chatreq')
        self.assertTrue(_pow.verify('test-seed', 'ffffffff', tokens.proof))
        calls = client.session.calls
        self.assertEqual([path.rsplit('/', 1)[-1] for path, _ in calls], ['prepare', 'finalize'])
        self.assertEqual(json.loads(calls[1][1]['content']),
                         {'prepare_token': 'fresh-prepare', 'proofofwork': tokens.proof,
                          'turnstile': 'fresh-turnstile'})
        for _, request in calls:
            self.assertFalse(any(k.lower().startswith('openai-sentinel-') for k, _ in request['headers']))

    def test_existing_prepare_and_turnstile_callback_stay_bound(self):
        from src import _pow
        client = self.make_client()
        p = _pow.requirements_token_blocking(json.dumps([0] * 25))
        prepared = {'prepare_token': 'same-prepare', 'proofofwork': {'required': False},
                    'turnstile': {'required': True, 'dx': 'opaque'}}
        def turnstile(challenge, original_p):
            self.assertIs(challenge, prepared)
            self.assertEqual(original_p, p)
            return 'same-challenge-result'
        def post(path, **kwargs):
            client.session.calls.append((path, kwargs))
            return Response({'token': 'requirements'})
        client.session.post = post
        tokens = client.mint_tokens(turnstile, prepared=prepared, requirements_p=p)
        self.assertIsNone(tokens.proof)
        self.assertNotIn('openai-sentinel-proof-token', tokens.request_headers())
        self.assertEqual(len(client.session.calls), 1)
        self.assertEqual(json.loads(client.session.calls[0][1]['content']),
                         {'prepare_token': 'same-prepare', 'turnstile': 'same-challenge-result'})

    def test_missing_tokens_makes_no_requests(self):
        client = self.make_client()
        client.token_provider = None
        with self.assertRaises(ChallengeRequired):
            client.send('hello')
        self.assertEqual(client.session.calls, [])

    def test_rejected_turn_does_not_advance_parent_or_retry(self):
        client = self.make_client(session=Session(status=403),
                                  provider=lambda _: SentinelTokens('req', 'ts', 'proof'))
        with self.assertRaises(ChallengeRequired):
            client.send('hello')
        self.assertEqual(len(client.session.calls), 2)
        self.assertIsNone(client.conversation_id)
        with self.assertRaises(ChallengeRequired):
            client.send('hello')
        self.assertEqual(len(client.session.calls), 2)

    def test_unknown_conversation_requires_parent(self):
        client = self.make_client()
        with self.assertRaisesRegex(ChatGPTError, 'parent_message_id'):
            client.send('hello', 'unknown')
        self.assertEqual(client.session.calls, [])

    def test_inherited_append_unicode_and_truncation(self):
        reply = read_reply(stream('héllo 👋').splitlines())
        self.assertEqual(reply.text, 'héllo 👋')
        with self.assertRaises(StreamError):
            read_reply(stream().replace('data: [DONE]', '').splitlines())

    def test_error_frame(self):
        with self.assertRaises(StreamError):
            read_reply(['data: {"error":{"message":"private detail"}}', '', 'data: [DONE]', ''])

    def test_all_captured_streams(self):
        original = Path(__file__).resolve().parents[1] / 'src/chatgpt.com_Archive [26-09-06 13-25-26].har'
        if not original.exists():
            self.skipTest('Optional historical capture is not installed')
        lengths = []
        for entry in json.loads(original.read_text())['log']['entries']:
            if entry['request']['url'].endswith(CONVERSATION) and entry['response']['status'] == 200:
                reply = read_reply(entry['response']['content']['text'].splitlines())
                self.assertTrue(reply.conversation_id)
                self.assertTrue(reply.message_id)
                lengths.append(len(reply.text))
        # Two captured image/tool turns finish with empty assistant text.
        self.assertEqual(lengths, [3, 82, 32, 2033, 319, 0, 0, 108, 65])

    def test_token_file_freshness_and_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tokens.json'
            data = {'issued_at': time.time(), 'turnstile': 'fresh', 'chatreq': 'req', 'proof': 'proof'}
            path.write_text(json.dumps(data))
            provider = FileTokenProvider(path)
            self.assertEqual(provider(None).turnstile, 'fresh')
            with self.assertRaises(ChallengeRequired):
                provider(None)
            data.update(issued_at=time.time() - 120, expires_at=time.time() - 1, turnstile='different')
            path.write_text(json.dumps(data))
            with self.assertRaises(ChallengeRequired):
                provider(None)


if __name__ == '__main__':
    unittest.main()
