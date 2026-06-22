import os
import tempfile
import unittest
from pathlib import Path

from reforge import distill as D
from reforge.models import ASSISTANT, PROMPT, TOOL_RESULT, TOOL_USE, Event, Session
from reforge.parsers import claude_code, codex

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class SpecFromClaudeFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = claude_code.parse_file(os.path.join(FIX, "claude_code_sample.jsonl"))
        cls.bundle = D.distill(cls.session)

    def test_spec_has_goal_and_all_requests_in_order(self):
        spec = self.bundle.spec_md
        self.assertIn("# Build spec", spec)
        self.assertIn("## Goal", spec)
        # Goal is the first prompt
        self.assertIn("Build a CLI todo app in Python", spec)
        # All three prompts appear, numbered in order
        self.assertLess(spec.index("Build a CLI todo app"), spec.index("Add due dates"))
        self.assertLess(spec.index("Add due dates"), spec.index("fix the syntax error"))

    def test_spec_records_provenance(self):
        spec = self.bundle.spec_md
        self.assertIn("claude-code", spec)
        self.assertIn("claude-opus-4-8", spec)

    def test_lessons_pair_error_with_following_prompt(self):
        lessons = self.bundle.lessons_md
        self.assertIn("Errors encountered (1)", lessons)
        self.assertIn("SyntaxError", lessons)
        # the fix hint is the user's next prompt
        self.assertIn("fix the syntax error", lessons)

    def test_slug_includes_project_and_id(self):
        self.assertEqual(self.bundle.slug, "todo-sess-123")


class LessonsFromCodexFixtureTest(unittest.TestCase):
    def test_codex_error_tool_name_and_text(self):
        session = codex.parse_file(os.path.join(FIX, "codex_sample.jsonl"))
        lessons = D.build_lessons_md(session)
        self.assertIn("`shell` failed", lessons)
        self.assertIn("Traceback", lessons)


class RedactionInOutputTest(unittest.TestCase):
    def _session_with_secrets(self):
        s = Session(session_id="leak-1", source="claude-code", cwd="/Users/secretuser/Code_Repos/app")
        s.add(Event(PROMPT, text="deploy using API_KEY=supersecret12345 from /Users/secretuser/app"))
        s.add(Event(TOOL_RESULT, text="failed: token sk-abcdEFGH1234567890XYZklmno invalid", is_error=True))
        return s

    def test_spec_is_redacted(self):
        spec = D.build_spec_md(self._session_with_secrets())
        self.assertNotIn("supersecret12345", spec)
        self.assertNotIn("/Users/secretuser", spec)

    def test_lessons_are_redacted(self):
        lessons = D.build_lessons_md(self._session_with_secrets())
        self.assertNotIn("sk-abcdEFGH1234567890XYZklmno", lessons)
        self.assertIn("[REDACTED]", lessons)


class NoErrorsTest(unittest.TestCase):
    def test_lessons_handles_clean_session(self):
        s = Session(session_id="clean-1", source="codex")
        s.add(Event(PROMPT, text="build a calculator"))
        lessons = D.build_lessons_md(s)
        self.assertIn("No tool errors", lessons)


class WriteBundleTest(unittest.TestCase):
    def test_writes_two_files(self):
        s = claude_code.parse_file(os.path.join(FIX, "claude_code_sample.jsonl"))
        bundle = D.distill(s)
        with tempfile.TemporaryDirectory() as tmp:
            dest = D.write_bundle(bundle, tmp)
            self.assertTrue(Path(dest, "spec.md").is_file())
            self.assertTrue(Path(dest, "lessons.md").is_file())
            self.assertTrue(Path(dest, "spec.md").read_text().startswith("# Build spec"))


if __name__ == "__main__":
    unittest.main()
