"""The shell tool must never touch the TUI's terminal, and must always return.

A child that inherited the TUI's stdin blocked on interactive prompts (npx's
"Ok to proceed?") and read the TUI's input bytes, so mouse-report escape
sequences leaked into the composer and the tool result never came back.
"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpty.harness import tools
from gpty.harness.tools import default_tools


def run_shell(root: Path, command: str):
    registry = default_tools(root)
    return asyncio.run(registry.execute("shell", {"command": command}))


class ShellToolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_string_runs_in_a_shell(self):
        (self.root / "a.txt").write_text("one\ntwo\nthree\n")
        result = run_shell(self.root, "grep -n o a.txt | head -1; echo $((1 + 1)) && echo ok")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"], "1:one\n2\nok\n")

    def test_list_is_exact_argv_without_a_shell(self):
        result = run_shell(self.root, ["printf", "%s|", "a b", "$HOME", "x;y"])
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"], "a b|$HOME|x;y|")

    def test_list_may_invoke_a_shell_itself(self):
        result = run_shell(self.root, ["sh", "-lc", "echo hi | tr a-z A-Z"])
        self.assertEqual(result["stdout"], "HI\n")

    def test_bad_command_shapes_are_reported(self):
        for command in (None, 5, ["ls", 1], [], "", "   "):
            result = run_shell(self.root, command)
            self.assertIn("error", result, command)

    def test_shell_syntax_errors_come_back_as_output(self):
        result = run_shell(self.root, "echo 'unclosed")
        self.assertNotEqual(result["exit_code"], 0)
        self.assertTrue(result["stderr"])

    def test_stdin_is_empty_so_reads_return_immediately(self):
        result = run_shell(self.root, "sh -c 'cat; echo done'")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"], "done\n")

    def test_child_has_no_controlling_terminal(self):
        result = run_shell(self.root, "sh -c 'true </dev/tty && echo has-tty || echo no-tty'")
        self.assertEqual(result["stdout"].strip(), "no-tty")

    def test_hung_command_is_killed_with_its_children(self):
        with patch.object(tools, "SHELL_TIMEOUT_SECONDS", 0.5):
            result = run_shell(self.root, "sh -c 'sleep 30 & sleep 30'")
        self.assertEqual(result["error"], "timeout")
        self.assertNotEqual(result["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
