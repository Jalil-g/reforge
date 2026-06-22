"""Command-line interface for reforge.

    reforge list                 # show discovered sessions, newest first
    reforge distill <id> -o out  # (added next) write a spec bundle

Kept thin: argument parsing here, real work in the modules. Row building for
`list` is a pure function so it can be unit-tested without touching stdout.
"""
from __future__ import annotations

import argparse
import sys
from typing import List, Optional, Sequence, Tuple

from . import __version__, discovery
from .distill import distill, write_bundle
from .models import Session

LIST_HEADERS = ("SOURCE", "DATE", "PROJECT", "PROMPTS", "ID", "TITLE")


def _short_id(session_id: str) -> str:
    return session_id[:8] if session_id else "—"


def _date(session: Session) -> str:
    iso = session.started_at or session.ended_at
    return iso[:10] if iso else "—"


def _truncate(text: str, width: int) -> str:
    text = text or "—"
    return text if len(text) <= width else text[: width - 1] + "…"


def build_list_rows(
    refs: Sequence[discovery.SessionRef],
    source: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    for ref in refs:
        if source and ref.source != source:
            continue
        s = ref.load()
        rows.append(
            (
                s.source,
                _date(s),
                _truncate(s.project_name or "—", 24),
                str(len(s.prompts)),
                _short_id(s.session_id),
                _truncate(s.title or "—", 48),
            )
        )
        if limit is not None and len(rows) >= limit:
            break
    return rows


def _render_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    out = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))]
    out.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        out.append("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(row)))
    return "\n".join(out)


def cmd_list(args: argparse.Namespace) -> int:
    refs = discovery.discover(args.claude_root, args.codex_root)
    rows = build_list_rows(refs, source=args.source, limit=args.limit)
    if not rows:
        print("No sessions found. (Looked in ~/.claude/projects and ~/.codex/sessions.)")
        return 0
    print(_render_table(LIST_HEADERS, rows))
    print(f"\n{len(rows)} session(s).")
    return 0


def cmd_distill(args: argparse.Namespace) -> int:
    refs = discovery.discover(args.claude_root, args.codex_root)
    ref = discovery.find(args.session_id, refs)
    if ref is None:
        print(
            f"No session matching {args.session_id!r}. Run `reforge list` to see ids.",
            file=sys.stderr,
        )
        return 2
    session = ref.load()
    bundle = distill(session)
    dest = write_bundle(bundle, args.out)
    print(f"Wrote spec bundle to {dest}/")
    print("  - spec.md     (the brief: goal + requests in order)")
    print("  - lessons.md  (guardrails from the previous build's failures)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reforge",
        description="Turn past Claude Code / Codex sessions into model-agnostic build specs.",
    )
    parser.add_argument("--version", action="version", version=f"reforge {__version__}")
    sub = parser.add_subparsers(dest="command")

    lp = sub.add_parser("list", help="List discovered sessions, newest first.")
    lp.add_argument("--source", choices=["claude-code", "codex"], help="Filter by tool.")
    lp.add_argument("--limit", type=int, help="Show at most N sessions.")
    lp.add_argument("--claude-root", help="Override Claude Code projects dir.")
    lp.add_argument("--codex-root", help="Override Codex sessions dir.")
    lp.set_defaults(func=cmd_list)

    dp = sub.add_parser(
        "distill",
        help="Distill one session into a spec bundle (spec.md + lessons.md).",
    )
    dp.add_argument("session_id", help="Session id or prefix (see `reforge list`).")
    dp.add_argument("-o", "--out", default="out", help="Output directory (default: out).")
    dp.add_argument("--claude-root", help="Override Claude Code projects dir.")
    dp.add_argument("--codex-root", help="Override Codex sessions dir.")
    dp.set_defaults(func=cmd_distill)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 1
    return args.func(args)
