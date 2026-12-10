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
        self.assertEqual(s.session_id, "claude_code_sample")  # the file name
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


CURRENT = os.path.join(os.path.dirname(__file__), "fixtures", "claude_code_2026_12.jsonl")


class CurrentFormatTest(unittest.TestCase):
    """Claude Code 2.1.x (late 2026) record shapes; synthetic values."""

    @classmethod
    def setUpClass(cls):
        cls.session = claude_code.parse_file(CURRENT)

    def test_only_typed_prompts_survive(self):
        self.assertEqual(
            self.session.prompts,
            [
                "Build a CLI todo app",
                "Add due dates",
                "long pasted text\nuse this",
                "prompt from an older version with no origin field",
            ],
        )

    def test_custom_title_wins_over_ai_title(self):
        self.assertEqual(self.session.title, "Todo CLI")

    def test_ai_title_used_when_no_custom_title(self):
        s = claude_code.parse_lines(['{"type":"ai-title","aiTitle":"Auto"}'], fallback_id="x")
        self.assertEqual(s.title, "Auto")

    def test_tool_results_get_name_and_input_summary(self):
        results = [e for e in self.session.events if e.kind == TOOL_RESULT]
        self.assertEqual([r.tool_name for r in results], ["Bash", "Read", "Edit"])
        self.assertEqual(results[0].tool_input, "pytest -q")
        self.assertTrue(results[0].is_error)
        self.assertFalse(results[1].is_error)  # one event per tool_result block
        self.assertEqual(results[2].tool_input, "/Users/dev/proj/todo.py")
        self.assertTrue(results[2].is_error)

    def test_synthetic_model_is_ignored(self):
        self.assertEqual(self.session.models, ["claude-opus-5-5"])

    def test_most_frequent_cwd_wins(self):
        self.assertEqual(self.session.cwd, "/Users/dev/proj")

    def test_id_is_first_session_id_without_a_file_name(self):
        with open(CURRENT, encoding="utf-8") as f:
            self.assertEqual(claude_code.parse_lines(f.read().split("\n")).session_id, "s1")

    def test_id_is_filename_stem_when_file_has_several_ids(self):
        with open(CURRENT, encoding="utf-8") as f:
            lines = f.read().split("\n")
        self.assertEqual(claude_code.parse_lines(lines, fallback_id="s0-parent").session_id, "s0-parent")
        self.assertEqual(claude_code.parse_lines(lines, fallback_id="s1").session_id, "s1")

    def test_old_fixture_still_parses(self):
        s = claude_code.parse_file(FIXTURE)
        self.assertEqual(len(s.prompts), 3)


class ProjectNameTest(unittest.TestCase):
    def _name(self, cwd):
        from reforge.models import Session

        return Session(session_id="x", source="claude-code", cwd=cwd).project_name

    def test_claude_worktree_maps_to_repo(self):
        self.assertEqual(self._name("/Users/dev/Code/todo/.claude/worktrees/brave-otter-1a2b"), "todo")

    def test_worktrees_folder_maps_to_parent(self):
        self.assertEqual(self._name("/Users/dev/Code/todo/worktrees/feature-x"), "todo")

    def test_home_directory_is_not_the_username(self):
        self.assertEqual(self._name("/Users/alex"), "home")
        self.assertEqual(self._name("/home/alex/"), "home")

    def test_plain_project(self):
        self.assertEqual(self._name("/Users/dev/Code/todo"), "todo")
