"""The model and thinking level chosen last come back on the next run."""

import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from gpty import config
from gpty.chatgpt import ChatGPTClient
from gpty.harness.app import build_app
from gpty.model_picker import ModelPicker

from .test_model_picker import ModelClient


class Client:
    def __init__(self, model="gpt-5-6-thinking", effort="standard", family="gpt-5-6"):
        self.model, self.thinking_effort, self.thinking_family = model, effort, family

    set_model = ChatGPTClient.set_model


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "nested" / "config.toml"
        patcher = patch.dict(os.environ, {"GPTY_CONFIG": str(self.path)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nothing_saved_changes_nothing(self):
        client = Client()
        self.assertIsNone(config.saved_model())
        self.assertFalse(config.apply_saved_model(client))
        self.assertEqual(client.model, "gpt-5-6-thinking")

    def test_round_trip(self):
        config.save_model(Client("gpt-6-thinking", "max", "gpt-6"))
        self.assertEqual(tomllib.loads(self.path.read_text())["model"],
                         {"slug": "gpt-6-thinking", "effort": "max", "family": "gpt-6"})
        client = Client()
        self.assertTrue(config.apply_saved_model(client))
        self.assertEqual((client.model, client.thinking_effort, client.thinking_family),
                         ("gpt-6-thinking", "max", "gpt-6"))

    def test_instant_models_keep_no_effort(self):
        config.save_model(Client("gpt-6", None, "gpt-6"))
        self.assertNotIn("effort", tomllib.loads(self.path.read_text())["model"])
        client = Client()
        config.apply_saved_model(client)
        self.assertEqual((client.model, client.thinking_effort), ("gpt-6", None))

    def test_other_settings_survive(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text('theme = "ayu"\n[extra]\nnames = ["a", "b"]\n'
                             '[[hooks]]\nrun = "x"\n[model]\nslug = "old"\n')
        config.save_model(Client())
        saved = tomllib.loads(self.path.read_text())
        self.assertEqual(saved["theme"], "ayu")
        self.assertEqual(saved["extra"], {"names": ["a", "b"]})
        self.assertEqual(saved["hooks"], [{"run": "x"}])
        self.assertEqual(saved["model"]["slug"], "gpt-5-6-thinking")

    def test_a_broken_file_is_ignored(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("model = [not toml")
        self.assertIsNone(config.saved_model())
        self.path.write_text("[model]\nslug = 3\n")
        self.assertIsNone(config.saved_model())


class PickerSavesTests(unittest.IsolatedAsyncioTestCase):
    async def test_using_a_model_saves_it(self):
        path = Path(tempfile.mkdtemp()) / "config.toml"
        with patch.dict(os.environ, {"GPTY_CONFIG": str(path)}):
            client = ModelClient()
            app = build_app(client=client, ash_event_file="")
            async with app.run_test(size=(110, 30)) as pilot:
                await pilot.pause(0.3)
                await pilot.press("ctrl+t")
                await pilot.pause()
                self.assertIsInstance(app.screen, ModelPicker)
                await pilot.press("right")
                await pilot.press("enter")
                await pilot.pause()
            saved = config.saved_model()
            self.assertEqual(saved, (client.model, client.thinking_effort, client.thinking_family))
            self.assertNotEqual(client.thinking_effort, "standard")
            # And the next client starts there.
            fresh = Client()
            config.apply_saved_model(fresh)
            self.assertEqual(fresh.thinking_effort, client.thinking_effort)


class StartupTests(unittest.TestCase):
    """The harness backend starts on the saved model unless told otherwise."""

    def build(self, **kwargs):
        from gpty.harness.chatgpt_model import load_chatgpt_model

        class Built(Client):
            def __init__(self, credentials, *, model, thinking=None, **_):
                super().__init__(model, "standard", "gpt-5-6")
                if thinking:
                    self.set_thinking(thinking)

            def set_thinking(self, level):
                self.thinking_effort = f"level:{level}"

        with patch("gpty.chatgpt.ChatGPTClient", Built), \
                patch("gpty.main.credentials_path", return_value="unused"):
            return load_chatgpt_model(**kwargs).client

    def setUp(self):
        path = Path(tempfile.mkdtemp()) / "config.toml"
        patcher = patch.dict(os.environ, {"GPTY_CONFIG": str(path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        config.save_model(Client("gpt-6-thinking", "max", "gpt-6"))

    def test_saved_model_is_active(self):
        client = self.build()
        self.assertEqual((client.model, client.thinking_effort), ("gpt-6-thinking", "max"))

    def test_flags_win(self):
        self.assertEqual(self.build(model="o3").model, "o3")
        client = self.build(thinking="high")
        self.assertEqual((client.model, client.thinking_effort), ("gpt-6-thinking", "level:high"))


if __name__ == "__main__":
    unittest.main()
