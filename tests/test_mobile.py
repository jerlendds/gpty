"""Relayout when a small terminal, such as a phone over ssh, takes over."""

import asyncio
import unittest
from unittest.mock import patch

from textual.events import Resize
from textual.geometry import Size
from textual.widgets import TextArea

from gpty.chat_tui import ChatApp
from gpty.harness.app import build_app
from gpty.workspace import Unscrolled, WorkspaceApp

from .test_chat_tui import OfflineClient, screen_text


def apps():
    yield build_app(client=OfflineClient(), ash_event_file="")
    yield ChatApp(OfflineClient())


async def resize(pilot, width, height):
    await pilot.resize_terminal(width, height)
    await pilot.pause(WorkspaceApp.SETTLE_SECONDS + 0.1)
    await pilot.pause()


class MobileTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_resize_relayouts_and_keeps_the_draft(self):
        for app in apps():
            async with app.run_test(size=(199, 53)) as pilot:
                await pilot.pause()
                app.composer.text = "half a thought"
                sidebar, conversation = app.query_one("#sidebar"), app.query_one("#conversation")
                self.assertTrue(sidebar.display)
                for width, height in ((80, 53), (80, 28), (45, 60), (40, 22)):
                    with self.subTest(app=type(app).__name__, width=width):
                        await resize(pilot, width, height)
                        self.assertFalse(sidebar.display)
                        self.assertEqual(conversation.region.width, width)
                        for name in ("#side-toggle", "#new-chat", "#run-button", "#composer"):
                            region = app.query_one(name).region
                            self.assertGreater(region.width, 0, name)
                            self.assertTrue(app.screen.region.contains_region(region), (name, region))
                await resize(pilot, 199, 53)
                self.assertTrue(sidebar.display)
                self.assertTrue(conversation.display)
                self.assertEqual(app.composer.text, "half a thought")

    async def test_sidebar_opens_and_closes_by_touch(self):
        for app in apps():
            async with app.run_test(size=(45, 50)) as pilot:
                await pilot.pause()
                await pilot.click("#side-toggle")
                await pilot.pause()
                await pilot.pause(0.4)
                drawer = app.query_one("#sidebar").region
                self.assertEqual((drawer.x, drawer.y, drawer.height), (0, 0, 50))
                self.assertTrue(30 < drawer.width < 45)
                # The conversation is still there behind it, exactly as it was.
                self.assertEqual(app.query_one("#conversation").region.width, 45)
                self.assertIn("CLOSE", screen_text(app))
                column = screen_text(app).split("\n")[0].index("CLOSE")
                await pilot.click(offset=(column, 0))
                await pilot.pause(0.4)
                self.assertFalse(app.query_one("#sidebar").display)
                self.assertIsInstance(app.focused, TextArea)

    async def test_touching_beside_the_drawer_closes_it_and_nothing_else(self):
        for app in apps():
            async with app.run_test(size=(45, 50)) as pilot:
                await pilot.pause()
                await pilot.click("#side-toggle")
                await pilot.pause(0.4)
                with patch.object(type(app), "action_new_chat") as new_chat:
                    button = app.query_one("#run-button").region
                    app.composer.text = "keep me"
                    await pilot.click(offset=(button.right - 1, button.y))
                    await pilot.pause(0.4)
                new_chat.assert_not_called()
                self.assertFalse(app.drawer_open)
                self.assertFalse(app.query_one("#sidebar").display)
                self.assertEqual(app.composer.text, "keep me")
                self.assertIs(app.focused, app.composer)
                # And the next touch is an ordinary one.
                await pilot.click("#side-toggle")
                await pilot.pause()
                self.assertTrue(app.drawer_open)

    async def test_drawer_slides(self):
        for app in apps():
            async with app.run_test(size=(45, 50)) as pilot:
                await pilot.pause()
                sidebar, seen = app.query_one("#sidebar"), []
                app.action_show_side("history")
                # Sample until it lands, not for a fixed time: a busy test run
                # can stretch the slide past any fixed window.
                for _ in range(300):
                    await asyncio.sleep(0.01)
                    if sidebar.display:
                        seen.append(sidebar.region.x)
                        if seen[-1] == 0:
                            break
                self.assertEqual(seen, sorted(seen))
                self.assertGreater(len(set(seen)), 2)
                self.assertEqual(seen[-1], 0)

    async def test_widening_while_the_drawer_moves_leaves_a_column(self):
        for app in apps():
            async with app.run_test(size=(45, 50)) as pilot:
                await pilot.pause()
                for closing in (False, True):
                    await resize(pilot, 45, 50)
                    await pilot.press("ctrl+r")
                    if closing:
                        await pilot.pause(0.4)
                        await pilot.press("escape")
                    await resize(pilot, 160, 50)
                    await pilot.pause(0.4)
                    sidebar = app.query_one("#sidebar")
                    self.assertTrue(sidebar.display)
                    self.assertLessEqual(sidebar.region.right, 160)
                    self.assertGreater(sidebar.region.x, 100)

    async def test_shrinking_does_not_strand_focus_or_keep_an_open_sidebar(self):
        for app in apps():
            async with app.run_test(size=(199, 53)) as pilot:
                await pilot.press("ctrl+r")
                await pilot.pause()
                await resize(pilot, 60, 50)
                self.assertFalse(app.query_one("#sidebar").display)
                self.assertIs(app.focused, app.composer)
                await pilot.press("ctrl+r")
                await pilot.pause()
                self.assertTrue(app.query_one("#sidebar").display)
                await pilot.press("ctrl+r")
                await pilot.pause(0.4)
                self.assertFalse(app.query_one("#sidebar").display)
                self.assertIs(app.focused, app.composer)

    async def test_prompt_library_stacks(self):
        app = next(apps())
        async with app.run_test(size=(45, 50)) as pilot:
            await pilot.press("ctrl+p")
            await pilot.pause()
            listing = app.screen.query_one("#prompt-list").region
            preview = app.screen.query_one("#prompt-preview").region
            self.assertGreaterEqual(preview.y, listing.bottom)
            await resize(pilot, 160, 50)
            listing = app.screen.query_one("#prompt-list").region
            preview = app.screen.query_one("#prompt-preview").region
            self.assertGreaterEqual(preview.x, listing.right)

    async def test_ctrl_h_opens_the_drawer(self):
        for app in apps():
            async with app.run_test(size=(45, 40)) as pilot:
                await pilot.pause(0.3)
                app.composer.text = "keep"
                await pilot.press("ctrl+h")
                await pilot.pause(0.4)
                self.assertTrue(app.drawer_open)
                self.assertTrue(app.query_one("#sidebar").display)
                await pilot.press("ctrl+h")
                await pilot.pause(0.4)
                self.assertFalse(app.drawer_open)
                self.assertEqual(app.composer.text, "keep")
                await pilot.press("backspace")
                self.assertFalse(app.drawer_open)

    async def test_ctrl_h_toggles_the_wide_sidebar(self):
        for app in apps():
            async with app.run_test(size=(160, 40)) as pilot:
                await pilot.pause()
                sidebar = app.query_one("#sidebar")
                self.assertTrue(sidebar.display)
                await pilot.press("ctrl+h")
                await pilot.pause()
                self.assertTrue(app.query_one("#side-history").display)
                await pilot.press("ctrl+h")
                await pilot.pause()
                self.assertFalse(sidebar.display)
                self.assertIs(app.focused, app.composer)
                await pilot.press("ctrl+h")
                await pilot.pause()
                self.assertTrue(sidebar.display)
                self.assertTrue(app.query_one("#side-history").display)

    async def test_library_from_a_phone(self):
        app = next(apps())
        async with app.run_test(size=(45, 40)) as pilot:
            await pilot.pause(0.3)
            app.composer.text = "draft"
            await pilot.click("#library-button")
            await pilot.pause(0.3)
            screen = app.screen
            self.assertEqual(screen.query_one("#prompt-dialog").region, screen.region)
            # The keyboard stays down until the search is asked for.
            self.assertIsNot(screen.focused, screen.query_one("#prompt-search"))
            listing = screen.query_one("#prompt-list")
            first = screen.visible_prompts[-1]
            await pilot.click(listing.children[-1])
            await pilot.pause(0.2)
            self.assertIs(screen, app.screen)  # a tap reads, it does not insert
            self.assertIn(first.title, screen_text(app))
            await pilot.click("#prompt-insert")
            await pilot.pause(0.3)
            self.assertNotIsInstance(app.screen, type(screen))
            self.assertTrue(app.composer.text.startswith("draft\n"))
            self.assertIn(first.body[:20], app.composer.text)
            await pilot.click("#library-button")
            await pilot.pause(0.3)
            await pilot.click("#prompt-close")
            await pilot.pause(0.3)
            self.assertNotIsInstance(app.screen, type(screen))

    async def test_library_button_only_on_a_phone(self):
        app = next(apps())
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause(0.2)
            self.assertFalse(app.query_one("#library-button").display)

    async def test_phone_is_still_and_plain(self):
        for size, env in (((76, 33), "xterm"), ((45, 20), "xterm"), ((200, 120), "herdr-mobile")):
            with self.subTest(size=size), patch.dict("os.environ", {"TERM_PROGRAM": env}):
                app = next(apps())
                async with app.run_test(size=size) as pilot:
                    await asyncio.sleep(0.4)
                    log = app.query_one("#event-log")
                    with patch.object(log, "refresh", wraps=log.refresh) as refresh:
                        await asyncio.sleep(1.0)
                    # A few cells at a time, never the whole pane.
                    cells = [region.area for call in refresh.call_args_list for region in call.args]
                    self.assertTrue(all(call.args for call in refresh.call_args_list))
                    self.assertTrue(0 < sum(cells) <= 60, sum(cells))
                    self.assertNotIn("▀", screen_text(app))
                    self.assertIn("Describe a task", screen_text(app))
                    if size[0] < 100:
                        for name in ("#status", "#view-tabs", "#workspace-title", "#composer-rule"):
                            self.assertEqual(app.query_one(name).region.area, 0, name)
                        await resize(pilot, 199, 53)
                        await asyncio.sleep(0.4)
                        self.assertIn("▀", screen_text(app))

    async def test_typing_does_not_rebuild_the_attachment_panel(self):
        for app in apps():
            async with app.run_test(size=(76, 33)) as pilot:
                await pilot.pause(0.4)
                with patch.object(app, "_show_draft_preview") as preview:
                    await pilot.press(*"hello")
                    await pilot.pause()
                preview.assert_not_called()
                self.assertEqual(app.composer.text, "hello")

    async def test_keyboard_sliding_open_lays_out_only_where_it_stops(self):
        for app in apps():
            app.SETTLE_SECONDS = 0.6
            async with app.run_test(size=(82, 60)) as pilot:
                await pilot.pause(0.3)
                with patch.object(app.screen, "_screen_resized", wraps=app.screen._screen_resized) as laid_out:
                    for height in (50, 40, 28, 30):
                        await pilot.resize_terminal(82, height)
                    await pilot.pause(0.9)
                self.assertEqual({call.args[0].height for call in laid_out.call_args_list}, {30})

    async def test_late_resize_cannot_leave_the_wrong_height(self):
        app = next(apps())
        async with app.run_test(size=(82, 54)) as pilot:
            await pilot.pause(0.4)
            await pilot.resize_terminal(82, 38)
            late = app._settled_resize = Resize(Size(82, 54), Size(82, 54))
            app.post_message(late)
            await pilot.pause(0.6)
            self.assertEqual(app.size.height, 38)
            # And one that is never announced at all.
            app._driver._size = Size(82, 30)
            await pilot.pause(1.5)
            self.assertEqual(app.size.height, 30)

    async def test_the_phone_sky_costs_little_and_goes_when_there_is_talk(self):
        from textual.app import App
        for app in apps():
            sent = []
            display = App._display

            def counted(self, screen, renderable):
                if renderable is not None and hasattr(renderable, "render_segments"):
                    sent.append(len(renderable.render_segments(self.console).encode()))
                return display(self, screen, renderable)

            async with app.run_test(size=(45, 40)) as pilot:
                await pilot.pause(0.5)
                lit = {char for char, _ in app.query_one("#event-log")._night_shown.values()}
                self.assertTrue({"g", "p", "t", "y", "·"} <= lit)
                with patch.object(App, "_display", counted):
                    await asyncio.sleep(3)
                self.assertLess(sum(sent) / 3, 2000)
                self.assertLess(max(sent), 700)
                log = app.query_one("#event-log")
                from rich.text import Text
                log.append(Text("hello"))
                await pilot.pause()
                with patch.object(log, "refresh") as refresh:
                    await asyncio.sleep(0.6)
                refresh.assert_not_called()
                self.assertNotIn("g p t y", screen_text(app))

    async def test_a_still_phone_sky_when_animation_is_off(self):
        app = next(apps())
        app.animation_level = "none"
        async with app.run_test(size=(45, 40)) as pilot:
            await pilot.pause(0.5)
            self.assertIn("g p t y", screen_text(app))
            log = app.query_one("#event-log")
            with patch.object(log, "refresh") as refresh:
                await asyncio.sleep(0.6)
            refresh.assert_not_called()

    def test_partial_updates_send_only_their_cells(self):
        from rich.console import Console
        from rich.segment import Segment
        from textual._compositor import ChopsUpdate
        from textual.strip import Strip
        strip = Strip([Segment("ab"), Segment("界c"), Segment("defgh")])
        update = ChopsUpdate([{0: strip}], [(0, 3, 6)], [[10]])
        console = Console(color_system=None, force_terminal=True)
        # Columns 3..5 start inside the wide character, which goes whole.
        self.assertEqual(Unscrolled(update).render_segments(console), "\x1b[1;3H界cd")
        update = ChopsUpdate([{4: strip}], [(0, 0, 20)], [[14]])
        self.assertEqual(Unscrolled(update).render_segments(console), "\x1b[1;5Hab界cdefgh")

    async def test_frames_never_scroll_the_terminal(self):
        app = next(apps())
        async with app.run_test(size=(82, 38)) as pilot:
            await pilot.pause()
            update = app.screen._compositor.render_full_update()
            self.assertIn("\n", update.render_segments(app.console))
            self.assertNotIn("\n", Unscrolled(update).render_segments(app.console))


class LowTapTests(unittest.IsolatedAsyncioTestCase):
    """Herdr's phone app reports each tap one row below where the finger lands."""

    async def test_masthead_buttons_take_a_tap_one_row_low(self):
        for app in apps():
            async with app.run_test(size=(61, 28)) as pilot:
                await pilot.pause()
                for button in app.query("#masthead Button"):
                    if not button.display or not button.region.width:
                        continue
                    with self.subTest(app=type(app).__name__, button=button.id):
                        seen = []
                        with patch.object(type(button), "press", lambda self: seen.append(self.id)):
                            region = button.region
                            await pilot.click(offset=(region.x + 1, region.y + 1))
                            await pilot.pause()
                        self.assertEqual(seen, [button.id])
                        # The label is still on the row it was drawn on.
                        self.assertEqual(region.y, 0)

    async def test_model_picker_buttons_take_a_tap_one_row_low(self):
        app = next(apps())
        async with app.run_test(size=(61, 28)) as pilot:
            await pilot.pause()
            if app.model_client is None:
                self.skipTest("no model to choose")
            await pilot.press("ctrl+t")
            await pilot.pause()
            picker = app.screen
            for name in ("#model-close", "#model-use"):
                with self.subTest(button=name):
                    button = picker.query_one(name)
                    seen = []
                    with patch.object(type(button), "press", lambda self: seen.append(self.id)):
                        region = button.region
                        await pilot.click(offset=(region.x + 1, region.y + 1))
                        await pilot.pause()
                    self.assertEqual(seen, [button.id])
                    self.assertLess(region.bottom, 28 + 1)

    async def test_a_tap_reported_a_screen_width_right_reaches_the_model_button(self):
        # As logged from herdr's phone app: 61 columns, taps at x=104-118 on row 1.
        from textual import events
        from gpty.model_picker import ModelPicker
        for x in (104, 112, 118):
            app = next(apps())
            async with app.run_test(size=(61, 28)) as pilot:
                await pilot.pause()
                if app.model_client is None:
                    self.skipTest("no model to choose")
                with self.subTest(x=x):
                    for kind in (events.MouseDown, events.MouseUp):
                        app.post_message(kind(None, x=x, y=1, delta_x=0, delta_y=0, button=1,
                                              shift=False, meta=False, ctrl=False,
                                              screen_x=x, screen_y=1))
                        await pilot.pause()
                    await pilot.pause(0.3)
                    self.assertIsInstance(app.screen, ModelPicker)
