"""Automatic provider and newer capture regression checks, without live sends."""

import unittest
from types import SimpleNamespace

from gpty.challenge import AutomaticTokenProvider
from gpty.chatgpt import SentinelTokens


class AutomaticChallengeTests(unittest.TestCase):
    def test_each_turn_uses_fresh_signals_and_matching_prepare(self):
        provider = AutomaticTokenProvider()
        provider.process = object()
        prepared = {
            "prepare_token": "test",
            "turnstile": {"required": True, "dx": "test-dx"},
        }
        calls = []

        def runtime(**payload):
            calls.append(payload)
            if payload["op"] == "requirements":
                return {"p": "fresh-p", "config": [0] * 25}
            self.assertIs(payload["prepared"], prepared)
            self.assertEqual(payload["p"], "fresh-p")
            return "fresh-result"

        provider._call = runtime

        def mint(solve, **kwargs):
            self.assertEqual(kwargs["requirements_p"], "fresh-p")
            self.assertEqual(kwargs["proof_config"], [0] * 25)
            return SentinelTokens(
                "fresh-req", solve(prepared, "fresh-p"), "fresh-proof"
            )

        client = SimpleNamespace(mint_tokens=mint)
        for _ in range(2):
            self.assertEqual(provider(client).turnstile, "fresh-result")
        self.assertEqual([c["op"] for c in calls], ["requirements", "solve"] * 2)
