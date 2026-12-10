"""Command-line interface for reforge.

    reforge list                         # discovered sessions, newest first
    reforge list --json                  # the same, as JSON
    reforge distill <id> -o out          # write out/<project>-<id>/{spec,lessons}.md
    reforge distill <id> --stdout        # print the bundle, write nothing
    reforge distill <id> --enrich        # also write spec.enriched.md via Claude

Kept thin: argument parsing here, real work in the modules. Row building for
`list` is a pure function so it can be unit-tested without touching stdout.

Exit codes: 0 ok, 1 error (bad usage, unwritable output), 2 no single session
matches the id, 3 the bundle was written but --enrich failed.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from . import __version__, discovery, fileio
from .distill import DEFAULT_MAX_PROMPT_CHARS, distill, write_bundle
from .enrich import DEFAULT_MODEL, MODEL_ENV_VAR
from .models import Session

# distill --enrich: the base bundle was written but enrichment did not happen.
EXIT_ENRICH_FAILED = 3
EXIT_NO_MATCH = 2

LIST_HEADERS = ("SOURCE", "DATE", "PROJECT", "PROMPTS", "ID", "TITLE")
COMPRESSED_MARKER = "(zstd-compressed: cannot read)"
_MIN_ID_CHARS = 8


@dataclass
class ListEntry:
    ref: discovery.SessionRef
    session: Optional[Session]  # None: compressed and no decompressor

    @property
    def session_id(self) -> str:
        return self.session.session_id if self.session else self.ref.id_hint


def _date(session: Optional[Session]) -> str:
    iso = session and (session.started_at or session.ended_at)
    return iso[:10] if iso else "—"


def _truncate(text: str, width: int) -> str:
    text = text or "—"
    return text if len(text) <= width else text[: width - 1] + "…"


def _unique_prefix_len(ids: Sequence[str]) -> int:
    """Shortest length >= 8 at which every listed id prefix is unique."""
    distinct = {i for i in ids if i}
    longest = max((len(i) for i in distinct), default=_MIN_ID_CHARS)
    for n in range(_MIN_ID_CHARS, longest + 1):
        if len({i[:n] for i in distinct}) == len(distinct):
            return n
    return max(longest, _MIN_ID_CHARS)


def list_entries(
    refs: Sequence[discovery.SessionRef],
    source: Optional[str] = None,
    limit: Optional[int] = None,
    include_subagents: bool = False,
    project: Optional[str] = None,
) -> List[ListEntry]:
    entries: List[ListEntry] = []
    for ref in refs:
        if limit is not None and len(entries) >= limit:
            break
        if source and ref.source != source:
            continue
        try:
            s = discovery.load_safely(ref)
        except fileio.DecompressorUnavailable:
            if not project:  # cannot tell which project it belongs to
                entries.append(ListEntry(ref, None))
            continue
        if s is None or (s.is_subagent and not include_subagents):
            continue
        if project and project.lower() not in (s.project_name or "").lower():
            continue
        entries.append(ListEntry(ref, s))
    return entries


def _row(e: ListEntry, id_len: int) -> Tuple[str, ...]:
    s = e.session
    if s is None:
        return (e.ref.source, "—", "—", "?", e.session_id[:id_len] or "—", COMPRESSED_MARKER)
    return (
        s.source,
        _date(s),
        _truncate(s.project_name or "—", 24),
        str(len(s.prompts)),
        s.session_id[:id_len] or "—",
        _truncate(s.title or "—", 48),
    )


def build_list_rows(
    refs: Sequence[discovery.SessionRef],
    source: Optional[str] = None,
    limit: Optional[int] = None,
    include_subagents: bool = False,
    project: Optional[str] = None,
) -> List[Tuple[str, ...]]:
    entries = list_entries(refs, source, limit, include_subagents, project)
    id_len = _unique_prefix_len([e.session_id for e in entries])
    return [_row(e, id_len) for e in entries]


def _entry_json(e: ListEntry) -> dict:
    s = e.session
    if s is None:
        return {"source": e.ref.source, "id": e.session_id, "readable": False}
    return {
        "source": s.source,
        "id": s.session_id,
        "readable": True,
        "project": s.project_name,
        "title": s.title,
        "started_at": s.started_at,
        "ended_at": s.ended_at,
        "prompts": len(s.prompts),
        "models": s.models,
        "is_subagent": s.is_subagent,
    }


def _render_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    out = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()]
    out.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        out.append("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(row)).rstrip())
    return "\n".join(out)


def _roots(args: argparse.Namespace) -> str:
    claude = args.claude_root or str(discovery.default_claude_root())
    if args.codex_root:
        codex = args.codex_root
    else:
        root = discovery.default_codex_root()
        codex = f"{root} and {root.parent / 'archived_sessions'}"
    return f"{claude} and {codex}"


def cmd_list(args: argparse.Namespace) -> int:
    refs = discovery.discover(args.claude_root, args.codex_root)
    entries = list_entries(
        refs,
        source=args.source,
        limit=args.limit,
        include_subagents=args.include_subagents,
        project=args.project,
    )
    if args.json:
        print(json.dumps([_entry_json(e) for e in entries], indent=2))
    elif not entries:
        print(f"No sessions found. (Looked in {_roots(args)}.)")
        return 0
    else:
        id_len = _unique_prefix_len([e.session_id for e in entries])
        print(_render_table(LIST_HEADERS, [_row(e, id_len) for e in entries]))
        print(f"\n{len(entries)} session(s).")
    unreadable = sum(1 for e in entries if e.session is None)
    if unreadable:
        print(
            f"{unreadable} Codex session(s) are zstd-compressed and no decompressor was found; "
            "install `zstd` or `pip install 'reforge[zstd]'`.",
            file=sys.stderr,
        )
    return 0


def _print_candidates(err: discovery.AmbiguousSessionId) -> None:
    print(
        f"reforge: {err.session_id!r} matches {len(err.candidates)} sessions; "
        "use a longer id:",
        file=sys.stderr,
    )
    rows = []
    for ref in err.candidates:
        try:
            s = discovery.load_safely(ref)
        except fileio.DecompressorUnavailable:
            s = None
        rows.append(
            (
                ref.source,
                _date(s),
                (s.project_name if s else None) or "—",
                s.session_id if s else ref.id_hint,
                _truncate((s.title if s else None) or "—", 48),
            )
        )
    print(_render_table(("SOURCE", "DATE", "PROJECT", "ID", "TITLE"), rows), file=sys.stderr)


def cmd_distill(args: argparse.Namespace) -> int:
    if args.model and not args.enrich:
        print("reforge: --model only applies with --enrich; ignoring it.", file=sys.stderr)
    refs = discovery.discover(args.claude_root, args.codex_root)
    try:
        ref = discovery.find(args.session_id, refs)
    except discovery.AmbiguousSessionId as e:
        _print_candidates(e)
        return EXIT_NO_MATCH
    if ref is None:
        print(
            f"reforge: no session matching {args.session_id!r}. Run `reforge list` to see ids.",
            file=sys.stderr,
        )
        return EXIT_NO_MATCH
    try:
        session = ref.load()
    except fileio.DecompressorUnavailable as e:
        print(f"reforge: cannot read {ref.filename}: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"reforge: cannot read {ref.filename}: {e}", file=sys.stderr)
        return 1
    bundle = distill(
        session, max_prompt_chars=args.max_prompt_chars, redact_terms=args.redact_term or ()
    )
    if args.stdout:
        sys.stdout.write(bundle.spec_md)
        sys.stdout.write("\n---\n\n")
        sys.stdout.write(bundle.lessons_md)
        return 0
    try:
        dest = write_bundle(bundle, args.out)
    except OSError as e:
        print(f"reforge: cannot write the bundle under {args.out!r}: {e}", file=sys.stderr)
        return 1
    print(f"Wrote spec bundle to {dest}/")
    print("  - spec.md     (the brief: every request, in order, in full)")
    print("  - lessons.md  (guardrails from the previous build's failures)")

    if args.enrich:
        return _enrich(bundle, dest, args)
    return 0


def _enrich(bundle, dest: str, args: argparse.Namespace) -> int:
    """Write spec.enriched.md. The base bundle is already on disk; any failure
    here returns EXIT_ENRICH_FAILED so scripts notice."""
    from .enrich import (
        EnrichmentFailed,
        EnrichmentUnavailable,
        _default_client,
        enrich_markdown,
        payload_chars,
        resolve_model,
    )

    model = resolve_model(args.model)
    try:
        client = _default_client()
    except EnrichmentUnavailable as e:
        print(f"reforge: enrichment skipped: {e}", file=sys.stderr)
        return EXIT_ENRICH_FAILED
    print(
        f"Sending the redacted bundle to the Anthropic API (model {model}, "
        f"{payload_chars(bundle):,} characters)...",
        file=sys.stderr,
    )
    try:
        result = enrich_markdown(bundle, model=model, client=client)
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


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _add_roots(p: argparse.ArgumentParser) -> None:
    p.add_argument("--claude-root", help="Claude Code projects dir (default: ~/.claude/projects).")
    p.add_argument(
        "--codex-root",
        help="Codex sessions dir (default: ~/.codex/sessions plus ~/.codex/archived_sessions).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reforge",
        description="Turn past Claude Code / Codex sessions into model-agnostic build specs.",
    )
    parser.add_argument("--version", action="version", version=f"reforge {__version__}")
    sub = parser.add_subparsers(dest="command")

    lp = sub.add_parser("list", help="List discovered sessions, newest first.")
    lp.add_argument("--source", choices=["claude-code", "codex"], help="Filter by tool.")
    lp.add_argument("--project", metavar="TEXT", help="Only sessions whose project name contains TEXT.")
    lp.add_argument("--limit", type=_positive_int, metavar="N", help="Show at most N sessions.")
    lp.add_argument(
        "--include-subagents",
        action="store_true",
        help="Also list Codex threads spawned by another agent (hidden by default).",
    )
    lp.add_argument("--json", action="store_true", help="Print JSON instead of a table.")
    _add_roots(lp)
    lp.set_defaults(func=cmd_list)

    dp = sub.add_parser(
        "distill",
        help="Distill one session into a spec bundle (spec.md + lessons.md).",
    )
    dp.add_argument("session_id", help="Session id or unique id prefix (see `reforge list`).")
    dp.add_argument("-o", "--out", default="out", help="Output directory (default: out).")
    dp.add_argument(
        "--stdout",
        action="store_true",
        help="Print spec.md then lessons.md instead of writing files.",
    )
    _add_roots(dp)
    dp.add_argument(
        "--max-prompt-chars",
        type=_non_negative_int,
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
    if getattr(args, "stdout", False) and getattr(args, "enrich", False):
        parser.error("--stdout and --enrich cannot be combined (--enrich writes a file)")
    return args.func(args)
