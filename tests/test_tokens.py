"""Regression tests for missing files and non-consuming TUI preflight."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from src.chatgpt import ChallengeRequired, FileTokenProvider
from src.tui import select_tokens, token_status


class TokenFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'tokens.json'
        self.provider = FileTokenProvider(self.path)
        self.client = SimpleNamespace(token_provider=self.provider)

    def write(self, data):
        self.path.write_text(json.dumps(data))

    def bundle(self):
        return {'issued_at': time.time(), 'turnstile': 'test-turnstile',
                'chatreq': 'test-requirements', 'proof': 'test-proof'}

    def test_missing_file_is_not_reported_as_missing_fields(self):
        message = token_status(self.client)
        self.assertIn('Token file not found:', message)
        self.assertIn(str(self.path), message)
        self.assertNotIn('issued_at', message)

    def test_reload_after_creation_does_not_consume(self):
        self.assertIsNotNone(token_status(self.client))
        self.write(self.bundle())
        for _ in range(3):
            self.assertIsNone(token_status(self.client))
        self.assertEqual(self.provider.used, set())
        self.assertEqual(self.provider(None).proof, 'test-proof')
        self.assertIn('already attempted', token_status(self.client))

    def test_malformed_and_wrong_shape(self):
        self.path.write_text('{')
        self.assertIn('invalid JSON', token_status(self.client))
        self.write([])
        self.assertIn('JSON object', token_status(self.client))
        self.write({'turnstile': 'historical-secret'})
        self.assertIn('missing issued_at', token_status(self.client))
        self.assertNotIn('historical-secret', token_status(self.client))

    def test_invalid_timestamps(self):
        for value in [True, 'today', float('nan'), float('inf'), 10**1000]:
            data = self.bundle()
            data['issued_at'] = value
            self.write(data)
            self.assertIsNotNone(token_status(self.client))
        data = self.bundle()
        data['issued_at'] -= 120
        self.write(data)
        self.assertIsNone(token_status(self.client))
        data['expires_at'] = time.time() - 1
        self.write(data)
        self.assertIn('expiry', token_status(self.client))

    def test_invalid_bundle_fields(self):
        for updates in [{'turnstile': []}, {'proof': 123}, {'headers': []},
                        {'headers': {'Authorization': 'must-not-be-forwarded'}},
                        {'prepared': {'prepare_token': 'test'}}]:
            self.write(self.bundle() | updates)
            self.assertIsNotNone(token_status(self.client))
        data = self.bundle()
        del data['proof']
        self.write(data)
        self.assertIn('both chatreq and proof', token_status(self.client))

    def test_select_missing_path_and_later_reload(self):
        self.client.token_provider = None
        self.assertIn('/tokens', token_status(self.client))
        select_tokens(self.client, f'/tokens "{self.path}"')
        self.assertIn('not found', token_status(self.client))
        self.write(self.bundle())
        self.assertIsNone(token_status(self.client))
        self.client.token_provider(None)
        with self.assertRaises(ChallengeRequired):
            self.client.token_provider(None)


if __name__ == '__main__':
    unittest.main()
