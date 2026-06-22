"""Find session logs on disk and load them through the right parser.

Claude Code: ``<root>/<project-slug>/<session-id>.jsonl``
Codex:       ``<root>/YYYY/MM/DD/rollout-*.jsonl``

`discover()` returns lightweight `SessionRef`s sorted newest-first; call
`.load()` to parse one into a `Session`. This keeps `reforge list` cheap and
lets `distill` look up a single session by id without parsing everything.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .models import Session
from .parsers import claude_code, codex


def default_claude_root() -> Path:
    return Path.home() / ".claude" / "projects"


def default_codex_root() -> Path:
    return Path.home() / ".codex" / "sessions"


@dataclass
class SessionRef:
    """A discovered session file we haven't parsed yet."""

    source: str
    path: str
    mtime: float

    @property
    def filename(self) -> str:
        return Path(self.path).name

    def load(self) -> Session:
        if self.source == claude_code.SOURCE:
            return claude_code.parse_file(self.path)
        if self.source == codex.SOURCE:
            return codex.parse_file(self.path)
        raise ValueError(f"unknown source: {self.source!r}")


def discover(
    claude_root: Optional[str] = None, codex_root: Optional[str] = None
) -> List[SessionRef]:
    refs: List[SessionRef] = []

    cr = Path(claude_root) if claude_root else default_claude_root()
    if cr.exists():
        for p in cr.glob("*/*.jsonl"):
            if p.is_file():
                refs.append(SessionRef(claude_code.SOURCE, str(p), p.stat().st_mtime))

    xr = Path(codex_root) if codex_root else default_codex_root()
    if xr.exists():
        for p in xr.glob("**/rollout-*.jsonl"):
            if p.is_file():
                refs.append(SessionRef(codex.SOURCE, str(p), p.stat().st_mtime))

    refs.sort(key=lambda r: r.mtime, reverse=True)
    return refs


def find(session_id: str, refs: Optional[List[SessionRef]] = None) -> Optional[SessionRef]:
    """Locate one session by id (full or prefix). Cheap filename match first,
    then fall back to parsing and comparing the canonical session id."""
    if refs is None:
        refs = discover()
    for r in refs:
        if session_id in r.filename:
            return r
    for r in refs:
        sid = r.load().session_id
        if sid == session_id or sid.startswith(session_id):
            return r
    return None
