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
