import os
import unittest

from reforge.models import PROMPT, TOOL_RESULT, TOOL_USE
from reforge.parsers import claude_code

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "claude_code_sample.jsonl")


class ClaudeCodeParserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = claude_code.parse_file(FIXTURE)

    def test_source_and_metadata(self):
        s = self.session
        self.assertEqual(s.source, "claude-code")
        self.assertEqual(s.session_id, "sess-123")
        self.assertEqual(s.cwd, "/Users/dev/Code_Repos/todo")
        self.assertEqual(s.project_name, "todo")
        self.assertEqual(s.git_branch, "main")
        self.assertEqual(s.title, "CLI todo app")
        self.assertEqual(s.models, ["claude-opus-4-8"])

    def test_prompts_in_order_excluding_plumbing(self):
        # The /model slash command and the local-command caveat must be excluded.
        self.assertEqual(
            self.session.prompts,
            ["Build a CLI todo app in Python", "Add due dates to tasks", "fix the syntax error"],
        )

    def test_tool_use_captured(self):
        names = [e.tool_name for e in self.session.events if e.kind == TOOL_USE]
        self.assertEqual(names, ["Bash", "Edit"])

    def test_tool_errors(self):
        errs = self.session.tool_errors()
        self.assertEqual(len(errs), 1)
        self.assertIn("SyntaxError", errs[0].text)

    def test_success_tool_result_not_flagged_error(self):
        results = [e for e in self.session.events if e.kind == TOOL_RESULT]
        self.assertEqual(len(results), 2)
        self.assertFalse(results[0].is_error)
        self.assertTrue(results[1].is_error)

    def test_timestamps(self):
        self.assertEqual(self.session.started_at, "2026-01-01T10:00:00.000Z")
        self.assertEqual(self.session.ended_at, "2026-01-01T10:02:02.000Z")

    def test_event_order_is_preserved(self):
        kinds = [e.kind for e in self.session.events]
        self.assertEqual(
            kinds,
            [PROMPT, "assistant", TOOL_USE, TOOL_RESULT, PROMPT, TOOL_USE, TOOL_RESULT, PROMPT],
        )

    def test_malformed_lines_are_skipped(self):
        s = claude_code.parse_lines(
            ['not json', '', '{"type":"user","message":{"role":"user","content":"hi"}}'],
            fallback_id="x",
        )
        self.assertEqual(s.prompts, ["hi"])


if __name__ == "__main__":
    unittest.main()
