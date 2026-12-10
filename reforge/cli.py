"""Command-line interface for reforge.

    reforge list                 # show discovered sessions, newest first
    reforge distill <id> -o out  # (added next) write a spec bundle

Kept thin: argument parsing here, real work in the modules. Row building for
`list` is a pure function so it can be unit-tested without touching stdout.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from . import __version__, discovery, fileio
from .distill import DEFAULT_MAX_PROMPT_CHARS, distill, write_bundle
from .enrich import DEFAULT_MODEL, MODEL_ENV_VAR
from .models import Session

# distill --enrich: the base bundle was written but enrichment did not happen.
EXIT_ENRICH_FAILED = 3

LIST_HEADERS = ("SOURCE", "DATE", "PROJECT", "PROMPTS", "ID", "TITLE")
COMPRESSED_MARKER = "(zstd-compressed: cannot read)"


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
    include_subagents: bool = False,
) -> List[Tuple[str, ...]]:
    rows: List[Tuple[str, ...]] = []
    for ref in refs:
        if source and ref.source != source:
            continue
        try:
            s = discovery.load_safely(ref)
        except fileio.DecompressorUnavailable:
            rows.append(
                (ref.source, "—", "—", "?", _short_id(ref.stem), COMPRESSED_MARKER)
            )
            if limit is not None and len(rows) >= limit:
                break
            continue
        if s is None or (s.is_subagent and not include_subagents):
            continue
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
    rows = build_list_rows(
        refs, source=args.source, limit=args.limit, include_subagents=args.include_subagents
    )
    if not rows:
        print("No sessions found. (Looked in ~/.claude/projects and ~/.codex/sessions.)")
        return 0
    print(_render_table(LIST_HEADERS, rows))
    print(f"\n{len(rows)} session(s).")
    unreadable = sum(1 for r in rows if r[-1] == COMPRESSED_MARKER)
    if unreadable:
        print(
            f"{unreadable} Codex session(s) are zstd-compressed and no decompressor was found; "
            "install `zstd` or `pip install 'reforge[zstd]'`.",
            file=sys.stderr,
        )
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
    bundle = distill(
        session, max_prompt_chars=args.max_prompt_chars, redact_terms=args.redact_term or ()
    )
    dest = write_bundle(bundle, args.out)
    print(f"Wrote spec bundle to {dest}/")
    print("  - spec.md     (the brief: goal + requests in order)")
    print("  - lessons.md  (guardrails from the previous build's failures)")

    if getattr(args, "enrich", False):
        return _enrich(bundle, dest, args)
    return 0


def _enrich(bundle, dest: str, args: argparse.Namespace) -> int:
    """Write spec.enriched.md. The base bundle is already on disk; any failure
    here returns EXIT_ENRICH_FAILED so scripts notice."""
    from .enrich import (
        EnrichmentFailed,
        EnrichmentUnavailable,
        enrich_markdown,
        payload_chars,
        resolve_model,
    )

    model = resolve_model(args.model)
    print(
        f"Sending the redacted bundle to the Anthropic API (model {model}, "
        f"{payload_chars(bundle):,} characters)...",
        file=sys.stderr,
    )
    try:
        result = enrich_markdown(bundle, model=model)
    except EnrichmentUnavailable as e:
        print(f"reforge: enrichment skipped: {e}", file=sys.stderr)
        return EXIT_ENRICH_FAILED
    except EnrichmentFailed as e:
        print(f"reforge: enrichment failed: {e}", file=sys.stderr)
        return EXIT_ENRICH_FAILED
    except Exception as e:  # noqa: BLE001 - surface any API/runtime error, keep bundle
        print(f"reforge: enrichment failed: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ENRICH_FAILED
    try:
        (Path(dest) / "spec.enriched.md").write_text(result.text, encoding="utf-8")
    except OSError as e:
        print(f"reforge: could not write spec.enriched.md: {e}", file=sys.stderr)
        return 1
    print("  - spec.enriched.md  (Claude-polished PRD)")
    if result.truncated:
        print(
            "reforge: warning: the enriched spec hit the output limit and is incomplete "
            "(marked at the top of the file).",
            file=sys.stderr,
        )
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
    lp.add_argument(
        "--include-subagents",
        action="store_true",
        help="Also list Codex threads spawned by another agent (hidden by default).",
    )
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
    dp.add_argument(
        "--max-prompt-chars",
        type=int,
        default=DEFAULT_MAX_PROMPT_CHARS,
        metavar="N",
        help=f"Cut each prompt in spec.md after N characters, with a marker "
        f"(default: {DEFAULT_MAX_PROMPT_CHARS}; 0 = no limit).",
    )
    dp.add_argument(
        "--redact-term",
        action="append",
        metavar="TEXT",
        help="Also mask TEXT (a name, handle, client...) wherever it appears as a word. "
        "Repeatable. Your OS username is always masked.",
    )
    dp.add_argument(
        "--enrich",
        action="store_true",
        help="Also write spec.enriched.md via Claude: sends the best-effort-redacted "
        "bundle to the Anthropic API. Exits 3 if enrichment fails.",
    )
    dp.add_argument(
        "--model",
        default=None,
        help=f"Model for --enrich (default: ${MODEL_ENV_VAR} or {DEFAULT_MODEL}).",
    )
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
