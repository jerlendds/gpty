"""Choosing the model and thinking level; no network."""
import threading
import unittest
from unittest.mock import Mock

from gpty.chat_tui import ChatApp
from gpty.chatgpt import PRO_MODEL, ChatGPTClient, ChatGPTError
from gpty.harness.app import build_app
from gpty.model_picker import ModelPicker
from gpty.models import KNOWN_MODELS, choices, family_title
from tests.test_generated_files import FakeClient
from tests.test_streaming import until

ACCOUNT = {'gpt-5-6': 'a', 'gpt-5-6-thinking': 'b', 'gpt-6': 'c', 'gpt-6-thinking': 'd',
           'gpt-6-pro': 'e', 'o3': 'o3 classic'}


class ModelClient(FakeClient):
    """Real model bookkeeping over a fake transport."""

    thinking = ChatGPTClient.thinking
    set_model = ChatGPTClient.set_model
    set_thinking = ChatGPTClient.set_thinking
    _select_thinking = ChatGPTClient._select_thinking

    def __init__(self, *replies):
        super().__init__(*replies)
        self.model, self.thinking_effort, self.thinking_family = 'gpt-5-6-thinking', 'standard', 'gpt-5-6'
        self.list_models = Mock(return_value=ACCOUNT)


class ChoiceTests(unittest.TestCase):
    def test_known_models_offer_the_whole_ladder_as_one_family(self):
        only, = choices(KNOWN_MODELS, 'gpt-5-6-thinking', 'gpt-5-6')
        self.assertEqual(only.levels, {
            'instant': ('gpt-5-6', None), 'medium': ('gpt-5-6-thinking', 'standard'),
            'high': ('gpt-5-6-thinking', 'extended'), 'extra-high': ('gpt-5-6-thinking', 'max'),
            'pro': (PRO_MODEL, 'standard')})

    def test_levels_without_a_model_behind_them_are_not_offered(self):
        found = {choice.family: choice for choice in choices(ACCOUNT, 'gpt-5-6', 'gpt-5-6')}
        self.assertEqual(list(found), ['gpt-5-6', 'gpt-6', 'o3'])
        self.assertEqual(found['o3'].levels['instant'], ('o3', None))
        self.assertNotIn('high', found['o3'].levels)
        self.assertEqual(choices({'o3': ''}, 'o3', 'o3')[0].nearest('high'), 'instant')

    def test_the_model_in_use_is_always_offered(self):
        found = choices({'o3': ''}, 'gpt-9-thinking', 'gpt-9')
        self.assertIn('gpt-9', [choice.family for choice in found])
        # Even Pro, whose slug does not name the family it was reached from.
        for family in ('gpt-5-6', 'gpt-6'):
            self.assertTrue(choices({}, PRO_MODEL, family))
        self.assertEqual(choices(KNOWN_MODELS, PRO_MODEL, 'gpt-5-6')[0].family, 'gpt-5-6')

    def test_titles(self):
        for slug, title in (('gpt-5-6', 'GPT-5.6'), ('gpt-6', 'GPT-6'), ('gpt-5-mini', 'GPT-5 mini'),
                            ('gpt-4o', 'GPT-4o'), ('o3', 'o3 classic'), ('x', 'x')):
            self.assertEqual(family_title(slug, ACCOUNT), title)

    def test_list_models_ignores_anything_malformed(self):
        client = object.__new__(ChatGPTClient)
        client._get = Mock(return_value={'models': [
            {'slug': 'gpt-6', 'title': 'Six'}, {'slug': "x')]", 'title': ''}, {}, 'junk']})
        self.assertEqual(client.list_models(), {'gpt-6': 'Six'})
        client._get.return_value = {}
        with self.assertRaises(ChatGPTError):
            client.list_models()


class PickerTests(unittest.IsolatedAsyncioTestCase):
    def app(self, client):
        return build_app(client=client, ash_event_file='')

    async def open(self, app, pilot):
        await pilot.press('ctrl+t')
        await pilot.pause()
        self.assertIsInstance(app.screen, ModelPicker)
        return app.screen

    async def test_arrows_choose_model_and_thinking(self):
        client = ModelClient()
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            button = app.query_one('#model-button')
            self.assertEqual(str(button.label), 'GPT-5.6 · Medium ▾')
            app.composer.text = 'draft'
            picker = await self.open(app, pilot)
            await until(lambda: len(picker.choices) == 3)
            await pilot.press('right', 'down', 'enter')
            await pilot.pause()
            self.assertEqual((client.model, client.thinking_effort, client.thinking_family),
                             ('gpt-6-thinking', 'extended', 'gpt-6'))
            self.assertEqual(str(button.label), 'GPT-6 · High ▾')
            self.assertEqual(app.composer.text, 'draft')
            # The list is fetched once, and the selection is where it was left.
            picker = await self.open(app, pilot)
            self.assertEqual((picker.choice.family, picker.level), ('gpt-6', 'high'))
            client.list_models.assert_called_once()

    async def test_pro_remembers_the_family_it_came_from(self):
        client = ModelClient()
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            await self.open(app, pilot)
            await pilot.press(*['right'] * 9, 'enter')
            await pilot.pause()
            self.assertEqual((client.model, client.thinking_family), (PRO_MODEL, 'gpt-5-6'))
            picker = await self.open(app, pilot)
            self.assertEqual((picker.choice.family, picker.level), ('gpt-5-6', 'pro'))
            await pilot.press(*['left'] * 9, 'enter')
            await pilot.pause()
            self.assertEqual((client.model, client.thinking_effort), ('gpt-5-6', None))

    async def test_wanted_level_survives_passing_a_model_without_it(self):
        client = ModelClient()
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            picker = await self.open(app, pilot)
            await until(lambda: len(picker.choices) == 3)
            await pilot.press('right', 'down', 'down')
            await pilot.pause()
            self.assertEqual((picker.choice.family, picker.choice.levels.get('high')), ('o3', None))
            await pilot.press('up', 'up')
            await pilot.pause()
            self.assertEqual(picker.level, 'high')

    async def test_escape_changes_nothing(self):
        client = ModelClient()
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            await self.open(app, pilot)
            await pilot.press('right', 'escape')
            await pilot.pause()
            self.assertNotIsInstance(app.screen, ModelPicker)
            self.assertEqual((client.model, client.thinking_effort), ('gpt-5-6-thinking', 'standard'))

    async def test_mouse(self):
        client = ModelClient()
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            await pilot.pause(0.3)  # laid out
            await pilot.click('#model-button')
            await pilot.pause()
            picker = app.screen
            await until(lambda: len(picker.choices) == 3)
            await pilot.click('#model-list', offset=(5, 1))
            await pilot.pause()
            self.assertIs(app.screen, picker)
            levels = picker.query_one('#thinking-levels')
            column = levels.render_line(0).text.index('Extra')
            await pilot.click('#thinking-levels', offset=(column + 1, 0))
            await pilot.pause()
            await pilot.click('#model-use')
            await pilot.pause()
            self.assertEqual((client.model, client.thinking_effort), ('gpt-6-thinking', 'max'))

    async def test_phone_by_touch_alone(self):
        class Client(ModelClient):
            big_paste_chars, resumed_messages, archive_path = 2000, (), None
        for size in ((82, 54), (45, 50), (45, 12), (36, 12)):
            for make in (self.app, ChatApp):
                with self.subTest(size=size, make=make):
                    client = Client()
                    app = make(client)
                    async with app.run_test(size=size) as pilot:
                        await pilot.pause(0.3)
                        top = app.query_one('#model-top')
                        self.assertEqual(top.region.y, 0)
                        self.assertIn('Medium', ''.join(s.text for s in top.render_line(0)))
                        self.assertEqual(app.query_one('#model-button').region.area, 0)
                        await pilot.click('#model-top')
                        await pilot.pause(0.3)
                        picker = app.screen
                        self.assertIsInstance(picker, ModelPicker)
                        for name in ('#thinking-levels', '#model-use', '#model-close'):
                            self.assertTrue(picker.region.contains_region(
                                picker.query_one(name).region), name)
                        # Anywhere along the row will do.
                        levels = picker.query_one('#thinking-levels')
                        self.assertEqual(levels.size.height, 5)
                        await pilot.click('#thinking-levels', offset=(levels.size.width - 2, 2))
                        await pilot.click('#model-use')
                        await pilot.pause()
                        self.assertEqual((client.model, client.thinking_effort),
                                         ('gpt-5-6-thinking', 'extended'))
                        self.assertIn('High', str(top.label))
                        await pilot.click('#model-top')
                        await pilot.pause(0.3)
                        await pilot.click('#thinking-levels', offset=(3, 0))
                        await pilot.click('#model-close')
                        await pilot.pause()
                        self.assertNotIsInstance(app.screen, ModelPicker)
                        self.assertEqual(client.thinking_effort, 'extended')

    async def test_fills_the_screen_on_any_phone(self):
        from unittest.mock import patch
        for size, program in (((45, 50), 'xterm'), ((36, 12), 'xterm'), ((120, 40), 'herdr-mobile')):
            with self.subTest(size=size), patch.dict('os.environ', {'TERM_PROGRAM': program}):
                app = self.app(ModelClient())
                async with app.run_test(size=size) as pilot:
                    await pilot.pause(0.3)
                    await pilot.press('ctrl+t')
                    await pilot.pause(0.3)
                    dialog = app.screen.query_one('#model-dialog').region
                    self.assertEqual(dialog, app.screen.region)
                    self.assertEqual(app.screen.query_one('#thinking-levels').size.height, 5)

    async def test_phone_keyboard_opening_behind_the_picker(self):
        app = self.app(ModelClient())
        async with app.run_test(size=(45, 50)) as pilot:
            await pilot.pause(0.3)
            await pilot.click('#model-top')
            await pilot.pause(0.3)
            await pilot.resize_terminal(45, 14)
            await pilot.pause(0.5)
            use = app.screen.query_one('#model-use').region
            self.assertEqual(use.y, 13)
            await pilot.resize_terminal(130, 40)
            await pilot.pause(0.5)
            self.assertEqual(app.screen.query_one('#model-dialog').region.width, 76)
            self.assertIn('Extra High', app.screen.query_one('#thinking-levels').render_line(0).text)

    async def test_known_models_still_work_when_the_list_cannot_load(self):
        client = ModelClient()
        client.list_models.side_effect = ChatGPTError('HTTP 500')
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            picker = await self.open(app, pilot)
            await until(lambda: 'HTTP 500' in str(picker.query_one('#model-note').render()))
            await pilot.press('right', 'enter')
            await pilot.pause()
            self.assertEqual(client.thinking_effort, 'extended')

    async def test_while_running_it_opens_without_touching_the_connection(self):
        client = ModelClient(('{"type":"done"}', []))
        gate = threading.Event()
        send = client.send
        client.send = lambda *a, **k: (gate.wait(10), send(*a, **k))[1]
        app = self.app(client)
        async with app.run_test(size=(110, 30)) as pilot:
            app.composer.text = 'go'
            await app.action_submit()
            await self.open(app, pilot)
            await pilot.pause(1.2)  # the status clock ticks behind the dialog
            gate.set()
            await until(lambda: not app.busy)
            client.list_models.assert_not_called()
            await pilot.press('right', 'enter')
            await pilot.pause()
            self.assertEqual(client.thinking_effort, 'extended')

    async def test_chat_command(self):
        class Client(ModelClient):
            big_paste_chars, resumed_messages, archive_path = 2000, (), None
        client = Client()
        app = ChatApp(client)
        async with app.run_test(size=(110, 30)) as pilot:
            app.composer.text = '/model'
            app._submit()
            await pilot.pause()
            self.assertIsInstance(app.screen, ModelPicker)
            await pilot.press('right', 'enter')
            await pilot.pause()
            self.assertEqual(client.thinking_effort, 'extended')
            self.assertEqual(str(app.query_one('#model-button').label), 'GPT-5.6 · High ▾')
            self.assertEqual(app.composer.text, '')

    async def test_chosen_model_is_what_gets_sent(self):
        client = object.__new__(ChatGPTClient)
        client.set_model('gpt-6-thinking', 'max')
        self.assertEqual((client.model, client.thinking), ('gpt-6-thinking', 'extra-high'))
        self.assertEqual(client.set_thinking('instant'), 'instant')
        self.assertEqual(client.model, 'gpt-6')
