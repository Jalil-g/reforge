import os
import shutil
import tempfile
import unittest
from pathlib import Path

from reforge import discovery

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.claude_root = Path(self.tmp) / "claude"
        self.codex_root = Path(self.tmp) / "codex"
        # Claude: <root>/<slug>/<session-id>.jsonl
        slug = self.claude_root / "-Users-dev-Code_Repos-todo"
        slug.mkdir(parents=True)
        shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "sess-123.jsonl")
        # Codex: <root>/YYYY/MM/DD/rollout-*.jsonl
        day = self.codex_root / "2026" / "02" / "02"
        day.mkdir(parents=True)
        shutil.copy(
            os.path.join(FIX, "codex_sample.jsonl"),
            day / "rollout-2026-02-02T09-00-00-cdx-9.jsonl",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_discovers_both_sources(self):
        refs = discovery.discover(str(self.claude_root), str(self.codex_root))
        self.assertEqual(len(refs), 2)
        self.assertEqual({r.source for r in refs}, {"claude-code", "codex"})

    def test_load_dispatches_to_correct_parser(self):
        refs = discovery.discover(str(self.claude_root), str(self.codex_root))
        by_source = {r.source: r.load() for r in refs}
        self.assertEqual(by_source["claude-code"].project_name, "todo")
        self.assertEqual(by_source["codex"].project_name, "scraper")

    def test_find_by_filename_id(self):
        refs = discovery.discover(str(self.claude_root), str(self.codex_root))
        ref = discovery.find("sess-123", refs)
        self.assertIsNotNone(ref)
        self.assertEqual(ref.source, "claude-code")

    def test_find_by_canonical_id_prefix(self):
        refs = discovery.discover(str(self.claude_root), str(self.codex_root))
        # "cdx-9" is the session_meta id; here it is also in the filename
        ref = discovery.find("cdx-9", refs)
        self.assertIsNotNone(ref)
        self.assertEqual(ref.source, "codex")

    def test_find_missing_returns_none(self):
        refs = discovery.discover(str(self.claude_root), str(self.codex_root))
        self.assertIsNone(discovery.find("nope-nonexistent", refs))

    def test_missing_roots_are_safe(self):
        refs = discovery.discover(str(Path(self.tmp) / "absent1"), str(Path(self.tmp) / "absent2"))
        self.assertEqual(refs, [])


if __name__ == "__main__":
    unittest.main()


class CodexTitleIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = Path(self.tmp) / ".codex"
        day = self.home / "sessions" / "2026" / "12" / "01"
        day.mkdir(parents=True)
        shutil.copy(
            os.path.join(FIX, "codex_2026_12.jsonl"),
            day / "rollout-2026-12-01T09-00-00-01a2-aaaa.jsonl",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _load(self):
        refs = discovery.discover(str(Path(self.tmp) / "none"), str(self.home / "sessions"))
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].id_hint, "01a2-aaaa")
        return refs[0].load()

    def test_title_from_session_index(self):
        (self.home / "session_index.jsonl").write_text(
            '{"id":"01a2-aaaa","thread_name":"Old name","updated_at":"2026-12-01T09:00:00Z"}\n'
            "not json\n"
            '{"id":"01a2-aaaa","thread_name":"CSV scraper","updated_at":"2026-12-01T10:00:00Z"}\n'
            '{"id":"other","thread_name":"Unrelated"}\n',
            encoding="utf-8",
        )
        self.assertEqual(self._load().title, "CSV scraper")

    def test_missing_index_is_fine(self):
        self.assertIsNone(self._load().title)
