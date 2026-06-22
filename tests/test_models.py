import unittest

from reforge.models import (
    ASSISTANT,
    PROMPT,
    TOOL_RESULT,
    TOOL_USE,
    Event,
    Session,
)


class EventTest(unittest.TestCase):
    def test_rejects_unknown_kind(self):
        with self.assertRaises(ValueError):
            Event(kind="nonsense")

    def test_accepts_known_kinds(self):
        for kind in (PROMPT, ASSISTANT, TOOL_USE, TOOL_RESULT):
            self.assertEqual(Event(kind=kind).kind, kind)


class SessionTest(unittest.TestCase):
    def _session(self):
        s = Session(session_id="abc", source="claude-code", cwd="/Users/x/Code_Repos/myapp/")
        s.add(Event(kind=PROMPT, text="build a todo app"))
        s.add(Event(kind=ASSISTANT, text="sure, starting"))
        s.add(Event(kind=TOOL_USE, tool_name="Bash"))
        s.add(Event(kind=TOOL_RESULT, text="ok", is_error=False))
        s.add(Event(kind=PROMPT, text="   "))  # whitespace-only, should be filtered
        s.add(Event(kind=PROMPT, text="now add auth"))
        s.add(Event(kind=TOOL_RESULT, text="boom", is_error=True))
        return s

    def test_prompts_filters_to_typed_nonempty(self):
        self.assertEqual(self._session().prompts, ["build a todo app", "now add auth"])

    def test_project_name_from_cwd(self):
        self.assertEqual(self._session().project_name, "myapp")

    def test_project_name_none_without_cwd(self):
        s = Session(session_id="x", source="codex")
        self.assertIsNone(s.project_name)

    def test_tool_errors(self):
        errs = self._session().tool_errors()
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0].text, "boom")

    def test_record_model_dedupes_in_order(self):
        s = Session(session_id="x", source="codex")
        s.record_model("claude-opus-4-8")
        s.record_model("claude-opus-4-8")
        s.record_model(None)
        s.record_model("gpt-5")
        self.assertEqual(s.models, ["claude-opus-4-8", "gpt-5"])


if __name__ == "__main__":
    unittest.main()
