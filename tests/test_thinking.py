"""Thinking-level ladder: the composer slider mapped onto model slug + effort."""
import json
import unittest
from unittest.mock import Mock

from gpty.chatgpt import (CONVERSATION, PREPARE, THINKING_LEVELS, ChatGPTClient, ChatGPTError,
                         SentinelTokens, default_effort, level_label, model_family,
                         normalize_level, resolve_thinking, thinking_level)
from gpty.protocol import WebProtocol
from tests.test_client import Response, Session

# The five stops the composer PATCHed, in slider order, captured 2026-09-10.
CAPTURED_SLIDER = [
    ('instant', 'gpt-5-6', None),
    ('medium', 'gpt-5-6-thinking', 'standard'),
    ('high', 'gpt-5-6-thinking', 'extended'),
    ('extra-high', 'gpt-5-6-thinking', 'max'),
    ('pro', 'gpt-6-pro', 'standard'),
]


class LadderTests(unittest.TestCase):
    def test_levels_match_the_captured_slider(self):
        for level, slug, effort in CAPTURED_SLIDER:
            self.assertEqual(resolve_thinking('gpt-5-6-thinking', level), (slug, effort), level)
        self.assertEqual([level for level, _, _ in CAPTURED_SLIDER], list(THINKING_LEVELS))

    def test_every_level_resolves_from_any_sibling_model(self):
        for start in ('gpt-5-6', 'gpt-5-6-thinking', 'gpt-6-pro'):
            for level, _, effort in CAPTURED_SLIDER:
                slug, resolved = resolve_thinking(start, level)
                self.assertEqual(thinking_level(slug, resolved), level, (start, level))

    def test_round_trip_through_display_labels(self):
        labels = [level_label(level, slug) for level, slug, _ in CAPTURED_SLIDER]
        self.assertEqual(labels, ['Instant', 'Medium', 'High', 'Extra High', '6 Pro'])

    def test_normalize_level_accepts_any_case_or_spacing(self):
        for spelling, expected in (('Extra High', 'extra-high'), ('extra_high', 'extra-high'),
                                   ('INSTANT', 'instant'), ('High', 'high'), ('medium', 'medium')):
            self.assertEqual(normalize_level(spelling), expected, spelling)

    def test_unknown_levels_name_the_valid_choices(self):
        with self.assertRaisesRegex(ChatGPTError, 'extra-high'):
            normalize_level('turbo')
        with self.assertRaises(ChatGPTError):
            normalize_level(3)

    def test_models_stepping_through_pro_and_thinking_slugs(self):
        # Stepping down from a pro slug returns to the family's thinking model.
        self.assertEqual(resolve_thinking('gpt-5-6-pro', 'extra-high'),
                         ('gpt-5-6-thinking', 'max'))
        # A remembered family survives the round trip through pro.
        self.assertEqual(resolve_thinking('gpt-6-pro', 'medium', family='gpt-5-6'),
                         ('gpt-5-6-thinking', 'standard'))
        # An already-pro slug stays put at the pro stop.
        self.assertEqual(resolve_thinking('gpt-5-5-pro', 'pro'), ('gpt-5-5-pro', 'standard'))

    def test_family_and_defaults(self):
        self.assertEqual(model_family('gpt-5-6-thinking'), 'gpt-5-6')
        self.assertEqual(model_family('gpt-6-pro'), 'gpt-6')
        self.assertIsNone(default_effort('gpt-5-6'))
        self.assertEqual(default_effort('gpt-5-6-thinking'), 'standard')
        # Unknown slugs are not restricted.
        self.assertEqual(resolve_thinking('gpt-9-thinking', 'extra-high'), ('gpt-9-thinking', 'max'))


class ProtocolBodyTests(unittest.TestCase):
    def test_effort_is_present_for_thinking_models_only(self):
        protocol = WebProtocol()
        for path in (CONVERSATION, PREPARE):
            self.assertEqual(protocol.body(path, thinking_effort='max')['thinking_effort'], 'max')
            self.assertNotIn('thinking_effort', protocol.body(path, thinking_effort=None))

    def test_field_order_matches_the_capture(self):
        keys = list(WebProtocol().body(PREPARE, thinking_effort='standard'))
        self.assertEqual(keys[keys.index('thinking_effort') + 1], 'local_function_names')


class ClientThinkingTests(unittest.TestCase):
    def client(self, **kwargs):
        credentials = {key: 'test' for key in ('auth', 'device', 'version', 'build', 'session',
                                               'lang', 'echo', 'telemetry', 'genui', 'account')}
        credentials['cookie'] = 'test=cookie'
        count = iter(range(20))
        return ChatGPTClient(credentials, session=Session(), archive_root=None,
                             token_provider=lambda _: SentinelTokens(f'req-{next(count)}', None, None),
                             **kwargs)

    def sent(self, client):
        return json.loads(client.session.calls[-1][1]['content'])

    def test_constructor_level_sets_model_and_effort(self):
        for level, slug, effort in CAPTURED_SLIDER:
            client = self.client(thinking=level)
            self.assertEqual((client.model, client.thinking_effort), (slug, effort), level)
            self.assertEqual(client.thinking, level)
            client.close()

    def test_every_level_reaches_both_request_bodies(self):
        for level, slug, effort in CAPTURED_SLIDER:
            client = self.client(thinking=level)
            client.send('hello')
            prepare, conversation = (json.loads(kwargs['content'])
                                     for _, kwargs in client.session.calls[-2:])
            for body in (prepare, conversation):
                self.assertEqual(body['model'], slug, level)
                self.assertEqual(body.get('thinking_effort'), effort, level)
            client.close()

    def test_per_turn_override_does_not_change_client_state(self):
        client = self.client(thinking='medium')
        client.send('hello', thinking='pro')
        body = self.sent(client)
        self.assertEqual(body['model'], 'gpt-6-pro')
        self.assertEqual(body['thinking_effort'], 'standard')
        self.assertEqual(client.thinking, 'medium')
        self.assertEqual(client.model, 'gpt-5-6-thinking')

    def test_set_thinking_switches_models(self):
        client = self.client()
        self.assertEqual(client.set_thinking('instant'), 'instant')
        self.assertEqual(client.model, 'gpt-5-6')
        self.assertIsNone(client.thinking_effort)
        self.assertEqual(client.set_thinking('extra-high'), 'extra-high')
        self.assertEqual((client.model, client.thinking_effort), ('gpt-5-6-thinking', 'max'))

    def test_record_model_config_matches_the_captured_patch(self):
        client = self.client(thinking='high')
        client.session.patch = Mock(return_value=Response({'success': True, 'message': None}))
        client.record_model_config()
        target = client.session.patch.call_args.args[0]
        self.assertEqual(target, '/backend-api/settings/user_last_used_model_config'
                                 '?model_slug=gpt-5-6-thinking&thinking_effort=extended')

        client.set_thinking('instant')
        client.record_model_config()
        self.assertEqual(client.session.patch.call_args.args[0],
                         '/backend-api/settings/user_last_used_model_config?model_slug=gpt-5-6')

    def test_resume_keeps_the_branch_effort(self):
        client = self.client()
        client.get_conversation = Mock(return_value={
            'current_node': 'b',
            'mapping': {
                'a': {'message': {'id': 'a', 'author': {'role': 'user'}}, 'parent': None},
                'b': {'message': {'id': 'b', 'author': {'role': 'assistant'},
                                  'metadata': {'model_slug': 'gpt-5-6-thinking',
                                               'thinking_effort': 'max'}},
                      'parent': 'a'},
            },
        })
        client.resume_conversation('chat')
        self.assertEqual(client.model, 'gpt-5-6-thinking')
        self.assertEqual(client.thinking_effort, 'max')
        self.assertEqual(client.thinking, 'extra-high')

    def test_explicit_model_on_resume_resets_to_its_default_effort(self):
        client = self.client()
        client.get_conversation = Mock(return_value={
            'current_node': 'b',
            'mapping': {
                'a': {'message': {'id': 'a', 'author': {'role': 'user'}}, 'parent': None},
                'b': {'message': {'id': 'b', 'author': {'role': 'assistant'},
                                  'metadata': {'model_slug': 'gpt-5-6-thinking',
                                               'thinking_effort': 'max'}},
                      'parent': 'a'},
            },
        })
        client.resume_conversation('chat', model='gpt-5-6')
        self.assertEqual(client.model, 'gpt-5-6')
        self.assertIsNone(client.thinking_effort)


if __name__ == '__main__':
    unittest.main()
