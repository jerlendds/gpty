"""Ctrl+C empties the composer before it quits, and Undo brings the message back."""

import asyncio
import unittest

from gpty.chat_tui import ChatApp
from tests.test_app_ash_integration import app
from tests.test_chat_tui import OfflineClient, screen_text


def apps():
    return app(), ChatApp(OfflineClient())


class ClearDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_press_clears_and_second_quits(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                await pilot.press(*"hello", "ctrl+c")
                await pilot.pause()
                self.assertEqual(each.composer.text, "")
                self.assertTrue(each.is_running)
                self.assertIn("Undo", screen_text(each))
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertFalse(each.is_running)

    async def test_click_restores_and_the_next_press_clears_again(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                each.composer.text = "first\nsecond"
                await pilot.pause()
                await pilot.press("ctrl+c")
                await pilot.pause()
                button = each.query_one("#undo-clear")
                self.assertEqual(button.region.right, each.composer.region.right)
                self.assertEqual(button.region.y, each.composer.region.y)
                await pilot.click("#undo-clear")
                await pilot.pause()
                self.assertEqual(each.composer.text, "first\nsecond")
                self.assertIs(each.focused, each.composer)
                self.assertFalse(button.display)
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertTrue(each.is_running)
                self.assertEqual(each.composer.text, "")

    async def test_typing_hides_the_popup_but_the_key_still_restores(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                await pilot.press(*"old", "ctrl+c", "n")
                await pilot.pause()
                self.assertFalse(each.query_one("#undo-clear").display)
                await pilot.press("alt+u")
                await pilot.pause()
                self.assertEqual(each.composer.text, "old\nn")

    async def test_popup_does_not_move_the_layout(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                await pilot.pause()
                before = each.query_one("#event-log").region, each.query_one("#composer-wrap").region
                await pilot.press("x", "ctrl+c")
                await pilot.pause()
                self.assertEqual(before, (each.query_one("#event-log").region,
                                          each.query_one("#composer-wrap").region))

    async def test_pastes_come_back_too(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 36)) as pilot:
            await pilot.pause()
            harness_app._insert_paste("a pasted snippet")
            await pilot.pause()
            await pilot.press("ctrl+c", "alt+u")
            await pilot.pause()
            self.assertEqual([item.label for item in harness_app.draft_items()], ["Pasted text"])

    async def test_sending_discards_the_cleared_message(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 36)) as pilot:
            await pilot.press(*"old", "ctrl+c", *"new", "ctrl+s")
            await pilot.pause()
            await pilot.press("alt+u")
            self.assertNotIn("old", harness_app.composer.text)

    async def test_while_running_it_clears_then_cancels_then_quits(self):
        harness_app = app()
        async with harness_app.run_test(size=(100, 36)) as pilot:
            started = asyncio.Event()

            async def forever(*args, **kwargs):
                started.set()
                await asyncio.sleep(30)

            harness_app.harness.submit = forever
            harness_app.composer.text = "task"
            await pilot.press("ctrl+s")
            await asyncio.wait_for(started.wait(), 3)
            await pilot.press(*"draft", "ctrl+c")
            await pilot.pause()
            self.assertEqual(harness_app.composer.text, "")
            self.assertFalse(harness_app.harness._cancel_event.is_set())
            await pilot.press("ctrl+c")
            self.assertTrue(harness_app.harness._cancel_event.is_set())
            self.assertTrue(harness_app.is_running)
            await pilot.press("ctrl+c")
            await pilot.pause()
            self.assertFalse(harness_app.is_running)


if __name__ == "__main__":
    unittest.main()
