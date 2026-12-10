import io
import os
import shutil
import tempfile
import unittest
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from reforge import cli, discovery

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


class CliListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.claude_root = Path(self.tmp) / "claude"
        self.codex_root = Path(self.tmp) / "codex"
        slug = self.claude_root / "-Users-dev-Code_Repos-todo"
        slug.mkdir(parents=True)
        shutil.copy(os.path.join(FIX, "claude_code_sample.jsonl"), slug / "sess-123.jsonl")
        day = self.codex_root / "2026" / "02" / "02"
        day.mkdir(parents=True)
        shutil.copy(
            os.path.join(FIX, "codex_sample.jsonl"),
            day / "rollout-2026-02-02T09-00-00-cdx-9.jsonl",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _refs(self):
        return discovery.discover(str(self.claude_root), str(self.codex_root))

    def test_rows_contain_both_projects_with_prompt_counts(self):
        rows = cli.build_list_rows(self._refs())
        by_project = {r[2]: r for r in rows}
        self.assertIn("todo", by_project)
        self.assertIn("scraper", by_project)
        self.assertEqual(by_project["todo"][3], "3")  # 3 prompts in claude fixture
        self.assertEqual(by_project["scraper"][3], "2")  # 2 prompts in codex fixture

    def test_source_filter(self):
        rows = cli.build_list_rows(self._refs(), source="codex")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "codex")

    def test_limit(self):
        self.assertEqual(len(cli.build_list_rows(self._refs(), limit=1)), 1)

    def test_main_list_prints_table_and_returns_zero(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(
                ["list", "--claude-root", str(self.claude_root), "--codex-root", str(self.codex_root)]
            )
        out = buf.getvalue()
        self.assertEqual(code, 0)
        for token in ("SOURCE", "todo", "scraper", "session(s)"):
            self.assertIn(token, out)

    def test_limit_below_one_is_an_error(self):
        for bad in ("0", "-3"):
            with redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as ctx:
                    cli.main(["list", "--limit", bad])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("must be 1 or more", err.getvalue())

    def test_project_filter(self):
        rows = cli.build_list_rows(self._refs(), project="scrap")
        self.assertEqual([r[2] for r in rows], ["scraper"])

    def test_json_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["list", "--json", "--claude-root", str(self.claude_root),
                             "--codex-root", str(self.codex_root)])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual({d["id"] for d in data}, {"sess-123", "cdx-9"})
        self.assertEqual({d["prompts"] for d in data}, {3, 2})

    def test_no_sessions_message_names_the_roots_searched(self):
        buf = io.StringIO()
        empty = Path(self.tmp) / "empty"
        with redirect_stdout(buf):
            cli.main(["list", "--claude-root", str(empty), "--codex-root", str(empty / "x")])
        self.assertIn(str(empty), buf.getvalue())
        self.assertNotIn("~/.claude/projects", buf.getvalue())

    def test_id_column_grows_until_prefixes_are_unique(self):
        self.assertEqual(cli._unique_prefix_len(["0123456789ab", "0123456789cd"]), 11)
        self.assertEqual(cli._unique_prefix_len(["abc", "xyz"]), 8)

    def test_no_command_prints_help_and_returns_one(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main([])
        self.assertEqual(code, 1)
        self.assertIn("usage", buf.getvalue().lower())


if __name__ == "__main__":
    unittest.main()


class SubagentListTest(unittest.TestCase):
    def test_codex_subagent_threads_hidden_unless_requested(self):
        tmp = tempfile.mkdtemp()
        try:
            day = Path(tmp) / "codex" / "2026" / "12" / "01"
            day.mkdir(parents=True)
            shutil.copy(os.path.join(FIX, "codex_2026_12.jsonl"),
                        day / "rollout-2026-12-01T09-00-00-01a2-aaaa.jsonl")
            (day / "rollout-2026-12-01T09-05-00-sub-1.jsonl").write_text(
                '{"type":"session_meta","payload":{"id":"sub-1","cwd":"/Users/dev/scraper",'
                '"source":{"subagent":{"thread_spawn":{"parent_thread_id":"01a2-aaaa"}}}}}\n',
                encoding="utf-8",
            )
            refs = discovery.discover(str(Path(tmp) / "none"), str(Path(tmp) / "codex"))
            self.assertEqual(len(cli.build_list_rows(refs)), 1)
            self.assertEqual(len(cli.build_list_rows(refs, include_subagents=True)), 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
