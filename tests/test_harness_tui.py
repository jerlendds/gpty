"""Harness TUI: submitting, the event projection, and interrupt handling."""
import asyncio
import unittest
from pathlib import Path

from textual.widgets import Button, Label, RichLog, TextArea

from gpty.harness.state import EventKind
from gpty.harness.app import build_app
from gpty.harness.prompts import SYSTEM_PATH
from tests.test_app_ash_integration import FakeClient

WORKSPACE = Path(__file__).resolve().parent


class SlowModel:
    """Never answers within a test; stands in for a real inference call."""

    description = 'slow test model'

    async def infer(self, prompt):
        await asyncio.sleep(30)
        return '{"type":"text","content":"never"}'


def app():
    # A fake transport: no credentials, no network. SYSTEM.md supplies the
    # session contract the projection tests look for.
    return build_app(client=FakeClient(), workspace=WORKSPACE, system=SYSTEM_PATH,
                     ash_event_file='')


def label_text(harness_app, selector):
    return str(harness_app.query_one(selector, Label)._Static__content)


async def settle(pilot, app, limit=60):
    for _ in range(limit):
        await pilot.pause()
        if not app.busy:
            return
    raise AssertionError('run never finished')


class SubmitTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_submit_key_runs_the_task(self):
        # Terminals without the Kitty keyboard protocol deliver Ctrl+Enter as
        # plain Enter, so the alternates must work too.
        for key in ('ctrl+s', 'ctrl+enter', 'alt+enter', 'ctrl+j'):
            harness_app = app()
            async with harness_app.run_test() as pilot:
                composer = harness_app.query_one('#composer', TextArea)
                composer.text = f'task via {key}'
                await pilot.press(key)
                await settle(pilot, harness_app)

                users = [event for event in harness_app.harness.state.ancestry()
                         if event.kind is EventKind.USER]
                self.assertEqual(len(users), 1, key)
                self.assertTrue(users[0].content.endswith(f'task via {key}'), key)
                self.assertEqual(composer.text, '', key)

    async def test_enter_still_inserts_a_newline(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            composer = harness_app.query_one('#composer', TextArea)
            composer.text = 'first'
            composer.move_cursor(composer.document.end)
            await pilot.press('enter')
            await pilot.pause()
            self.assertIn('\n', composer.text)
            self.assertEqual(harness_app.harness.state.ancestry(), [])

    async def test_blank_submission_is_ignored(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            harness_app.query_one('#composer', TextArea).text = '   '
            await pilot.press('ctrl+s')
            await pilot.pause()
            self.assertEqual(harness_app.harness.state.ancestry(), [])

    async def test_submit_affordances_are_visible(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await pilot.pause()
            title = label_text(harness_app, '#composer-title')
            self.assertIn('COMPOSE', title)

            # A clickable control that no terminal key handling can hide.
            button = harness_app.query_one('#run-button', Button)
            self.assertIn('RUN', str(button.label))
            self.assertIn('ctrl+s', str(button.label))

            status = label_text(harness_app, '#status')
            self.assertIn('ctrl+s run', status)
            self.assertIn('quit', status)

            shown = {binding.key for (_, binding, _, _)
                     in harness_app.active_bindings.values() if binding.show}
            self.assertLessEqual({'ctrl+s', 'ctrl+c', 'ctrl+z'}, shown)


    async def test_run_button_submits(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            harness_app.query_one('#composer', TextArea).text = 'clicked task'
            # Let the first layout pass place the button before clicking it.
            await pilot.pause()
            await pilot.click('#run-button')
            await settle(pilot, harness_app)

            users = [event for event in harness_app.harness.state.ancestry()
                     if event.kind is EventKind.USER]
            self.assertEqual(len(users), 1)
            self.assertTrue(users[0].content.endswith('clicked task'))

    async def test_modified_enter_spellings_all_submit(self):
        # Terminals disagree on what Ctrl/Shift/Alt+Enter emit; each spelling
        # Textual might report has to reach submit.
        from textual import events

        for key in ('ctrl+enter', 'shift+enter', 'alt+enter', 'ctrl+\r', 'meta+enter'):
            harness_app = app()
            async with harness_app.run_test() as pilot:
                harness_app.query_one('#composer', TextArea).text = f'task {key}'
                await harness_app.on_key(events.Key(key, None))
                await settle(pilot, harness_app)

                users = [event for event in harness_app.harness.state.ancestry()
                         if event.kind is EventKind.USER]
                self.assertEqual(len(users), 1, key)

    async def test_bare_enter_is_left_to_the_editor(self):
        from textual import events

        harness_app = app()
        async with harness_app.run_test() as pilot:
            harness_app.query_one('#composer', TextArea).text = 'draft'
            await harness_app.on_key(events.Key('enter', '\r'))
            await pilot.pause()
            self.assertEqual(harness_app.harness.state.ancestry(), [])

    async def test_button_becomes_cancel_while_running(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            harness_app.harness.model = SlowModel()
            harness_app.query_one('#composer', TextArea).text = 'long task'
            await pilot.press('ctrl+s')
            for _ in range(20):
                await pilot.pause()
                if harness_app.busy:
                    break

            button = harness_app.query_one('#run-button', Button)
            self.assertIn('CANCEL', str(button.label))

            await pilot.click('#run-button')
            await pilot.pause()
            self.assertTrue(harness_app.harness._cancel_event.is_set())


class EventProjectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_log_shows_the_task_not_the_whole_contract(self):
        harness_app = app()
        async with harness_app.run_test(size=(110, 30)) as pilot:
            harness_app.query_one('#composer', TextArea).text = 'add a retry to the uploader'
            await pilot.press('ctrl+s')
            await settle(pilot, harness_app)

            log = harness_app.query_one('#event-log', RichLog)
            rendered = '\n'.join(
                ''.join(segment.text for segment in strip) for strip in log.lines)

            self.assertIn('add a retry to the uploader', rendered)
            self.assertIn('instructions', rendered)

            # The contract itself stays in state, out of the projection.
            first = harness_app.harness.state.ancestry()[0]
            contract = harness_app.harness.instructions
            self.assertIn(contract, first.content)
            opening = contract.splitlines()[0]
            self.assertNotIn(opening, rendered)


class InterruptTests(unittest.IsolatedAsyncioTestCase):
    async def busy_app(self, pilot, harness_app):
        harness_app.harness.model = SlowModel()
        harness_app.query_one('#composer', TextArea).text = 'long task'
        await pilot.press('ctrl+s')
        for _ in range(20):
            await pilot.pause()
            if harness_app.busy:
                return
        raise AssertionError('run never started')

    async def test_single_ctrl_c_does_not_quit(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertTrue(harness_app.is_running)
            self.assertTrue(harness_app._quit_armed)

    async def test_second_ctrl_c_quits(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await pilot.press('ctrl+c')
            await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertFalse(harness_app.is_running)

    async def test_ctrl_z_quits_immediately(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await pilot.press('ctrl+z')
            await pilot.pause()
            self.assertFalse(harness_app.is_running)

    async def test_ctrl_c_cancels_a_run_before_it_quits(self):
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await self.busy_app(pilot, harness_app)

            await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertTrue(harness_app.is_running, 'first press must not quit')
            self.assertTrue(harness_app.harness._cancel_event.is_set())

            await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertFalse(harness_app.is_running)

    async def test_quitting_mid_run_does_not_raise(self):
        # The submit task outlives the app; refreshing gone widgets would crash.
        harness_app = app()
        async with harness_app.run_test() as pilot:
            await self.busy_app(pilot, harness_app)
            await pilot.press('ctrl+c')
            await pilot.press('ctrl+c')
            await pilot.pause()

        harness_app.busy = False
        harness_app._event_arrived(harness_app.harness.state.ancestry()[0])
        self.assertFalse(harness_app._mounted)


if __name__ == '__main__':
    unittest.main()
