"""Marked print maps back to the Markdown it came from."""

import unittest

from rich.console import Console
from rich.text import Text

from gpty.aurora import Barred
from gpty.rendering import TUI_THEME, tui_markdown
from gpty.sourcemap import markdown_between
from gpty.workspace import LogMessage
from tests.test_copy_selection import apps, drag, fill

SOURCE = (
    "# Head\n\nSome **bold** and [link](http://x.io) `code`.\n\n> quoted\n\n"
    "- one\n- two\n\n1. first\n\n```py\nx = 1\ny = 2\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |"
)


def printed(source, width=60):
    console = Console(width=width, theme=TUI_THEME)
    lines = console.render_lines(tui_markdown(source, overflow=True), pad=False)
    return "".join(c for line in lines for segment in line for c in segment.text if not c.isspace())


class MarkdownBetweenTests(unittest.TestCase):
    def marked(self, part, line_start=False):
        text = printed(SOURCE)
        at = text.index(part)
        return markdown_between(text, SOURCE, at, at + len(part) - 1, line_start=line_start)

    def test_everything_is_the_source(self):
        text = printed(SOURCE)
        self.assertEqual(markdown_between(text, SOURCE, 0, len(text) - 1), SOURCE)

    def test_markup_at_the_edges_comes_along(self):
        self.assertEqual(self.marked("Head", line_start=True), "# Head")
        self.assertEqual(self.marked("bold"), "**bold**")
        self.assertEqual(self.marked("link(http://x.io)"), "[link](http://x.io)")
        self.assertEqual(self.marked("code"), "`code`")
        self.assertEqual(self.marked("quoted", line_start=True), "> quoted")
        self.assertEqual(self.marked("•one•two", line_start=True), "- one\n- two")
        self.assertEqual(self.marked("12", line_start=True), "| 1 | 2 |")

    def test_part_of_a_line_is_only_that_part(self):
        self.assertEqual(self.marked("one"), "one")
        self.assertEqual(self.marked("old"), "old")

    def test_whole_code_keeps_its_fences(self):
        self.assertEqual(self.marked("x=1y=2", line_start=True), "```py\nx = 1\ny = 2\n```")
        self.assertEqual(self.marked("x=1", line_start=True), "x = 1")


class CopyMarkdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_ctrl_c_copies_the_markdown_of_a_message(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                log = await fill(pilot)
                text = "## Plan\n\nKeep **this** and `that`.\n\n- first\n- second"
                log.clear()
                log.append(Barred(tui_markdown(text, overflow=True), "#ffffff"), Text(),
                           message=LogMessage(text))
                log.append(Barred(tui_markdown("*next*", overflow=True), "#ffffff"), Text(),
                           message=LogMessage("*next*"))
                await pilot.pause()
                rows = [line.text for line in log.lines]
                said = next(y for y, row in enumerate(rows) if "Keep" in row)
                await drag(pilot, (rows[said].index("this"), said), (60, said + 3))
                self.assertIn("this and that", log.marked_text)
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertEqual(each.clipboard, "**this** and `that`.\n\n- first\n- second")
                await drag(pilot, (0, 0), (60, len(log.lines) - 1))
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertEqual(each.clipboard, f"{text}\n\n*next*")


if __name__ == "__main__":
    unittest.main()
