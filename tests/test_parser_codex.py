import os
import unittest

from reforge.models import PROMPT, TOOL_RESULT, TOOL_USE
from reforge.parsers import codex

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "codex_sample.jsonl")


class CodexParserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = codex.parse_file(FIXTURE)

    def test_source_and_metadata(self):
        s = self.session
        self.assertEqual(s.source, "codex")
        self.assertEqual(s.session_id, "cdx-9")
        self.assertEqual(s.cwd, "/Users/dev/Code_Repos/scraper")
        self.assertEqual(s.project_name, "scraper")
        self.assertEqual(s.models, ["gpt-5-codex"])

    def test_prompts_exclude_injected_context_and_developer(self):
        # The <environment_context> user message and developer message are dropped.
        self.assertEqual(
            self.session.prompts,
            ["Scrape a website and save results to CSV", "It fails with a rate limit, add retries"],
        )

    def test_tool_use_names(self):
        names = [e.tool_name for e in self.session.events if e.kind == TOOL_USE]
        self.assertEqual(names, ["shell", "shell", "web_search"])

    def test_exit_code_zero_is_not_error(self):
        results = [e for e in self.session.events if e.kind == TOOL_RESULT]
        self.assertEqual(len(results), 2)
        self.assertFalse(results[0].is_error)

    def test_exit_code_nonzero_is_error_with_tool_name_mapped(self):
        err = self.session.tool_errors()
        self.assertEqual(len(err), 1)
        self.assertTrue(err[0].is_error)
        self.assertIn("Traceback", err[0].text)
        # call_id was mapped back to the originating tool name
        self.assertEqual(err[0].tool_name, "shell")

    def test_timestamps(self):
        self.assertEqual(self.session.started_at, "2026-02-02T09:00:00.000Z")
        self.assertEqual(self.session.ended_at, "2026-02-02T09:01:05.000Z")

    def test_event_order(self):
        kinds = [e.kind for e in self.session.events]
        self.assertEqual(
            kinds,
            [PROMPT, "assistant", TOOL_USE, TOOL_RESULT, PROMPT, TOOL_USE, TOOL_RESULT, TOOL_USE],
        )


class InjectedUserFilterTest(unittest.TestCase):
    def test_turn_aborted_marker_is_not_a_prompt(self):
        lines = [
            '{"type":"response_item","payload":{"type":"message","role":"user",'
            '"content":[{"type":"input_text","text":"real prompt"}]}}',
            '{"type":"response_item","payload":{"type":"message","role":"user",'
            '"content":[{"type":"input_text","text":"<turn_aborted> interrupted </turn_aborted>"}]}}',
        ]
        session = codex.parse_lines(lines, fallback_id="x")
        self.assertEqual(session.prompts, ["real prompt"])


class OutputErrorHeuristicTest(unittest.TestCase):
    def test_plain_json_output_is_not_an_error(self):
        self.assertFalse(codex._output_is_error('{"id":"123","name":"repo"}'))

    def test_nonzero_exit_beats_everything(self):
        self.assertTrue(codex._output_is_error("Process exited with code 2"))

    def test_zero_exit_even_with_scary_words(self):
        self.assertFalse(codex._output_is_error("error handling tested\nexited with code 0"))


if __name__ == "__main__":
    unittest.main()


CURRENT = os.path.join(os.path.dirname(__file__), "fixtures", "codex_2026_12.jsonl")


class CurrentFormatTest(unittest.TestCase):
    """Codex CLI 0.17x (late 2026) record shapes; synthetic values."""

    @classmethod
    def setUpClass(cls):
        cls.session = codex.parse_file(CURRENT)

    def test_first_session_meta_wins(self):
        self.assertEqual(self.session.session_id, "01a2-aaaa")
        self.assertEqual(self.session.cwd, "/Users/dev/scraper")
        self.assertFalse(self.session.is_subagent)

    def test_injected_messages_excluded_question_reply_unwrapped(self):
        self.assertEqual(
            self.session.prompts,
            ["Scrape the site and save to CSV", "Use requests, not httpx"],
        )

    def test_failures_prefer_item_completed_within_a_turn(self):
        errs = self.session.tool_errors()
        self.assertEqual(
            [(e.tool_name, e.tool_input) for e in errs],
            [
                ("shell", "python scrape.py"),
                ("shell", "pytest -q"),
                ("shell", "make lint"),
                ("github.get_repo", '{"repo": "dev/scraper"}'),
            ],
        )
        self.assertIn("Exit code 1", errs[0].text)
        self.assertIn("Not Found", errs[3].text)

    def test_list_output_is_joined_text_not_repr(self):
        results = [e for e in self.session.events if e.kind == TOOL_RESULT]
        self.assertTrue(results[0].text.startswith("Script failed"))

    def test_tool_input_summary_from_arguments(self):
        uses = {e.tool_id: e for e in self.session.events if e.kind == TOOL_USE}
        self.assertEqual(uses["c2"].tool_input, "pytest -q")
        self.assertEqual(uses["c3"].tool_input, "make lint")

    def test_subagent_flag(self):
        s = codex.parse_lines(
            ['{"type":"session_meta","payload":{"id":"sub-1","source":{"subagent":{"parent":"x"}}}}'],
        )
        self.assertTrue(s.is_subagent)


class CurrentOutputShapesTest(unittest.TestCase):
    """Each tool-output shape seen in current rollouts, without item_completed."""

    def test_failure_shapes(self):
        for out in (
            "Script failed\nWall time 0.4 seconds\nOutput:\nboom",
            "Exit code: 1\nWall time: 0.2 seconds\nOutput:\nboom",
            '{"output":"boom","metadata":{"exit_code":2,"duration_seconds":0.1}}',
            "Wall time: 0.5 seconds\nProcess exited with code 3\nOutput:\n",
        ):
            self.assertTrue(codex._output_is_error(out), out)

    def test_success_shapes(self):
        for out in (
            "Script completed\nWall time 0.4 seconds\nOutput:\nTraceback (most recent call last) in a log",
            "Exit code: 0\nWall time: 0.2 seconds\nOutput:\nok",
            '{"output":"ok","metadata":{"exit_code":0,"duration_seconds":0.1}}',
            "Wall time: 0.5 seconds\nOutput:\nall good",
        ):
            self.assertFalse(codex._output_is_error(out), out)

    def test_output_errors_used_when_no_item_completed(self):
        lines = [
            '{"type":"response_item","payload":{"type":"function_call","name":"exec_command","call_id":"c1","arguments":"{\\"cmd\\":\\"pytest\\"}"}}',
            '{"type":"response_item","payload":{"type":"function_call_output","call_id":"c1","output":"Exit code: 1\\nOutput:\\nboom"}}',
        ]
        errs = codex.parse_lines(lines).tool_errors()
        self.assertEqual([(e.tool_name, e.tool_input) for e in errs], [("exec_command", "pytest")])


class RolloutIdTest(unittest.TestCase):
    def test_file_name_id_beats_inherited_session_meta(self):
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "rollout-2026-12-01T09-30-00-01a2-bbbb.jsonl")
            shutil.copy(CURRENT, p)  # its session_meta says 01a2-aaaa
            self.assertEqual(codex.parse_file(p).session_id, "01a2-bbbb")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_session_meta_id_when_file_name_is_not_a_rollout(self):
        self.assertEqual(codex.parse_file(CURRENT).session_id, "01a2-aaaa")
