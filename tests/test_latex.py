"""LaTeX is drawn in the transcript and copied as its source."""

import time
import unittest

from rich.console import Console
from rich.text import Text

from gpty.aurora import Barred
from gpty.latex import LatexError, typeset
from gpty.mathdown import without_open_math
from gpty.rendering import TUI_THEME, tui_markdown
from gpty.workspace import LogMessage
from tests.test_copy_selection import apps, drag, fill

FRACTION = r"\[" "\n" r"x = \frac{a+b}{2}" "\n" r"\]"


def rendered(markup, width=70, overflow=True):
    console = Console(width=width, theme=TUI_THEME)
    lines = console.render_lines(tui_markdown(markup, overflow=overflow), pad=False)
    return "\n".join("".join(part.text for part in line).rstrip() for line in lines)


class TypesetTests(unittest.TestCase):
    def test_fraction_stacks_or_goes_inline(self):
        self.assertEqual(typeset(r"x = \frac{a}{bc}"),
                         ("     a  ", "x = ────", "     bc "))
        self.assertEqual(typeset(r"\frac{a+1}{b}", inline=True), ("(a + 1)/b",))

    def test_scripts_and_symbols(self):
        self.assertEqual(typeset(r"x_i^2 \in \mathbb{R}^{n+1}"), ("xᵢ² ∈ ℝⁿ⁺¹",))
        self.assertEqual(typeset(r"-x + y"), ("−x + y",))
        self.assertEqual(typeset(r"{n \choose k}", inline=True), ("C(n, k)",))

    def test_limits_go_above_and_below(self):
        self.assertEqual([row.strip() for row in typeset(r"\sum_{n=1}^{\infty} a_n")],
                         ["∞", "∑  aₙ", "n=1"])

    def test_matrix(self):
        self.assertEqual(typeset(r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}"),
                         ("⎡1  2⎤", "⎣3  4⎦"))

    def test_nonsense_raises_one_kind_of_error_and_quickly(self):
        sources = ["\\frac{a", "{", "}", "\\left(", "\\begin{x}\\end{x}", "\\begin{matrix}a",
                   "^", "x^", "\\", "&&&", "\\right)", "\\sqrt[", "{" * 3000, "\\frac" * 900,
                   "\\hat" * 900, "\\not" * 900, "\\substack{" * 300, "\\text{$" * 300,
                   "x^{" * 90, "\\mathrm{\\x" * 200, "\\begin{matrix}" * 100, "a\\over" * 300]
        started = time.monotonic()
        for source in sources:
            for inline in (False, True):
                try:
                    rows = typeset(source, inline)
                except LatexError:
                    continue
                self.assertTrue(rows)
        self.assertLess(time.monotonic() - started, 4)


class MarkdownTests(unittest.TestCase):
    def test_every_delimiter(self):
        for markup in (r"so \(x^2\) is", "so $x^2$ is", r"so \[x^2\] is", "so $$x^2$$ is"):
            self.assertEqual(rendered(markup), "so x² is")
        for markup in (FRACTION, "$$\nx = \\frac{a+b}{2}\n$$", "\\begin{align}x = \\frac{a+b}{2}\\end{align}"):
            self.assertIn("───", rendered(markup))

    def test_lines_that_look_like_markdown_stay_in_the_equation(self):
        out = rendered("text\n\\[\na\n= b\n- c\n+ d\n\\]\nmore")
        self.assertIn("a = b − c + d", out)
        self.assertIn("more", out)

    def test_money_shell_and_code_are_left_alone(self):
        for markup in ("it costs $5 and $6", "$5-$10 each", "echo $HOME/$USER", "set $A, $B"):
            self.assertEqual(rendered(markup), markup)
        self.assertIn(r"\(x^2\)", rendered(r"`\(x^2\)`"))
        self.assertIn("$$", rendered("```sh\necho $$\necho $$\n```"))

    def test_tables_lists_and_unreadable_source(self):
        self.assertIn("x²", rendered("|a|\n|-|\n|\\(x^2\\)|"))
        self.assertIn("───", rendered("1. one:\n\n   \\[\n   \\frac{a}{b}\n   \\]\n\n2. two"))
        self.assertIn(r"\frac{a", rendered("\\[\n\\frac{a\n\\]"))

    def test_too_wide_in_a_list_becomes_one_wrapped_line(self):
        wide = " + ".join(r"\frac{alpha}{beta}" for _ in range(12))
        out = rendered(f"- x\n\n  \\[\n  {wide}\n  \\]", width=50)
        self.assertEqual(out.count("alpha/beta"), 12)

    def test_unfinished_equations_are_held_back(self):
        self.assertEqual(without_open_math("a\n\\[\nx ="), "a\n")
        self.assertEqual(without_open_math("a\n$$\nx ="), "a\n")
        for whole in ("a\n" + FRACTION + "\nb", "```sh\necho $$\n$$\n", "price $5"):
            self.assertEqual(without_open_math(whole), whole)


class CopyTests(unittest.IsolatedAsyncioTestCase):
    async def put(self, pilot, text):
        log = await fill(pilot, 0)
        log.append(Barred(tui_markdown(text, overflow=True), "#ffffff"), Text(),
                   message=LogMessage(text))
        await pilot.pause()
        log.scroll_home(animate=False, immediate=True)
        await pilot.pause()
        return log

    def lit(self, log, y):
        accent = log.app.palette.variables["g-accent"]
        return "".join(part.text for part in log.render_line(y) if part.style
                       and part.style.bgcolor and part.style.bgcolor.name == accent)

    async def test_any_part_of_an_equation_takes_all_of_it(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                log = await self.put(pilot, FRACTION)
                await drag(pilot, (5, 1), (6, 1))
                self.assertEqual(log.marked_text, FRACTION)
                self.assertTrue(all(self.lit(log, y).strip() for y in range(3)))
                await pilot.press("ctrl+c")
                await pilot.pause()
                self.assertEqual(each.clipboard, FRACTION)

    async def test_mixed_prose_keeps_order_and_wording(self):
        for each in apps():
            async with each.run_test(size=(100, 36)) as pilot:
                text = f"see \\(x^2\\) and $y_1$ ok\n\n{FRACTION}\n\nthe end"
                log = await self.put(pilot, text)
                await drag(pilot, (3, 0), (40, len(log.lines) - 2))
                self.assertEqual(log.marked_text, text)

    async def test_a_wrapped_equation_is_copied_once(self):
        each = apps()[0]
        async with each.run_test(size=(100, 36)) as pilot:
            source = r"\(" + " + ".join(f"a_{{{n}}}" for n in range(40)) + r"\)"
            log = await self.put(pilot, f"so {source} holds")
            await drag(pilot, (3, 0), (90, len(log.lines) - 2))
            self.assertEqual(log.marked_text.count(source), 1)
            self.assertTrue(log.marked_text.endswith("holds"))


if __name__ == "__main__":
    unittest.main()
