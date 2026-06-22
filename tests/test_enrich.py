import unittest

from reforge import enrich
from reforge.distill import Bundle


class BuildEnrichmentMessagesTest(unittest.TestCase):
    def _bundle(self):
        return Bundle(
            slug="demo-abc",
            spec_md="# Build spec: Demo\n\n## Goal\n\nBuild a thing.\n",
            lessons_md="# Lessons\n\n1. **`Bash` failed** — boom\n",
        )

    def test_messages_include_both_files(self):
        msgs = enrich.build_enrichment_messages(self._bundle())
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["role"], "user")
        content = msgs[0]["content"]
        self.assertIn("Build a thing.", content)
        self.assertIn("`Bash` failed", content)
        self.assertIn("spec.md", content)
        self.assertIn("lessons.md", content)

    def test_default_model_is_latest(self):
        self.assertEqual(enrich.DEFAULT_MODEL, "claude-opus-4-8")


class FakeBlock:
    def __init__(self, text):
        self.type = "text"
        self.text = text


class FakeResponse:
    def __init__(self, text):
        self.content = [FakeBlock(text)]


class FakeMessages:
    def __init__(self, recorder):
        self._recorder = recorder

    def create(self, **kwargs):
        self._recorder.update(kwargs)
        return FakeResponse("# Polished PRD\n\nClean spec.")


class FakeClient:
    """Stand-in for anthropic.Anthropic so enrich_markdown is testable offline."""

    def __init__(self):
        self.calls = {}
        self.messages = FakeMessages(self.calls)


class EnrichMarkdownTest(unittest.TestCase):
    def test_uses_injected_client_and_returns_text(self):
        client = FakeClient()
        bundle = Bundle(slug="s", spec_md="# spec\n", lessons_md="# lessons\n")
        out = enrich.enrich_markdown(bundle, model="claude-opus-4-8", client=client)
        self.assertEqual(out, "# Polished PRD\n\nClean spec.\n")
        # Verify we requested adaptive thinking and the right model — no network hit.
        self.assertEqual(client.calls["model"], "claude-opus-4-8")
        self.assertEqual(client.calls["thinking"], {"type": "adaptive"})


if __name__ == "__main__":
    unittest.main()
