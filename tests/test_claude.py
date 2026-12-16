"""Tests for claude."""
import json
import unittest
from unittest import mock

from kvbot.claude import ask_claude
from tests.helpers import CFG


class AskClaudeTest(unittest.TestCase):
    def test_ask_claude_parses_cli_output(self):
        out = json.dumps({"is_error": False, "result": "{}", "structured_output": {"trend": "up"}})
        done = mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch("kvbot.claude.shutil.which", return_value="/bin/claude"), \
                mock.patch("kvbot.claude.subprocess.run", return_value=done) as run:
            self.assertEqual(ask_claude(CFG, "data", "sys", {}), {"trend": "up"})
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(run.call_args[1]["input"], "data")
        bad = mock.Mock(returncode=1, stdout=json.dumps({"is_error": True, "result": "Not logged in"}))
        with mock.patch("kvbot.claude.shutil.which", return_value="/bin/claude"), \
                mock.patch("kvbot.claude.subprocess.run", return_value=bad), self.assertRaises(RuntimeError):
            ask_claude(CFG, "data", "sys", {})
