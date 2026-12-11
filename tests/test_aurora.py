"""The aurora look: branch colors, the idle sky, and the harness view tabs."""

import unittest

from textual.widgets import ListView

from gpty.aurora import AuroraSky, Palette
from gpty.harness.state import EventKind, HarnessState
from gpty.harness.views import graph
from tests.test_app_ash_integration import app
from tests.test_chat_tui import log_text, screen_text


class SkyTests(unittest.TestCase):
    def test_every_size_fills_the_pane_exactly(self):
        for width, height in ((1, 1), (12, 3), (48, 18), (120, 50)):
            strips = AuroraSky().render(width, height, 3.0, Palette(), ("hello",))
            self.assertEqual(len(strips), height)
            self.assertEqual({strip.cell_length for strip in strips}, {width})

    def test_opening_grows_from_one_row_into_the_resting_sky(self):
        def frame(intro):
            sky = AuroraSky()
            return [list(strip) for strip in
                    sky.render(80, 40, 3.0, Palette(), ("hello there",), intro)]

        def lit(rows):
            return [y for y, row in enumerate(rows) if len(row) > 1]

        self.assertEqual(lit(frame(0.0)), [])
        self.assertEqual(lit(frame(0.3)), [20])
        unfolding = lit(frame(0.6))
        self.assertGreater(len(unfolding), 3)
        self.assertLess(len(unfolding), len(lit(frame(1.2))))
        self.assertEqual(frame(AuroraSky.INTRO_SECONDS), frame(None))


class OpeningTests(unittest.IsolatedAsyncioTestCase):
    async def test_opening_plays_once_and_a_message_ends_it(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            log = harness_app.query_one("#event-log")
            self.assertIsNotNone(log._intro)
            harness_app._event_arrived(harness_app.harness.state.append(EventKind.USER, "hi"))
            await pilot.pause(0.2)
            self.assertIsNone(log._intro)

    async def test_reduced_motion_skips_the_opening(self):
        harness_app = app()
        harness_app.animation_level = "none"
        async with harness_app.run_test(size=(100, 40)):
            self.assertIsNone(harness_app.query_one("#event-log")._intro)


class GraphTests(unittest.TestCase):
    def test_graph_shows_every_branch_and_the_fork(self):
        state = HarnessState.empty()
        state.append(EventKind.USER, "contract\ntask", metadata={"prompt_offset": 8})
        state.fork("side")
        state.append(EventKind.MODEL, "answer")
        text = graph(state).plain
        self.assertIn("task", text)
        self.assertNotIn("contract", text)
        self.assertIn("├─╮", text)
        self.assertIn("side  you are here", text)


class HarnessLookTests(unittest.IsolatedAsyncioTestCase):
    async def test_fork_recolors_and_switching_back_restores(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            main = harness_app.palette
            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertNotEqual(harness_app.palette, main)
            view = harness_app.query_one("#branch-list", ListView)
            self.assertEqual(view.index, 1)
            view.focus()
            await pilot.press("up", "enter")
            await pilot.pause()
            self.assertEqual(harness_app.palette, main)

    async def test_views_switch_by_key_and_click_and_submit_returns_to_stream(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.press("f4")
            self.assertTrue(harness_app.query_one("#graph-view").display)
            self.assertFalse(harness_app.query_one("#event-log").display)
            await pilot.press("alt+3")
            await pilot.pause()
            self.assertIn("of the context budget", screen_text(harness_app))
            await pilot.click("#view-tabs", offset=(11, 0))
            self.assertTrue(harness_app.query_one("#graph-view").display)
            harness_app.composer.text = "a task"
            await pilot.press("ctrl+s")
            for _ in range(60):
                await pilot.pause()
                if not harness_app.busy:
                    break
            self.assertTrue(harness_app.query_one("#event-log").display)
            await pilot.pause()
            self.assertIn("a task", log_text(harness_app))

    async def test_events_arriving_behind_another_view_are_laid_out_when_shown(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.press("f4")
            await pilot.pause()
            harness_app._event_arrived(
                harness_app.harness.state.append(EventKind.MODEL, "arrived while hidden"))
            await pilot.pause()
            await pilot.press("alt+1")
            await pilot.pause()
            await pilot.pause()
            self.assertIn("arrived while hidden", log_text(harness_app))

    async def test_prompt_palette_opens(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 40)) as pilot:
            await pilot.press("ctrl+p")
            await pilot.pause()
            self.assertIn("PROMPT LIBRARY", screen_text(harness_app))


if __name__ == "__main__":
    unittest.main()
