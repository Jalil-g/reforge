import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from reforge import cli

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class CliDistillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.claude_root = Path(self.tmp) / "claude"
        slug = self.claude_root / "-Users-dev-Code_Repos-todo"
        slug.mkdir(parents=True)
        shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "sess-123.jsonl")
        self.out = Path(self.tmp) / "out"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_distill_writes_bundle_and_returns_zero(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(
                ["distill", "sess-123", "-o", str(self.out), "--claude-root", str(self.claude_root),
                 "--codex-root", str(Path(self.tmp) / "none")]
            )
        self.assertEqual(code, 0)
        bundle_dir = self.out / "todo-sess-123"
        self.assertTrue((bundle_dir / "spec.md").is_file())
        self.assertTrue((bundle_dir / "lessons.md").is_file())
        self.assertIn("Build a CLI todo app", (bundle_dir / "spec.md").read_text())

    def _main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["distill", *extra, "--claude-root", str(self.claude_root),
                "--codex-root", str(Path(self.tmp) / "none")]
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_unknown_session_returns_error_code(self):
        code, _, err = self._main("does-not-exist", "-o", str(self.out))
        self.assertEqual(code, 2)
        self.assertIn("no session matching", err)

    def test_ambiguous_prefix_lists_candidates_and_exits_2(self):
        slug = self.claude_root / "-Users-dev-Code_Repos-todo"
        text = Path(FIX, "claude_code_sample.jsonl").read_text().replace("sess-123", "sess-124")
        (slug / "sess-124.jsonl").write_text(text)
        code, out, err = self._main("sess-12", "-o", str(self.out))
        self.assertEqual(code, 2)
        self.assertIn("matches 2 sessions", err)
        self.assertIn("sess-123", err)
        self.assertIn("sess-124", err)
        self.assertFalse(self.out.exists())
        # An exact id still works when it is also a prefix of nothing else.
        self.assertEqual(self._main("sess-124", "-o", str(self.out))[0], 0)

    def test_substring_that_is_not_a_prefix_does_not_match(self):
        self.assertEqual(self._main("jsonl", "-o", str(self.out))[0], 2)
        self.assertEqual(self._main("123", "-o", str(self.out))[0], 2)

    def test_unwritable_output_exits_1_without_traceback(self):
        blocker = Path(self.tmp) / "file"
        blocker.write_text("x")
        code, _, err = self._main("sess-123", "-o", str(blocker / "sub"))
        self.assertEqual(code, 1)
        self.assertIn("cannot write the bundle", err)
        self.assertNotIn("Traceback", err)

    def test_stdout_prints_bundle_and_writes_nothing(self):
        code, out, _ = self._main("sess-123", "--stdout", "-o", str(self.out))
        self.assertEqual(code, 0)
        self.assertIn("# Build spec", out)
        self.assertIn("# Lessons from the previous build", out)
        self.assertFalse(self.out.exists())

    def test_model_without_enrich_warns(self):
        code, _, err = self._main("sess-123", "--model", "claude-haiku-5-5", "-o", str(self.out))
        self.assertEqual(code, 0)
        self.assertIn("--model only applies with --enrich", err)

    def test_negative_max_prompt_chars_rejected(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["distill", "sess-123", "--max-prompt-chars", "-1"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
