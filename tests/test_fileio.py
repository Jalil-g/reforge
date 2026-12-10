import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from reforge import cli, discovery, fileio
from reforge.parsers import codex

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
ROLLOUT = "rollout-2026-02-02T09-00-00-cdx-9"


def _compress(src: str, dest: str) -> bool:
    """Write a .zst copy of src; False if no compressor is available here."""
    try:
        from compression import zstd  # Python 3.14+

        with open(src, "rb") as f, open(dest, "wb") as out:
            out.write(zstd.compress(f.read()))
        return True
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore

        with open(src, "rb") as f, open(dest, "wb") as out:
            out.write(zstandard.ZstdCompressor().compress(f.read()))
        return True
    except ImportError:
        pass
    exe = shutil.which("zstd")
    if exe:
        subprocess.run([exe, "-q", "-f", src, "-o", dest], check=True)
        return True
    return False


class ReadLinesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_invalid_utf8_is_replaced_not_fatal(self):
        p = Path(self.tmp) / "bad.jsonl"
        p.write_bytes(b"\xff\xfe garbage\n" + b'{"type":"user","message":{"content":"hi"}}\n')
        lines = fileio.read_lines(str(p))
        self.assertEqual(len(lines), 3)
        self.assertIn("�", lines[0])

    def test_splits_on_newline_only(self):
        # U+2028 inside a JSON string must not split the record.
        p = Path(self.tmp) / "sep.jsonl"
        p.write_text('{"a":"x y"}\n{"b":1}\n', encoding="utf-8")
        self.assertEqual(fileio.read_lines(str(p))[:2], ['{"a":"x y"}', '{"b":1}'])

    def test_zst_round_trip_matches_plain_file(self):
        src = os.path.join(FIX, "codex_sample.jsonl")
        dest = os.path.join(self.tmp, ROLLOUT + ".jsonl.zst")
        if not _compress(src, dest):
            self.skipTest("no zstd compressor available")
        plain = codex.parse_file(src)
        packed = codex.parse_file(dest)
        self.assertEqual(packed.prompts, plain.prompts)
        self.assertEqual(packed.session_id, plain.session_id)
        self.assertEqual(len(packed.events), len(plain.events))

    def test_missing_decompressor_raises_specific_error(self):
        p = Path(self.tmp) / (ROLLOUT + ".jsonl.zst")
        p.write_bytes(b"\x28\xb5\x2f\xfd")
        with mock.patch.object(fileio, "_DECOMPRESSORS", (lambda path: None,)):
            with self.assertRaises(fileio.DecompressorUnavailable):
                fileio.read_lines(str(p))


class CodexDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = Path(self.tmp) / ".codex"
        self.day = self.home / "sessions" / "2026" / "02" / "02"
        self.day.mkdir(parents=True)
        self.src = os.path.join(FIX, "codex_sample.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_discovers_compressed_rollouts(self):
        if not _compress(self.src, str(self.day / (ROLLOUT + ".jsonl.zst"))):
            self.skipTest("no zstd compressor available")
        refs = discovery.discover(str(Path(self.tmp) / "none"), str(self.home / "sessions"))
        self.assertEqual(len(refs), 1)
        self.assertTrue(refs[0].compressed)
        self.assertEqual(refs[0].stem, ROLLOUT)
        self.assertEqual(refs[0].load().prompts, codex.parse_file(self.src).prompts)

    def test_prefers_uncompressed_copy(self):
        shutil.copy(self.src, self.day / (ROLLOUT + ".jsonl"))
        (self.day / (ROLLOUT + ".jsonl.zst")).write_bytes(b"\x28\xb5\x2f\xfd")
        refs = discovery.discover(str(Path(self.tmp) / "none"), str(self.home / "sessions"))
        self.assertEqual([r.filename for r in refs], [ROLLOUT + ".jsonl"])

    def test_archived_sessions_scanned_with_default_root(self):
        archived = self.home / "archived_sessions"
        archived.mkdir()
        shutil.copy(self.src, archived / (ROLLOUT + ".jsonl"))
        with mock.patch.object(discovery, "default_codex_root", return_value=self.home / "sessions"):
            refs = discovery.discover(str(Path(self.tmp) / "none"))
        self.assertEqual(len(refs), 1)
        # An explicit --codex-root does not pull in the sibling archive.
        self.assertEqual(
            discovery.discover(str(Path(self.tmp) / "none"), str(self.home / "sessions")), []
        )

    def test_list_marks_unreadable_compressed_session_and_hints(self):
        (self.day / (ROLLOUT + ".jsonl.zst")).write_bytes(b"\x28\xb5\x2f\xfd")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(fileio, "_DECOMPRESSORS", (lambda path: None,)):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["list", "--claude-root", str(Path(self.tmp) / "none"),
                                 "--codex-root", str(self.home / "sessions")])
        self.assertEqual(code, 0)
        self.assertIn(cli.COMPRESSED_MARKER, out.getvalue())
        self.assertIn("install `zstd`", err.getvalue())


class UnreadableFileTest(unittest.TestCase):
    def test_list_survives_a_file_that_fails_to_parse(self):
        tmp = tempfile.mkdtemp()
        try:
            slug = Path(tmp) / "claude" / "-Users-dev-proj"
            slug.mkdir(parents=True)
            shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "good.jsonl")
            (slug / "bad.jsonl").write_bytes(b"\xff\xfe\x00\x01")
            bad = slug / "unreadable.jsonl"
            bad.write_text("{}")
            bad.chmod(0)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["list", "--claude-root", str(Path(tmp) / "claude"),
                                 "--codex-root", str(Path(tmp) / "none")])
            self.assertEqual(code, 0)
            self.assertIn("todo", out.getvalue())
            if os.geteuid() != 0:  # root can read mode-0 files
                self.assertIn("skipping unreadable session file unreadable.jsonl", err.getvalue())
        finally:
            for p in Path(tmp).rglob("*"):
                p.chmod(0o700)
            shutil.rmtree(tmp, ignore_errors=True)


class ClaudeSubagentLayoutTest(unittest.TestCase):
    def test_subagent_transcripts_are_not_sessions(self):
        tmp = tempfile.mkdtemp()
        try:
            slug = Path(tmp) / "-Users-dev-proj"
            sub = slug / "sess-1" / "subagents"
            sub.mkdir(parents=True)
            shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "sess-1.jsonl")
            shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), sub / "agent-a1.jsonl")
            refs = discovery.discover(tmp, str(Path(tmp) / "none"))
            self.assertEqual([r.filename for r in refs], ["sess-1.jsonl"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
