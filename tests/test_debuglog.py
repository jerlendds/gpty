"""The opt-in trace records taps and what came of them, and nothing typed."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpty import debuglog
from tests.test_model_picker import ModelClient
from gpty.harness.app import build_app


class DebugLogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        debuglog._checked, debuglog._path = False, None
        self.addCleanup(setattr, debuglog, "_checked", False)
        self.addCleanup(setattr, debuglog, "_path", None)

    async def test_off_unless_asked(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GPTY_DEBUG", None)
            self.assertFalse(debuglog.enabled())

    async def test_records_a_tap_on_the_model_button_but_not_the_draft(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "trace.log"
            with patch.dict(os.environ, {"GPTY_DEBUG": str(path)}):
                app = build_app(client=ModelClient(), ash_event_file="")
                async with app.run_test(size=(45, 40)) as pilot:
                    await pilot.pause(0.3)
                    await pilot.press(*"secret words")
                    await pilot.click("#model-top")
                    await pilot.pause(0.3)
            trace = path.read_text()
            for line in ("start ", "MouseDown ", "MouseUp ", "press button='Button#model-top'", "under='Button#model-top'",
                         "choose_model ", "picker open phone=True"):
                self.assertIn(line, trace)
            self.assertNotIn("secret", trace)


if __name__ == "__main__":
    unittest.main()
