"""Generated images: slow downloads, protocol handling, and TUI display; no network."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from gpty.archive import ConversationArchive
from gpty.chatgpt import ASSET_RETRY_DELAYS, ChatGPTClient, ChallengeRequired
from gpty.harness import ChatGPTModel, Harness
from gpty.harness.app import build_app
from gpty.harness.state import FILES_KEY, EventKind
from gpty.harness.tools import ToolRegistry

IMAGE = 'sediment://file_abc'
MESSAGES = [
    {'id': 'u', 'author': {'role': 'user'},
     'content': {'parts': [{'asset_pointer': 'sediment://file_mine'}]}},
    {'id': 'i', 'author': {'role': 'tool'},
     'content': {'parts': [{'asset_pointer': IMAGE}, 'https://example.com/cited.png']}},
]


class FakeClient:
    model = 'gpt-5-6-thinking'
    conversation_id = None

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def new(self):
        self.conversation_id = None

    def close(self):
        pass

    def send(self, message, conversation_id=None, **kwargs):
        self.sent.append(message)
        self.conversation_id = 'conv-1'
        text, self.files = self.replies.pop(0)
        return text

    def reply_files(self):
        return self.files


class DownloadRetryTests(unittest.TestCase):
    def save(self, resolve, delays=ASSET_RETRY_DELAYS, **kwargs):
        with tempfile.TemporaryDirectory() as root, patch('gpty.archive.time.sleep') as sleep:
            _, manifest = ConversationArchive(root).save(
                'm', 'c', {'messages': MESSAGES[1:]}, resolve=resolve,
                fetch=lambda *a, **k: 'x-image.png', retry_delays=delays, **kwargs)
        return {item['source']: item for item in manifest}[IMAGE], sleep

    def test_waits_for_an_image_that_is_not_ready(self):
        ready = {'download_url': 'https://example.com/x'}
        # First a transport error, then the API's 200 without a download URL.
        item, sleep = self.save(Mock(side_effect=[RuntimeError(), {'status': 'error'}, ready]))
        self.assertEqual((item['status'], item['file']), ('saved', 'x-image.png'))
        self.assertNotIn('error', item)
        self.assertEqual(sleep.call_count, 2)

    def test_gives_up_eventually_after_more_than_ten_seconds(self):
        item, sleep = self.save(Mock(side_effect=RuntimeError()))
        self.assertEqual(item['status'], 'failed')
        self.assertGreater(sum(call.args[0] for call in sleep.call_args_list), 10)

    def test_no_retry_for_history_reads_or_auth_failures(self):
        _, sleep = self.save(Mock(side_effect=RuntimeError()), delays=())
        sleep.assert_not_called()
        _, sleep = self.save(Mock(side_effect=ChallengeRequired()),
                             retryable=lambda exc: not isinstance(exc, ChallengeRequired))
        sleep.assert_not_called()


class ReplyFilesTests(unittest.TestCase):
    def test_lists_generated_files_but_not_uploads_or_cited_links(self):
        client = object.__new__(ChatGPTClient)
        client.last_reply = SimpleNamespace(messages=MESSAGES)
        client.archive_path = Path('/archive')
        client.archive_manifest = [{'source': IMAGE, 'status': 'saved', 'file': 'a.png'}]
        self.assertEqual(client.reply_files(), [{'source': IMAGE, 'path': '/archive/a.png'}])
        client.archive_manifest = [{'source': IMAGE, 'status': 'failed'}]
        self.assertEqual(client.reply_files(), [{'source': IMAGE, 'path': None}])


    def test_a_dead_sandbox_link_means_the_one_image_that_was_saved(self):
        dead = 'sandbox:/mnt/data/made_up.png'
        reply = {'id': 'a', 'author': {'role': 'assistant'}, 'content': {'parts': [f'[x]({dead})']}}
        sandbox = Mock(return_value={'status': 'error', 'error_code': 'file_not_found'})
        with tempfile.TemporaryDirectory() as root, patch('gpty.archive.time.sleep') as sleep:
            directory, manifest = ConversationArchive(root).save(
                'm', 'c', {'messages': [*MESSAGES[1:], reply]},
                resolve=lambda _: {'download_url': 'https://example.com/x'},
                resolve_sandbox=sandbox, fetch=lambda *a, **k: 'x-image.png',
                retry_delays=ASSET_RETRY_DELAYS)
        item = {item['source']: item for item in manifest}[dead]
        self.assertEqual(item['error'], 'no download URL: error: file_not_found')
        sleep.assert_not_called()

        client = object.__new__(ChatGPTClient)
        client.last_reply = SimpleNamespace(messages=[*MESSAGES, reply])
        client.archive_path, client.archive_manifest = directory, manifest
        files = client.reply_files()
        self.assertEqual(len(files), 2)
        self.assertEqual({file['path'] for file in files}, {str(directory / 'x-image.png')})


class HarnessFilesTests(unittest.IsolatedAsyncioTestCase):
    async def test_image_without_text_is_an_answer_and_is_not_asked_for_again(self):
        for raw in ('', 'Here it is', '{"type":"done"}'):
            client = FakeClient((raw, [{'source': IMAGE, 'path': '/a.png'}]))
            harness = Harness(ChatGPTModel(client), ToolRegistry())
            await harness.submit('draw')
            self.assertEqual(len(client.sent), 1)
            event = harness.state.ancestry()[-1]
            self.assertEqual(event.kind, EventKind.MODEL)
            self.assertEqual(event.metadata[FILES_KEY][0]['path'], '/a.png')

    async def test_empty_reply_without_a_file_is_still_an_error(self):
        client = FakeClient(('', []), ('{"type":"done"}', []))
        harness = Harness(ChatGPTModel(client), ToolRegistry())
        await harness.submit('hi')
        self.assertIn(EventKind.ERROR, [event.kind for event in harness.state.ancestry()])

    async def test_tui_shows_the_saved_file_and_previews_it(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'a.png'
            Image.new('RGB', (8, 8), 'red').save(path)
            link = 'sandbox:/mnt/data/logo.png'
            client = FakeClient(
                ('{"type":"text","content":"[Open](%s)"}' % link,
                 [{'source': link, 'path': str(path)}]),
                ('', [{'source': IMAGE, 'path': None}]))
            app = build_app(client=client, ash_event_file='')
            async with app.run_test(size=(140, 40)) as pilot:
                for prompt in ('draw', 'again'):
                    app.composer.text = prompt
                    await app.action_submit()
                    await app._run_task
                    await pilot.pause()
                log = app.query_one('#event-log')
                shown = '\n'.join(line.text for line in log.lines)
                self.assertNotIn('sandbox:', shown)
                self.assertIn(path.name, shown)
                self.assertIn('Could not download file_abc', shown)
                red = [segment for line in log.lines for segment in line
                       if segment.text == '▀' and segment.style.color.triplet == (255, 0, 0)]
                # An 8x8 image fills the row limit, two pixels to a cell.
                self.assertEqual(len(red), 48 * 24)
                self.assertEqual(app._archived_images, [path])
                self.assertIn('a.png', [item.label for item in app._draft_items])
                app._render_all_events()
                self.assertEqual(app._archived_images, [path])
