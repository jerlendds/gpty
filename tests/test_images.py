"""TermVisage invocation, archive boundaries, and terminal restoration."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpty.images import render_style, saved_images, show_images


class ImageTests(unittest.TestCase):
    def test_native_protocol_selection(self):
        with patch.dict('os.environ', {'TERM_PROGRAM': 'vscode', 'TERM': 'xterm-256color'}, clear=True):
            self.assertEqual(render_style({}), ('iterm2', True))
            self.assertEqual(render_style({'style': 'block'}), ('block', False))
            self.assertEqual(render_style({'config': 'custom.json'}), (None, False))
        with patch.dict('os.environ', {'TERM': 'xterm-kitty'}, clear=True):
            self.assertEqual(render_style({}), ('kitty', False))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'test-image.png').write_bytes(b'fixture')
        self.client = SimpleNamespace(archive_path=self.root,
            archive_manifest=[{'status': 'saved', 'file': 'test-image.png'}],
            image_options={'style': 'block', 'config': str(self.root / 'config.json')})

    def test_pipes_do_not_launch_viewer(self):
        with patch('sys.stdout.isatty', return_value=False), patch('gpty.images.subprocess.run') as run:
            self.assertEqual(show_images(self.client), 0)
            run.assert_not_called()

    def test_cli_uses_local_files_and_configuration(self):
        with patch('sys.stdout.isatty', return_value=True), patch('gpty.images.subprocess.run') as run:
            run.return_value.returncode = 0
            self.assertEqual(show_images(self.client), 1)
        args = run.call_args.args[0]
        self.assertIn('--cli', args)
        self.assertIn('--no-anim', args)
        self.assertIn('--config', args)
        self.assertIn('block', args)
        self.assertEqual(args[-1], str(self.root / 'test-image.png'))
        self.assertEqual(run.call_args.kwargs['timeout'], 30)

    def test_failed_viewer_restores_curses(self):
        screen = Mock()
        with patch('sys.stdout.isatty', return_value=True), patch('sys.stdin.isatty', return_value=True), \
             patch('gpty.images.curses.def_prog_mode'), patch('gpty.images.curses.endwin'), \
             patch('gpty.images.curses.reset_prog_mode') as restore, patch('gpty.images.subprocess.run') as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(RuntimeError, 'status 1'):
                show_images(self.client, interactive=True, screen=screen)
            restore.assert_called_once()
            screen.refresh.assert_called_once()

    def test_manifest_cannot_escape_archive(self):
        self.client.archive_manifest.append({'status': 'saved', 'file': '../outside.png'})
        (self.root / 'escape-image.png').symlink_to('/tmp')
        self.assertEqual(saved_images(self.client), [self.root / 'test-image.png'])
