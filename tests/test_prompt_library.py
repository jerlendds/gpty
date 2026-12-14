"""Prompts can be added to the library, kept between runs, and removed."""

import tempfile
import unittest
from pathlib import Path

from gpty.harness.app import PromptEditor, PromptPalette, PromptRemoval, build_app
from gpty.harness.prompts import DEFAULT_PROMPTS, PromptLibrary, parse_tags

from .test_chat_tui import OfflineClient


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp()) / "prompts"

    def test_added_prompts_are_saved_and_load_again(self):
        library = PromptLibrary.load(self.directory)
        prompt = library.add("  Review a   diff ", "Look for bugs.\n", ("review",))
        self.assertEqual((prompt.id, prompt.title), ("review-a-diff", "Review a diff"))
        self.assertEqual(prompt.path.read_text(),
                         "---\ntitle: Review a diff\ntags: review\n---\nLook for bugs.\n")
        again = PromptLibrary.load(self.directory)
        self.assertEqual(again.get("review-a-diff"), prompt)
        self.assertIn(DEFAULT_PROMPTS[0].id, again.prompts)

    def test_same_title_does_not_overwrite(self):
        library = PromptLibrary.load(self.directory)
        first = library.add("Plan", "one")
        second = library.add("Plan", "two")
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.path.read_text().splitlines()[-1], "one")

    def test_needs_a_title_and_a_body(self):
        library = PromptLibrary.load(self.directory)
        for title, body in (("", "text"), ("Title", "  \n")):
            with self.assertRaises(ValueError):
                library.add(title, body)
        self.assertFalse(self.directory.exists())

    def test_remove_deletes_the_file_but_not_builtins(self):
        library = PromptLibrary.load(self.directory)
        prompt = library.add("Gone soon", "text")
        library.remove(prompt.id)
        self.assertFalse(prompt.path.exists())
        self.assertNotIn(prompt.id, PromptLibrary.load(self.directory).prompts)
        with self.assertRaises(ValueError):
            library.remove(DEFAULT_PROMPTS[0].id)

    def test_hand_written_files_load(self):
        self.directory.mkdir(parents=True)
        (self.directory / "bare-note.md").write_text("Just a body\n")
        (self.directory / "empty.md").write_text("---\ntitle: Nothing\n---\n")
        library = PromptLibrary.load(self.directory)
        self.assertEqual(library.get("bare-note").title, "bare note")
        self.assertNotIn("empty", library.prompts)

    def test_tags(self):
        self.assertEqual(parse_tags(" Review, code review ,,"), ("review", "code"))


class LibraryScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = build_app(client=OfflineClient(), ash_event_file="")
        self.app.prompts = PromptLibrary.load(Path(tempfile.mkdtemp()) / "prompts")

    async def test_add_from_the_draft_then_remove(self):
        app = self.app
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause(0.3)
            app.composer.text = "Review this diff carefully."
            await pilot.press("ctrl+p", "ctrl+n")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, PromptEditor)
            await pilot.press(*"Diff review", "enter", *"review")
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            palette = app.screen
            self.assertIsInstance(palette, PromptPalette)
            self.assertEqual(app.composer.text, "Review this diff carefully.")  # not sent
            saved = palette.current
            self.assertEqual((saved.title, saved.body, saved.tags),
                             ("Diff review", "Review this diff carefully.", ("review",)))
            self.assertTrue(saved.path.exists())

            await pilot.press("ctrl+d", "n")
            await pilot.pause(0.2)
            self.assertTrue(saved.path.exists())
            await pilot.press("ctrl+d")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, PromptRemoval)
            await pilot.press("y")
            await pilot.pause(0.2)
            self.assertIs(app.screen, palette)
            self.assertFalse(saved.path.exists())
            self.assertNotIn(saved.id, [prompt.id for prompt in palette.visible_prompts])

            await pilot.press("ctrl+d")  # the built-in one is left alone
            await pilot.pause(0.2)
            self.assertIs(app.screen, palette)
            self.assertEqual(len(palette.visible_prompts), len(DEFAULT_PROMPTS))

    async def test_an_empty_prompt_is_not_saved(self):
        app = self.app
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause(0.3)
            await pilot.press("ctrl+p", "ctrl+n")
            await pilot.pause(0.2)
            await pilot.press(*"No body", "ctrl+s")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, PromptEditor)
            self.assertEqual(len(app.prompts.prompts), len(DEFAULT_PROMPTS))

    async def test_buttons_on_a_phone(self):
        app = self.app
        async with app.run_test(size=(45, 40)) as pilot:
            await pilot.pause(0.3)
            await pilot.click("#library-button")
            await pilot.pause(0.3)
            await pilot.click("#prompt-new")
            await pilot.pause(0.3)
            editor = app.screen
            self.assertIsInstance(editor, PromptEditor)
            self.assertEqual(editor.query_one("#editor-dialog").region, editor.region)
            editor.query_one("#editor-title").value = "Phone"
            editor.query_one("#editor-body").text = "from a phone"
            await pilot.click("#editor-save")
            await pilot.pause(0.3)
            self.assertIsInstance(app.screen, PromptPalette)
            self.assertEqual(app.screen.current.title, "Phone")
            await pilot.click("#prompt-remove")
            await pilot.pause(0.3)
            await pilot.click("#removal-confirm")
            await pilot.pause(0.3)
            self.assertNotIn("phone", app.prompts.prompts)


if __name__ == "__main__":
    unittest.main()
