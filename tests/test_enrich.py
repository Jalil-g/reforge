import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from reforge import cli, enrich
from reforge.distill import Bundle

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class BuildEnrichmentMessagesTest(unittest.TestCase):
    def _bundle(self):
        return Bundle(
            slug="demo-abc",
            spec_md="# Build spec: Demo\n\n## First request\n\nBuild a thing.\n",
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

    def test_payload_chars_counts_system_and_user(self):
        b = self._bundle()
        self.assertGreater(enrich.payload_chars(b), len(b.spec_md) + len(b.lessons_md))


class ModelChoiceTest(unittest.TestCase):
    def test_cli_default_is_the_enrich_default(self):
        args = cli.build_parser().parse_args(["distill", "x"])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(enrich.MODEL_ENV_VAR, None)
            self.assertEqual(enrich.resolve_model(args.model), enrich.DEFAULT_MODEL)
        self.assertTrue(enrich.DEFAULT_MODEL.startswith("claude-"))

    def test_env_var_then_flag_override(self):
        with mock.patch.dict(os.environ, {enrich.MODEL_ENV_VAR: "claude-sonnet-5-5"}):
            self.assertEqual(enrich.resolve_model(None), "claude-sonnet-5-5")
            self.assertEqual(enrich.resolve_model("claude-haiku-5-5"), "claude-haiku-5-5")


class FakeBlock:
    def __init__(self, text, type_="text"):
        self.type = type_
        self.text = text


class FakeDetails:
    category = "cyber"


class FakeResponse:
    def __init__(self, text, stop_reason="end_turn"):
        self.content = [FakeBlock("", "thinking"), FakeBlock(text)] if text else []
        self.stop_reason = stop_reason
        self.stop_details = FakeDetails() if stop_reason == "refusal" else None


class FakeClient:
    """Stand-in for anthropic.Anthropic so enrichment is testable offline."""

    def __init__(self, text="# Polished PRD\n\nClean spec.", stop_reason="end_turn"):
        self.calls = {}
        client = self

        class _Messages:
            def create(self, **kwargs):
                client.calls.update(kwargs)
                return FakeResponse(text, stop_reason)

        self.messages = _Messages()


class EnrichMarkdownTest(unittest.TestCase):
    bundle = Bundle(slug="s", spec_md="# spec\n", lessons_md="# lessons\n")

    def test_uses_injected_client_and_returns_text(self):
        client = FakeClient()
        out = enrich.enrich_markdown(self.bundle, model="claude-opus-5-5", client=client)
        self.assertEqual(out.text, "# Polished PRD\n\nClean spec.\n")
        self.assertFalse(out.truncated)
        self.assertEqual(client.calls["model"], "claude-opus-5-5")
        self.assertEqual(client.calls["thinking"], {"type": "adaptive"})
        self.assertEqual(client.calls["output_config"], {"effort": "high"})
        for rejected in ("temperature", "top_p", "top_k", "budget_tokens"):
            self.assertNotIn(rejected, client.calls)

    def test_refusal_raises(self):
        with self.assertRaises(enrich.EnrichmentFailed) as ctx:
            enrich.enrich_markdown(self.bundle, client=FakeClient(text="", stop_reason="refusal"))
        self.assertIn("refusal", str(ctx.exception))
        self.assertIn("cyber", str(ctx.exception))

    def test_max_tokens_adds_notice(self):
        out = enrich.enrich_markdown(self.bundle, client=FakeClient(stop_reason="max_tokens"))
        self.assertTrue(out.truncated)
        self.assertTrue(out.text.startswith(enrich.TRUNCATION_NOTICE))

    def test_empty_output_raises(self):
        with self.assertRaises(enrich.EnrichmentFailed):
            enrich.enrich_markdown(self.bundle, client=FakeClient(text=""))


class CliEnrichTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        slug = Path(self.tmp) / "claude" / "-Users-dev-Code_Repos-todo"
        slug.mkdir(parents=True)
        shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "sess-123.jsonl")
        self.out = Path(self.tmp) / "out"
        self.bundle_dir = self.out / "todo-sess-123"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, client=None, unavailable=False):
        argv = ["distill", "sess-123", "-o", str(self.out), "--enrich",
                "--claude-root", str(Path(self.tmp) / "claude"),
                "--codex-root", str(Path(self.tmp) / "none")]
        if unavailable:
            patch = mock.patch.object(
                enrich, "_default_client", side_effect=enrich.EnrichmentUnavailable("no SDK")
            )
        else:
            patch = mock.patch.object(enrich, "_default_client", return_value=client)
        out, err = io.StringIO(), io.StringIO()
        with patch, redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_success_writes_enriched_file_and_announces_send(self):
        code, _, err = self._run(FakeClient())
        self.assertEqual(code, 0)
        self.assertTrue((self.bundle_dir / "spec.enriched.md").is_file())
        self.assertIn("Anthropic API", err)
        self.assertIn(enrich.DEFAULT_MODEL, err)
        self.assertIn("characters", err)

    def test_refusal_exits_3_and_writes_no_enriched_file(self):
        code, _, err = self._run(FakeClient(text="", stop_reason="refusal"))
        self.assertEqual(code, cli.EXIT_ENRICH_FAILED)
        self.assertEqual(code, 3)
        self.assertTrue((self.bundle_dir / "spec.md").is_file())
        self.assertFalse((self.bundle_dir / "spec.enriched.md").exists())
        self.assertIn("refusal", err)

    def test_max_tokens_writes_file_with_notice_and_warns(self):
        code, _, err = self._run(FakeClient(stop_reason="max_tokens"))
        self.assertEqual(code, 0)
        text = (self.bundle_dir / "spec.enriched.md").read_text()
        self.assertTrue(text.startswith(enrich.TRUNCATION_NOTICE))
        self.assertIn("incomplete", err)

    def test_sdk_missing_exits_3_and_keeps_bundle(self):
        code, _, err = self._run(unavailable=True)
        self.assertEqual(code, 3)
        self.assertTrue((self.bundle_dir / "spec.md").is_file())
        self.assertTrue((self.bundle_dir / "lessons.md").is_file())
        self.assertIn("enrichment skipped", err)

    @unittest.skipIf("anthropic" in sys.modules, "SDK already imported")
    def test_real_sdk_missing_message_mentions_credentials(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}):
            with self.assertRaises(enrich.EnrichmentUnavailable) as ctx:
                enrich._default_client()
        self.assertIn("ant auth login", str(ctx.exception))
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
