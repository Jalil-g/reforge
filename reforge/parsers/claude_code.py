"""Parse Claude Code session logs (``~/.claude/projects/<slug>/<id>.jsonl``).

Each line is one record with a ``type``. We care about:

* ``user``          — a typed prompt OR tool results (``tool_result`` blocks)
* ``assistant``     — model output: ``text`` and ``tool_use`` blocks
* ``custom-title``  — the session title (``customTitle``), current versions
* ``ai-title``      — auto-generated title (``aiTitle``), older versions

Everything else (``attachment``, ``system``, ``queue-operation``, ...) is
skipped. Most ``user`` records are not something you typed; see
`_prompt_text` for the rules that decide what counts as a prompt. Field names
were checked against Claude Code 2.1.x logs (December 2026).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from ..fileio import read_lines
from ..models import ASSISTANT, PROMPT, TOOL_RESULT, TOOL_USE, Event, Session
from .common import summarize_tool_input

SOURCE = "claude-code"

# User-record text that is harness plumbing, not something the human asked.
# Checked after <system-reminder> blocks are stripped. Expect this to grow as
# Claude Code adds new wrappers.
_NON_PROMPT_PREFIXES = (
    "[Request interrupted by user",
    "<task-notification",
    "<local-command-",
    "<command-name>",
    "<command-message>",
    "<command-args>",
    "<command-stdout>",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<create-pr-command>",
    "<side-sessions-event>",  # status of background sessions, sent by the harness
)

_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
# Pasted text arrives as <pasted_content id="1">...</pasted_content id="1">
# (the closing tag repeats the attribute). Keep the text, drop the tags.
_PASTED_TAG_RE = re.compile(r"\n?</?pasted_content(?:\s[^>]*)?>\n?")


def _is_non_prompt(text: str) -> bool:
    t = text.lstrip()
    return any(t.startswith(p) for p in _NON_PROMPT_PREFIXES)


def _clean_prompt(text: str) -> str:
    text = _SYSTEM_REMINDER_RE.sub("", text)
    text = _PASTED_TAG_RE.sub("\n", text)
    return text.strip()


def _prompt_text(record: dict, content) -> Optional[str]:
    """The typed prompt in a user record, or None if it is not one.

    1. Drop meta, compaction-summary and sidechain records.
    2. If the record has an ``origin`` object, only ``kind == "human"`` counts
       (task notifications, peer-agent messages and anything new are dropped).
       Records without ``origin`` (older versions, some current ones) fall
       through to the text rules.
    3. Join the text blocks, remove ``<system-reminder>`` blocks and unwrap
       ``<pasted_content>``; drop if empty or if it starts with a known
       plumbing prefix.
    """
    if record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return None
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return None
    if isinstance(content, str):
        raw = content
    elif isinstance(content, list):
        raw = "\n".join(
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        )
    else:
        return None
    if _is_non_prompt(raw):
        return None
    text = _clean_prompt(raw)
    if not text or _is_non_prompt(text):
        return None
    return text


def _tool_result_text(block: dict) -> str:
    c = block.get("content")
    parts: List[str] = []
    if isinstance(c, str):
        parts.append(c)
    elif isinstance(c, list):
        for cb in c:
            if isinstance(cb, dict) and cb.get("type") == "text":
                parts.append(cb.get("text", ""))
    elif c is not None:
        parts.append(str(c))
    return "\n".join(p for p in parts if p)[:2000]


def _user_events(record: dict, tools: Dict[str, Tuple[str, str]]) -> List[Event]:
    msg = record.get("message") or {}
    content = msg.get("content")
    ts = record.get("timestamp")

    if isinstance(content, list):
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
        if results:
            out = []
            for b in results:
                tid = b.get("tool_use_id") or ""
                name, summary = tools.get(tid, ("", ""))
                # `is_error` on the block is the signal Claude Code sets on a
                # failed call (``toolUseResult`` is a dict, str or list and
                # carries no reliable failure flag).
                out.append(
                    Event(
                        TOOL_RESULT,
                        text=_tool_result_text(b),
                        tool_name=name,
                        tool_id=tid,
                        tool_input=summary,
                        is_error=bool(b.get("is_error")),
                        timestamp=ts,
                    )
                )
            return out

    text = _prompt_text(record, content)
    return [Event(PROMPT, text=text, timestamp=ts)] if text else []


def _assistant_events(
    record: dict, session: Session, tools: Dict[str, Tuple[str, str]]
) -> List[Event]:
    msg = record.get("message") or {}
    model = msg.get("model")
    if model != "<synthetic>":  # harness-generated messages, not a real model
        session.record_model(model)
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
                name = b.get("name", "") or ""
                summary = summarize_tool_input(b.get("input"))
                tid = b.get("id") or ""
                if tid:
                    tools[tid] = (name, summary)
                out.append(
                    Event(TOOL_USE, tool_name=name, tool_id=tid, tool_input=summary, timestamp=ts)
                )
            # "thinking" blocks are intentionally dropped.
    return out


def parse_lines(
    lines: Iterable[str], path: Optional[str] = None, fallback_id: str = ""
) -> Session:
    session = Session(session_id=fallback_id, source=SOURCE, path=path)
    timestamps: List[str] = []
    session_ids: List[str] = []
    cwds: Counter = Counter()
    custom_title: Optional[str] = None
    ai_title: Optional[str] = None
    tools: Dict[str, Tuple[str, str]] = {}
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
        sid = rec.get("sessionId")
        if isinstance(sid, str) and sid and sid not in session_ids:
            session_ids.append(sid)
        if isinstance(rec.get("cwd"), str) and rec["cwd"]:
            cwds[rec["cwd"]] += 1
        if session.git_branch is None and rec.get("gitBranch"):
            session.git_branch = rec["gitBranch"]

        rtype = rec.get("type")
        if rtype == "custom-title" and rec.get("customTitle"):
            custom_title = rec["customTitle"]
        elif rtype == "ai-title" and rec.get("aiTitle"):
            ai_title = rec["aiTitle"]
        elif rtype == "user":
            for ev in _user_events(rec, tools):
                session.add(ev)
        elif rtype == "assistant":
            for ev in _assistant_events(rec, session, tools):
                session.add(ev)

    # A resumed or forked session carries several sessionId values (in real
    # logs the file's own id is always among them). The file name is the
    # canonical id; without one, use the first id in the file.
    if not fallback_id and session_ids:
        session.session_id = session_ids[0]
    # Most frequent cwd: sessions that cd around still map to their project.
    if cwds:
        session.cwd = cwds.most_common(1)[0][0]
    session.title = custom_title or ai_title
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
