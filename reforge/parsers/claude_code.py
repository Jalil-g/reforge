"""Parse Claude Code session logs (``~/.claude/projects/<slug>/<id>.jsonl``).

Each line is one record with a ``type``. We care about:

* ``user``       — a typed prompt (string) OR tool results (list of blocks)
* ``assistant``  — model output: ``text`` and ``tool_use`` blocks
* ``ai-title``   — auto-generated session title

Slash-command and local-command records (``<command-name>...``,
``<local-command-...>``) are conversation plumbing, not prompts, so they are
filtered out. Verified against real logs before writing.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, List, Optional

from ..fileio import read_lines
from ..models import ASSISTANT, PROMPT, TOOL_RESULT, TOOL_USE, Event, Session

SOURCE = "claude-code"

# User-record strings that are CLI plumbing, not something the human "asked".
_WRAPPER_PREFIXES = (
    "<local-command-",
    "<command-name>",
    "<command-message>",
    "<command-args>",
    "<command-stdout>",
)


def _is_command_wrapper(text: str) -> bool:
    t = text.lstrip()
    return any(t.startswith(p) for p in _WRAPPER_PREFIXES)


def _stringify_tool_result(blocks: List[dict]) -> str:
    parts: List[str] = []
    for b in blocks:
        c = b.get("content")
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, list):
            for cb in c:
                if isinstance(cb, dict) and cb.get("type") == "text":
                    parts.append(cb.get("text", ""))
        elif c is not None:
            parts.append(str(c))
    return "\n".join(p for p in parts if p)[:2000]


def _tool_result_is_error(record: dict, blocks: List[dict]) -> bool:
    # The reliable signal: Claude Code sets is_error on a failed tool_result.
    if any(b.get("is_error") for b in blocks):
        return True
    tur = record.get("toolUseResult")
    if isinstance(tur, dict) and tur.get("interrupted"):
        return True
    return False


def _user_events(record: dict) -> List[Event]:
    if record.get("isMeta"):
        return []
    msg = record.get("message") or {}
    content = msg.get("content")
    ts = record.get("timestamp")

    if isinstance(content, str):
        if _is_command_wrapper(content) or not content.strip():
            return []
        return [Event(PROMPT, text=content, timestamp=ts)]

    if isinstance(content, list):
        tool_results = [
            b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"
        ]
        if tool_results:
            return [
                Event(
                    TOOL_RESULT,
                    text=_stringify_tool_result(tool_results),
                    is_error=_tool_result_is_error(record, tool_results),
                    timestamp=ts,
                )
            ]
        texts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        joined = "\n".join(t for t in texts if t).strip()
        if joined and not _is_command_wrapper(joined):
            return [Event(PROMPT, text=joined, timestamp=ts)]
    return []


def _assistant_events(record: dict, session: Session) -> List[Event]:
    msg = record.get("message") or {}
    session.record_model(msg.get("model"))
    ts = record.get("timestamp")
    content = msg.get("content")
    out: List[Event] = []
    if isinstance(content, str):
        if content.strip():
            out.append(Event(ASSISTANT, text=content, timestamp=ts))
        return out
    if isinstance(content, list):
        for b in content:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text" and b.get("text", "").strip():
                out.append(Event(ASSISTANT, text=b["text"], timestamp=ts))
            elif t == "tool_use":
                out.append(Event(TOOL_USE, tool_name=b.get("name", ""), timestamp=ts))
            # "thinking" blocks are intentionally dropped.
    return out


def parse_lines(
    lines: Iterable[str], path: Optional[str] = None, fallback_id: str = ""
) -> Session:
    session = Session(session_id=fallback_id, source=SOURCE, path=path)
    timestamps: List[str] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue

        ts = rec.get("timestamp")
        if isinstance(ts, str):
            timestamps.append(ts)
        if rec.get("sessionId"):
            session.session_id = rec["sessionId"]
        if session.cwd is None and rec.get("cwd"):
            session.cwd = rec["cwd"]
        if session.git_branch is None and rec.get("gitBranch"):
            session.git_branch = rec["gitBranch"]

        rtype = rec.get("type")
        if rtype == "ai-title" and rec.get("aiTitle"):
            session.title = rec["aiTitle"]
        elif rtype == "user":
            for ev in _user_events(rec):
                session.add(ev)
        elif rtype == "assistant":
            for ev in _assistant_events(rec, session):
                session.add(ev)

    if timestamps:
        timestamps.sort()
        session.started_at = timestamps[0]
        session.ended_at = timestamps[-1]
    return session


def parse_file(path: str) -> Session:
    p = Path(path)
    stem = p.name
    for suffix in (".zst", ".jsonl"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    return parse_lines(read_lines(str(p)), path=str(p), fallback_id=stem)
