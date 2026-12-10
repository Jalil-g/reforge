"""Find session logs on disk and load them through the right parser.

Claude Code: ``<root>/<project-slug>/<session-id>.jsonl``
    Subagent transcripts live one level deeper
    (``<root>/<slug>/<session-id>/subagents/agent-*.jsonl``) and are skipped on
    purpose: their "user" turns are written by the parent agent, not by you.
Codex:       ``<root>/YYYY/MM/DD/rollout-*.jsonl`` or ``rollout-*.jsonl.zst``
    plus ``~/.codex/archived_sessions/`` when the default root is in use.

`discover()` returns lightweight `SessionRef`s sorted newest-first; call
`.load()` to parse one into a `Session`. `load_safely()` does the same but turns
an unreadable file into a one-line warning instead of an exception.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, TextIO

from . import fileio
from .models import Session
from .parsers import claude_code, codex


def default_claude_root() -> Path:
    return Path.home() / ".claude" / "projects"


def default_codex_root() -> Path:
    return Path.home() / ".codex" / "sessions"


def _strip_suffixes(name: str) -> str:
    if name.endswith(fileio.ZSTD_SUFFIX):
        name = name[: -len(fileio.ZSTD_SUFFIX)]
    if name.endswith(".jsonl"):
        name = name[: -len(".jsonl")]
    return name


_ROLLOUT_ID_RE = re.compile(r"^rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-(.+)$")


def load_codex_titles(codex_home: Path) -> Dict[str, str]:
    """Map session id -> thread name from ``<codex home>/session_index.jsonl``.

    A missing or malformed file is not an error; later lines win.
    """
    titles: Dict[str, str] = {}
    try:
        lines = fileio.read_lines(str(codex_home / "session_index.jsonl"))
    except OSError:
        return titles
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("id"), str) and rec.get("thread_name"):
            titles[rec["id"]] = str(rec["thread_name"])
    return titles


@dataclass
class SessionRef:
    """A discovered session file we haven't parsed yet."""

    source: str
    path: str
    mtime: float
    # Title known without parsing (Codex: from session_index.jsonl).
    title_hint: Optional[str] = None

    @property
    def id_hint(self) -> str:
        """The session id as encoded in the file name."""
        if self.source == codex.SOURCE:
            m = _ROLLOUT_ID_RE.match(self.stem)
            if m:
                return m.group(1)
        return self.stem

    @property
    def filename(self) -> str:
        return Path(self.path).name

    @property
    def stem(self) -> str:
        """File name without ``.jsonl`` / ``.jsonl.zst``."""
        return _strip_suffixes(self.filename)

    @property
    def compressed(self) -> bool:
        return fileio.is_compressed(self.path)

    def load(self) -> Session:
        if self.source == claude_code.SOURCE:
            return claude_code.parse_file(self.path)
        if self.source == codex.SOURCE:
            session = codex.parse_file(self.path)
            if not session.title and self.title_hint:
                session.title = self.title_hint
            return session
        raise ValueError(f"unknown source: {self.source!r}")


def _codex_files(root: Path) -> List[Path]:
    """Rollouts under `root`; when a session exists both compressed and not,
    keep the uncompressed copy."""
    by_stem = {}
    for pattern in ("**/rollout-*.jsonl", "**/rollout-*.jsonl.zst"):
        for p in root.glob(pattern):
            if not p.is_file():
                continue
            key = (str(p.parent), _strip_suffixes(p.name))
            prev = by_stem.get(key)
            if prev is None or (fileio.is_compressed(str(prev)) and not fileio.is_compressed(str(p))):
                by_stem[key] = p
    return list(by_stem.values())


def discover(
    claude_root: Optional[str] = None, codex_root: Optional[str] = None
) -> List[SessionRef]:
    refs: List[SessionRef] = []

    cr = Path(claude_root) if claude_root else default_claude_root()
    if cr.is_dir():
        # Exactly one level of project directories: subagent transcripts nested
        # deeper are intentionally not matched.
        for p in cr.glob("*/*.jsonl"):
            if p.is_file():
                refs.append(SessionRef(claude_code.SOURCE, str(p), p.stat().st_mtime))

    xr = Path(codex_root) if codex_root else default_codex_root()
    codex_dirs = [xr]
    if not codex_root:
        codex_dirs.append(xr.parent / "archived_sessions")
    codex_home = xr.parent if xr.name == "sessions" else xr
    titles = load_codex_titles(codex_home) if any(d.is_dir() for d in codex_dirs) else {}
    seen = set()
    for d in codex_dirs:
        if not d.is_dir():
            continue
        for p in _codex_files(d):
            stem = _strip_suffixes(p.name)
            if stem in seen:  # same rollout in sessions/ and archived_sessions/
                continue
            seen.add(stem)
            ref = SessionRef(codex.SOURCE, str(p), p.stat().st_mtime)
            ref.title_hint = titles.get(ref.id_hint)
            refs.append(ref)

    refs.sort(key=lambda r: r.mtime, reverse=True)
    return refs


def load_safely(ref: SessionRef, warn: Optional[TextIO] = None) -> Optional[Session]:
    """Parse one session; on failure print one warning line and return None."""
    try:
        return ref.load()
    except fileio.DecompressorUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - one bad file must not abort a listing
        print(
            f"reforge: skipping unreadable session file {ref.filename}: {type(e).__name__}: {e}",
            file=warn or sys.stderr,
        )
        return None


class AmbiguousSessionId(LookupError):
    """More than one session matches an id prefix."""

    def __init__(self, session_id: str, candidates: List[SessionRef]):
        super().__init__(f"{session_id!r} matches {len(candidates)} sessions")
        self.session_id = session_id
        self.candidates = candidates


def match(session_id: str, refs: List[SessionRef]) -> List[SessionRef]:
    """Sessions whose id starts with `session_id`. An exact id match wins.

    Ids come from file names (the Claude Code session id, the id at the end of
    a Codex rollout name). Only if none matches are files parsed to compare
    their canonical ids.
    """
    session_id = session_id.strip()
    if not session_id:
        return []
    exact = [r for r in refs if r.id_hint == session_id]
    if exact:
        return exact
    hits = [r for r in refs if r.id_hint.startswith(session_id)]
    if hits:
        return hits
    exact, hits = [], []
    for r in refs:
        try:
            sid = r.load().session_id
        except Exception:  # noqa: BLE001 - unreadable files cannot match
            continue
        if sid == session_id:
            exact.append(r)
        elif sid.startswith(session_id):
            hits.append(r)
    return exact or hits


def find(session_id: str, refs: Optional[List[SessionRef]] = None) -> Optional[SessionRef]:
    """Locate one session by id or id prefix.

    Returns None when nothing matches and raises `AmbiguousSessionId` when a
    prefix matches several sessions.
    """
    if refs is None:
        refs = discover()
    found = match(session_id, refs)
    if len(found) > 1:
        raise AmbiguousSessionId(session_id, found)
    return found[0] if found else None
