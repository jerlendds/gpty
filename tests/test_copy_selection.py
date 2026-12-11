"""Dragging over the transcript highlights text, and ctrl+c copies it."""

import unittest

from rich.text import Text

from gpty.aurora import Barred
from gpty.chat_tui import ChatApp
from gpty.workspace import LogMessage, TranscriptLog
from tests.test_app_ash_integration import app
from tests.test_chat_tui import OfflineClient


def apps():
    return app(), ChatApp(OfflineClient())


async def fill(pilot, count=1):
    log = pilot.app.query_one("#event-log", TranscriptLog)
    await pilot.pause()
    log.clear()
    await pilot.pause()
    for n in range(count):
        text = f"alpha {n} bravo\n\nワイド charlie"
        log.append(Barred(Text(text), "#ffffff"), Text(), message=LogMessage(text))
    await pilot.pause()
    log.scroll_home(animate=False, immediate=True)
    await pilot.pause()
    return log


async def drag(pilot, start, end, release="#event-log"):
    await pilot.mouse_down("#event-log", offset=start)
    await pilot.hover("#event-log", offset=end)
    await pilot.mouse_up(release, offset=end if release == "#event-log" else (0, 0))
    await pilot.pause()


class CopySelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_drag_then_ctrl_c_copies_and_keeps_the_draft(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                log = await fill(pilot)
                await pilot.press(*"hi")
                await drag(pilot, (9, 0), (12, 2))
                self.assertEqual(log.marked_text, "0 bravo\n\nワイド cha")
                self.assertIsNone(log.selected)
                self.assertIs(each.focused, each.composer)
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertEqual(each.clipboard, "0 bravo\n\nワイド cha")
                self.assertEqual(each.composer.text, "hi")
                self.assertEqual(log.marked_text, "")
                self.assertTrue(each.is_running)

    async def test_backwards_drag_is_the_same_and_the_bar_is_left_out(self):
        each = app()
        async with each.run_test(size=(100, 36)) as pilot:
            log = await fill(pilot)
            await drag(pilot, (40, 2), (0, 0))
            self.assertEqual(log.marked_text, "alpha 0 bravo\n\nワイド charlie")

    async def test_highlight_is_drawn(self):
        each = app()
        async with each.run_test(size=(100, 36)) as pilot:
            log = await fill(pilot)
            await drag(pilot, (3, 0), (7, 0))
            accent = each.palette.variables["g-accent"]
            lit = "".join(part.text for part in log.render_line(0) if part.style
                          and part.style.bgcolor and part.style.bgcolor.name == accent)
            self.assertEqual(lit, "alpha")
            self.assertEqual(log.render_line(0).cell_length, log.scrollable_content_region.width)

    async def test_click_still_selects_a_message_and_drops_the_highlight(self):
        each = app()
        async with each.run_test(size=(100, 36)) as pilot:
            log = await fill(pilot)
            await drag(pilot, (3, 0), (7, 0))
            await pilot.click("#event-log", offset=(5, 0))
            await pilot.pause()
            self.assertEqual((log.marked_text, log.selected), ("", 0))
            self.assertIs(each.focused, log)

    async def test_escape_and_typing_drop_the_highlight(self):
        for key in ("escape", "x"):
            each = app()
            async with each.run_test(size=(100, 36)) as pilot:
                log = await fill(pilot)
                await drag(pilot, (3, 0), (7, 0))
                await pilot.press(key)
                await pilot.pause()
                self.assertEqual(log.marked_text, "")

    async def test_dragging_past_the_edge_scrolls(self):
        each = app()
        async with each.run_test(size=(100, 36)) as pilot:
            log = await fill(pilot, 40)
            await pilot.mouse_down("#event-log", offset=(3, 0))
            await pilot.hover("#composer", offset=(5, 0))
            await pilot.pause(0.4)
            self.assertGreater(log.scroll_y, 0)
            await pilot.mouse_up("#composer", offset=(5, 0))
            await pilot.pause()
            stopped = log.scroll_y
            await pilot.pause(0.2)
            self.assertEqual(log.scroll_y, stopped)
            self.assertIsNone(each.mouse_captured)
            self.assertTrue(log.marked_text.startswith("alpha 0 bravo"))
            self.assertGreater(len(log.marked_text.splitlines()), log.size.height)

    async def test_panned_diagram_copies_what_is_under_the_pointer(self):
        each = app()
        async with each.run_test(size=(100, 36)) as pilot:
            log = await fill(pilot)
            wide = "".join(chr(0x21 + n % 90) for n in range(300))
            log.clear()
            log.append(Barred(Text(wide, no_wrap=True, overflow="ignore"), "#ffffff"), Text(),
                       message=LogMessage(wide))
            await pilot.pause()
            if not log.max_scroll_x:
                self.skipTest("line was cropped")
            log.action_pan(16)
            await pilot.pause()
            await drag(pilot, (10, 0), (14, 0))
            self.assertEqual(log.marked_text, log.render_line(0).text[10:15])


if __name__ == "__main__":
    unittest.main()
