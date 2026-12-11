"""Terminal formatting without modifying raw API output or transcript contents."""
import contextlib
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from rich.style import Style

from src.main import main
from src.rendering import CursesStyles, draw_line, print_reply, transcript_lines


class TerminalBuffer(io.StringIO):
    def isatty(self):
        return True


class RenderingTests(unittest.TestCase):
    def test_cli_markdown_highlights_python(self):
        output = TerminalBuffer()
        with patch.dict(os.environ, {'TERM': 'xterm-256color'}), patch('sys.stdout', output):
            with patch.dict(os.environ) as env:
                env.pop('NO_COLOR', None)
                print_reply('**Example**\n\n```python\ndef hello():\n    return "hi"\n```')
        self.assertIn('\x1b[', output.getvalue())
        self.assertIn('hello', output.getvalue())
        self.assertNotIn('```', output.getvalue())

    def test_redirected_output_is_verbatim(self):
        source = '```python\nprint("hi")\n```'
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            print_reply(source)
        self.assertEqual(output.getvalue(), source + '\n')

    def test_curses_code_has_language_colors_and_indentation(self):
        lines = transcript_lines('Assistant: ```python\ndef hello():\n    return "hi"\n```', 60)
        rendered = '\n'.join(''.join(s.text for s in line) for line in lines)
        self.assertIn('    return', rendered)
        self.assertNotIn('```', rendered)
        colors = {str(s.style.color) for line in lines for s in line if s.style and s.style.color}
        self.assertGreater(len(colors), 1)

    def test_unknown_language_unclosed_fence_and_unicode_wrap(self):
        source = 'Assistant: ```not-a-real-language\n    世界 = ' + 'longvalue' * 10
        lines = transcript_lines(source, 20)
        self.assertTrue(all(sum(s.cell_length for s in line) <= 20 for line in lines))
        self.assertIn('世界', ''.join(s.text for line in lines for s in line))
        self.assertTrue(all('\x1b' not in s.text for line in lines for s in line))

    def test_monochrome_and_native_drawing(self):
        with patch('src.rendering.curses.has_colors', return_value=False):
            styles = CursesStyles()
        self.assertEqual(styles.attribute(Style(color='red')), 0)
        screen = Mock()
        for y, line in enumerate(transcript_lines('Assistant: ```json\n{"x": 1}\n```', 40)):
            draw_line(screen, y, line, styles)
        self.assertTrue(screen.addstr.called)
        self.assertTrue(all('\x1b' not in call.args[2] for call in screen.addstr.call_args_list))

    def test_read_terminal_markdown_and_json_override(self):
        history = {'mapping': {'node': {'message': {'author': {'role': 'assistant'},
                    'content': {'parts': ['```python\nprint("hi")\n```']}}}}}
        with patch('src.main.ChatGPTClient') as cls:
            cls.return_value.__enter__.return_value.get_conversation.return_value = history
            for flags in ([], ['--json']):
                output = TerminalBuffer()
                with patch('sys.stdout', output):
                    self.assertEqual(main(['read', 'chat', '--quiet', *flags]), 0)
                if flags:
                    self.assertEqual(json.loads(output.getvalue()), history)
                    self.assertNotIn('\x1b', output.getvalue())
                else:
                    self.assertIn('print', output.getvalue())
                    self.assertNotIn('```', output.getvalue())
