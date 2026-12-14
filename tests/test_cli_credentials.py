"""Credentials selection regression: combined bundles and separate token files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from textual.widgets import RichLog

from gpty.chatgpt import PREPARE, ChatGPTClient, ChatGPTError
from gpty.harness import main as harness_main
from gpty.harness.app import HarnessApp, build_app
from gpty.harness.state import EventKind
from gpty.main import credentials_path
from gpty.protocol import CONVERSATION


class CredentialsSelectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.tokens = self.root / 'tokens.json'
        self.full = self.root / 'full.json'
        self.tokens.write_text(json.dumps({'chatreq': 'token'}))
        self.full.write_text(json.dumps({'auth': 'Bearer fake', 'cookie': 'session=fake'}))

    def test_token_only_file_uses_full_handoff(self):
        with patch.dict(os.environ, {'HOME': str(self.root)}, clear=True), patch('gpty.main.DEFAULT_CREDENTIALS', self.full):
            # Use a private cwd so a real user's local creds do not affect this check.
            previous = Path.cwd()
            try:
                os.chdir(self.root)
                self.assertEqual(credentials_path(tokens=str(self.tokens)), str(self.full))
            finally:
                os.chdir(previous)

    def test_combined_token_file_is_used_as_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(credentials_path(tokens=str(self.full)), str(self.full))

    def test_explicit_path_wins_even_when_invalid(self):
        self.assertEqual(credentials_path(str(self.tokens),str(self.full)),str(self.tokens))
        with self.assertRaises(ChatGPTError) as error:
            ChatGPTClient(self.tokens)
        self.assertIn(str(self.tokens), str(error.exception))
        self.assertIn('missing auth, cookie',str(error.exception))
        self.assertNotIn('Bearer fake',str(error.exception))

    def test_environment_is_an_explicit_override(self):
        with patch.dict(os.environ, {'CHATGPT_CREDENTIALS': str(self.tokens)}):
            self.assertEqual(credentials_path(tokens=str(self.full)),str(self.tokens))

    def test_harness_launch_discovers_project_bundle_before_home_bundle(self):
        metadata = dict.fromkeys(
            ('device', 'version', 'build', 'session', 'lang', 'genui'), 'test'
        )
        bundle = {'auth': 'fake', 'cookie': 'session=fake', **metadata}
        (self.root / 'creds.json').write_text(json.dumps(bundle))
        home = self.root / 'home'
        home_bundle = home / '.chatgpt' / 'creds.json'
        home_bundle.parent.mkdir(parents=True)
        home_bundle.write_text(json.dumps({**bundle, 'auth': 'wrong-bundle'}))
        subdirectory = self.root / 'subdirectory'
        subdirectory.mkdir()

        def check_backend(app):
            backend = app.harness.model
            try:
                headers = dict(backend.client.headers(PREPARE))
                self.assertEqual(headers['Authorization'], 'Bearer fake')
            finally:
                backend.close()

        with (
            patch.dict(os.environ, {'HOME': str(home)}, clear=True),
            patch('gpty.main.Path.cwd', return_value=subdirectory),
            patch.object(HarnessApp, 'run', check_backend),
        ):
            self.assertEqual(harness_main([]), 0)

    def test_home_bundle_remains_available_for_harness(self):
        home_bundle = self.root / '.chatgpt' / 'creds.json'
        home_bundle.parent.mkdir()
        home_bundle.write_text(self.full.read_text())

        with (
            patch.dict(os.environ, {'HOME': str(self.root)}, clear=True),
            patch('gpty.main.Path.cwd', return_value=self.root),
            patch('gpty.main.DEFAULT_CREDENTIALS', self.root / 'missing.json'),
        ):
            self.assertEqual(credentials_path(), str(home_bundle))

    def test_request_uses_auth_without_requiring_uncaptured_browser_metadata(self):
        with ChatGPTClient({
            'auth': 'fake',
            'cookie': 'session=fake',
            'device': 'test-device',
        }) as client:
            for path in (PREPARE, CONVERSATION):
                with self.subTest(path=path):
                    headers = dict(client.headers(path))
                    self.assertEqual(headers['Authorization'], 'Bearer fake')
                    self.assertEqual(headers['OAI-Device-Id'], 'test-device')
                    self.assertNotIn('OAI-Session-Id', headers)
                    self.assertNotIn('oai-genui-client-actions', headers)


class CredentialErrorDisplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_error_details_fit_in_the_narrow_event_pane(self):
        with ChatGPTClient({'auth': 'fake', 'cookie': 'session=fake'}) as client:
            app = build_app(client=client, ash_event_file='')
            app.harness.state.append(
                EventKind.ERROR,
                'model inference failed: ChatGPTError: HTTP 401: refresh the signed-in credentials',
            )
            async with app.run_test(size=(95, 40)):
                log = app.query_one('#event-log', RichLog)
                # Wrapped lines repeat the event's gutter mark; read past it.
                visible = ' '.join(
                    log.render_line(y).text.strip().lstrip('▎').strip()
                    for y in range(log.size.height)
                )
                self.assertIn('refresh the signed-in credentials', visible)


if __name__ == '__main__':
    unittest.main()
