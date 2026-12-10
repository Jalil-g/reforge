import os
import re
import tempfile
import unittest
from pathlib import Path

from reforge import distill as D
from reforge.models import ASSISTANT, PROMPT, TOOL_RESULT, Event, Session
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
        self.assertIn("## First request", spec)
        # The first request is prompt 1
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
        self.assertEqual(self.bundle.slug, "todo-claude_c-sample")

    def test_uuid_slugs_include_random_tail(self):
        # Codex UUIDv7 ids started in the same millisecond share their first 12 digits.
        a = Session(session_id="01a2526b-a062-76e2-8e5b-42ff53448a43", source="codex", cwd="/x/app")
        b = Session(session_id="01a2526b-a062-76e2-9c1d-0e2f61b07c19", source="codex", cwd="/x/app")
        self.assertEqual(D._slug(a), "app-01a2526b-448a43")
        self.assertNotEqual(D._slug(a), D._slug(b))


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


class LongPromptTest(unittest.TestCase):
    def _long_prompt(self):
        body = "\n".join(f"- requirement {i}: keep the layout readable" for i in range(60))
        code = "```python\ndef main():\n    return 42\n```"
        text = "Rewrite the importer.\n\n" + body + "\n\n" + code + "\n\nThanks."
        self.assertGreater(len(text), 2500)
        return text

    def test_full_multiline_prompt_with_code_block_survives(self):
        text = self._long_prompt()
        s = Session(session_id="long-1", source="claude-code")
        s.add(Event(PROMPT, text=text))
        spec = D.build_spec_md(s)
        self.assertIn(text, spec)  # every character and line break
        # The prompt's own fence cannot close ours: ours is longer.
        self.assertIn("````text\n" + text + "\n````", spec)
        for heading in ("# Build spec", "## First request", "## Requests, in order (1)", "### 1.",
                        "## Provenance"):
            self.assertIn(heading, spec)
        self.assertNotIn("truncated", spec)

    def test_prompt_over_cap_is_truncated_with_marker(self):
        s = Session(session_id="long-2", source="claude-code")
        s.add(Event(PROMPT, text="x" * 9000))
        spec = D.build_spec_md(s)
        self.assertIn("[... truncated, 1000 more characters]", spec)
        self.assertEqual(max(len(m) for m in re.findall(r"x+", spec)), 8000)

    def test_zero_means_unlimited(self):
        s = Session(session_id="long-3", source="claude-code")
        s.add(Event(PROMPT, text="y" * 9000))
        self.assertIn("y" * 9000, D.build_spec_md(s, max_prompt_chars=0))

    def test_provenance_has_dates_and_prompt_count(self):
        s = Session(session_id="d-1", source="codex", started_at="2026-12-01T09:00:00Z",
                    ended_at="2026-12-03T10:00:00Z")
        s.add(Event(PROMPT, text="a"))
        s.add(Event(PROMPT, text="b"))
        self.assertIn("- Dates: 2026-12-01 to 2026-12-03 · 2 prompt(s)", D.build_spec_md(s))


class LessonQualityTest(unittest.TestCase):
    def test_current_claude_fixture_names_tool_and_command(self):
        s = claude_code.parse_file(os.path.join(FIX, "claude_code_2026_12.jsonl"))
        lessons = D.build_lessons_md(s)
        self.assertIn("**`Bash` failed**: `pytest -q` — Exit code 1", lessons)
        # "String to replace not found" is a harness precondition, not a lesson.
        self.assertIn("Errors encountered (1)", lessons)
        self.assertIn("1 failed tool call(s) not listed", lessons)

    def test_current_codex_fixture_names_command(self):
        s = codex.parse_file(os.path.join(FIX, "codex_2026_12.jsonl"))
        lessons = D.build_lessons_md(s)
        self.assertIn("**`shell` failed**: `python scrape.py` — Exit code 1", lessons)
        self.assertIn("**`github.get_repo` failed**", lessons)
        self.assertNotIn("`tool` failed", lessons)

    def test_declined_tool_call_is_not_a_lesson(self):
        s = Session(session_id="d", source="claude-code")
        s.add(Event(TOOL_RESULT, tool_name="Bash", tool_input="rm -rf build", is_error=True,
                    text="The user doesn't want to proceed with this tool use. The tool use was rejected."))
        lessons = D.build_lessons_md(s)
        self.assertIn("No tool errors", lessons)
        self.assertNotIn("rm -rf build", lessons)
        self.assertIn("1 failed tool call(s) not listed", lessons)

    def test_identical_consecutive_failures_collapse(self):
        s = Session(session_id="r", source="codex")
        for _ in range(3):
            s.add(Event(TOOL_RESULT, tool_name="shell", tool_input="npm test", is_error=True,
                        text="Exit code 1\nnpm ERR! missing script: test"))
        s.add(Event(TOOL_RESULT, tool_name="shell", tool_input="npm run build", is_error=True,
                    text="Exit code 2\nboom"))
        lessons = D.build_lessons_md(s)
        self.assertIn("Errors encountered (2)", lessons)
        self.assertEqual(lessons.count("`npm test`"), 1)
        self.assertIn("`npm test` (x3)", lessons)

    def test_backticks_in_input_do_not_break_markdown(self):
        s = Session(session_id="b", source="codex")
        s.add(Event(TOOL_RESULT, tool_name="shell", tool_input="echo `date`", is_error=True, text="boom"))
        self.assertIn("`` echo `date` ``", D.build_lessons_md(s))


class RedactionInBundleTest(unittest.TestCase):
    def test_username_never_reaches_slug_or_files(self):
        from unittest import mock

        from reforge import redaction

        s = Session(session_id="abcdef1234", source="claude-code", cwd="/Users/zedtester/zedtester")
        s.add(Event(PROMPT, text="read ~/.claude/projects/-Users-zedtester-app/s.jsonl for zedtester"))
        with mock.patch.object(redaction, "_DEFAULT_USERNAMES", ["zedtester"]):
            b = D.distill(s, redact_terms=["Acme"])
        for part in (b.slug, b.spec_md, b.lessons_md):
            self.assertNotIn("zedtester", part.lower())
        self.assertEqual(b.slug, "user-abcdef1234")

    def test_redact_terms_applied(self):
        s = Session(session_id="t1", source="codex")
        s.add(Event(PROMPT, text="build the Acme portal"))
        self.assertNotIn("Acme", D.distill(s, redact_terms=["Acme"]).spec_md)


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
