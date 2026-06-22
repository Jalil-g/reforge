import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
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

    def test_unknown_session_returns_error_code(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(
                ["distill", "does-not-exist", "-o", str(self.out),
                 "--claude-root", str(self.claude_root), "--codex-root", str(Path(self.tmp) / "none")]
            )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
