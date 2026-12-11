"""Tool results start collapsed, and open into highlighted or pretty JSON."""

import json
import unittest

from textual import events

from gpty.chat_tui import ChatApp
from gpty.folding import Fold, pretty
from gpty.harness.state import EventKind
from gpty.workspace import TranscriptLog
from tests.test_app_ash_integration import app
from tests.test_chat_tui import OfflineClient

RESULT = json.dumps({"content": "# Title\n\n    code\nend", "ok": True, "n": 3}, indent=2)


def shown(log):
    return "\n".join(line.text.rstrip() for line in log.lines)


class PrettyTests(unittest.TestCase):
    def test_multi_line_strings_become_lines(self):
        self.assertEqual(pretty(json.loads(RESULT)).plain, (
            '{\n  "content": """\n    # Title\n\n        code\n    end\n  """,\n'
            '  "ok": true,\n  "n": 3\n}'))

    def test_everything_else_is_ordinary_json(self):
        value = {"a": [1, 2.5, None, {"b": []}], "c": {}, "d": "x\"y", "é": "[bold]"}
        self.assertEqual(json.loads(pretty(value).plain), value)
        self.assertEqual(pretty(value).plain,
                         json.dumps(value, indent=2, ensure_ascii=False))

    def test_output_that_is_not_json_has_no_button(self):
        for text in ("plain words", '{"a":', "[" * 100_000, "12"):
            fold = Fold("x", text, "#ffffff")
            fold.toggle_pretty()
            self.assertFalse(fold.open)
            fold.toggle()
            self.assertNotIn("pretty", fold.entries()[0].plain)


class FoldTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, pilot, *results):
        await pilot.pause()
        state = pilot.app.harness.state
        for kind, text in [(EventKind.USER, "before"),
                           *((EventKind.TOOL_RESULT, text) for text in results),
                           (EventKind.USER, "after")]:
            pilot.app._event_arrived(state.append(kind, text))
        await pilot.pause()
        log = pilot.app.query_one("#event-log", TranscriptLog)
        log.scroll_home(animate=False, immediate=True)
        await pilot.pause()
        return log

    async def click(self, pilot, log, words):
        for y, line in enumerate(log.lines):
            if words in line.text:
                await pilot.click("#event-log", offset=(
                    line.text.index(words) + 1, y - log.scroll_offset.y))
                await pilot.pause()
                return
        self.fail(f"no {words!r} in the transcript")

    async def test_chevron_opens_button_reformats_and_chevron_closes(self):
        each = app()
        async with each.run_test(size=(100, 40)) as pilot:
            log = await self.start(pilot, RESULT)
            closed = shown(log)
            self.assertIn("▸ ↳ RESULT", closed)
            self.assertNotIn("# Title", closed)
            self.assertNotIn("pretty print", closed)

            await self.click(pilot, log, "▸")
            self.assertIn(r"# Title\n\n", shown(log))
            # Highlighted: the keys and values are not all one color.
            line = next(line for line in log.lines if '"ok"' in line.text)
            self.assertGreater(len({part.style.color for part in line if part.style
                                    and part.text.strip()}), 2)

            await self.click(pilot, log, "pretty print")
            self.assertNotIn("\\n", shown(log))
            self.assertIn("▎         code", shown(log))
            await self.click(pilot, log, "raw JSON")
            self.assertIn(r"# Title\n\n", shown(log))
            await self.click(pilot, log, "▾")
            self.assertEqual(shown(log), closed)
            self.assertIs(each.focused, each.composer)

    async def test_the_messages_around_it_stay_selectable(self):
        each = app()
        async with each.run_test(size=(100, 40)) as pilot:
            log = await self.start(pilot, RESULT, RESULT)
            await self.click(pilot, log, "▸")
            await self.click(pilot, log, "▸")
            self.assertNotIn("▸", shown(log))
            spans, folds = list(log._spans), list(log._folds)
            log._reflow()
            self.assertEqual((log._spans, log._folds), (spans, folds))
            await self.click(pilot, log, "after")
            self.assertEqual(log.message.text, "after")

    async def test_keys(self):
        each = app()
        async with each.run_test(size=(100, 40)) as pilot:
            log = await self.start(pilot, RESULT)
            await pilot.press("up", "up", "space")
            self.assertIn(r"# Title\n\n", shown(log))
            self.assertEqual(log.message.text, RESULT)
            await pilot.press("p")
            self.assertNotIn("\\n", shown(log))
            await pilot.press("c")
            self.assertEqual(each.clipboard, RESULT)
            await pilot.press("space")
            self.assertIn("▸", shown(log))

    async def test_collapsing_while_scrolled_inside_returns_to_the_heading(self):
        each = app()
        async with each.run_test(size=(100, 30)) as pilot:
            long = json.dumps({"lines": list(range(200))}, indent=2)
            log = await self.start(pilot, long, *[RESULT] * 20)
            await self.click(pilot, log, "▸")
            log.scroll_to(y=100, animate=False, immediate=True)
            await pilot.pause()
            log._refold(0, "toggle")
            await pilot.pause()
            self.assertEqual(log.scroll_offset.y, log._folds[0][0])

    async def test_opens_while_a_reply_is_printing(self):
        each = app()
        async with each.run_test(size=(100, 40)) as pilot:
            from rich.text import Text
            log = await self.start(pilot, RESULT)
            log.stream(Text("still arriving"), Text(), done=False)
            await pilot.pause(0.2)
            await self.click(pilot, log, "▸")
            log.stream(Text("still arriving, now done"), Text(), done=True)
            await pilot.pause(1.5)
            self.assertEqual(shown(log).count("still arriving"), 1)
            self.assertEqual(shown(log).count("after"), 1)
            self.assertIn("# Title", shown(log))

    async def test_errors_show_while_collapsed(self):
        each = app()
        async with each.run_test(size=(100, 40)) as pilot:
            log = await self.start(pilot, '{"error": "PermissionError", "message": "no"}')
            self.assertIn("PermissionError: no", shown(log))

    async def test_on_a_phone_the_whole_line_is_the_control(self):
        each = app()
        async with each.run_test(size=(45, 50)) as pilot:
            log = await self.start(pilot, RESULT)
            row = log._folds[0][0]
            # Far left, far right, the blank row beneath, and a finger that rolls.
            for start, end in (((0, 0), (0, 0)), ((42, 0), (42, 0)), ((20, 1), (20, 1)),
                               ((30, 0), (32, 1)), ((8, 1), (7, 0))):
                with self.subTest(start=start):
                    points = [(x, row + y) for x, y in (start, end)]
                    await pilot.mouse_down("#event-log", offset=points[0])
                    await pilot.hover("#event-log", offset=points[1])
                    await pilot.mouse_up("#event-log", offset=points[1])
                    # The click a terminal's press and release amount to.
                    await pilot._post_mouse_events([events.Click], "#event-log",
                                                   offset=points[1], button=1)
                    await pilot.pause()
                    self.assertIn("# Title", shown(log))
                    self.assertEqual(log.marked_text, "")
                    await pilot.click("#event-log", offset=(40, row))
                    await pilot.pause()
                    self.assertNotIn("# Title", shown(log))
            # Opened, its button and text are still their own.
            await pilot.click("#event-log", offset=(40, row))
            await pilot.pause()
            await pilot.click("#event-log", offset=(10, row + 4))
            await pilot.pause()
            self.assertIn("# Title", shown(log))
            await self.click(pilot, log, "pretty print")
            self.assertNotIn("\\n", shown(log))

    async def test_a_real_drag_on_a_phone_still_selects(self):
        each = app()
        async with each.run_test(size=(45, 50)) as pilot:
            log = await self.start(pilot, RESULT)
            row = log._folds[0][0]
            await pilot.mouse_down("#event-log", offset=(3, row))
            await pilot.hover("#event-log", offset=(20, row))
            await pilot.mouse_up("#event-log", offset=(20, row))
            await pilot._post_mouse_events([events.Click], "#event-log", offset=(20, row), button=1)
            await pilot.pause()
            self.assertIn("RESULT", log.marked_text)
            self.assertNotIn("# Title", shown(log))

    async def test_resumed_chat_folds_its_tool_output(self):
        client = OfflineClient()
        client.resumed_messages = [
            {"author": {"role": "tool", "name": "web"}, "content": {"parts": [RESULT]}},
            {"author": {"role": "assistant"}, "content": {"parts": ["Answer"]}}]
        each = ChatApp(client)
        async with each.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            each._show_history()
            await pilot.pause()
            log = each.query_one("#event-log", TranscriptLog)
            self.assertIn("▸ ⌬ Tool · web", shown(log))
            self.assertIn("Answer", shown(log))
            await self.click(pilot, log, "▸")
            self.assertIn("# Title", shown(log))


if __name__ == "__main__":
    unittest.main()
