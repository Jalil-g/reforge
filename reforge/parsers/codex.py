"""Parse Codex session logs (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``).

Each line wraps a ``payload`` with a top-level ``type``:

* ``session_meta``   — id, cwd
* ``response_item``  — the conversation: ``message`` (roles user/assistant/
  developer), ``function_call`` / ``function_call_output``, ``reasoning``, etc.
* ``turn_context``   — per-turn settings (model)

Codex injects ``<environment_context>`` user messages and a ``developer`` system
message; those are filtered so only genuinely typed prompts survive. Tool errors
are detected from the ``Process exited with code N`` line Codex writes into
function-call output. Verified against real rollouts before writing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from ..fileio import read_lines
from ..models import ASSISTANT, PROMPT, TOOL_RESULT, TOOL_USE, Event, Session

SOURCE = "codex"

_TOOL_CALL_TYPES = {"function_call", "custom_tool_call"}
_TOOL_OUTPUT_TYPES = {"function_call_output", "custom_tool_call_output"}
_INJECTED_USER_PREFIXES = (
    "<environment_context",
    "<user_instructions",
    "<turn_aborted",  # Codex injects this when a turn is interrupted — not a prompt
)
_EXIT_RE = re.compile(r"exited with code (\d+)")


def _is_injected_user(text: str) -> bool:
    t = text.lstrip()
    return any(t.startswith(p) for p in _INJECTED_USER_PREFIXES)


def _message_text(payload: dict) -> str:
    content = payload.get("content")
    if isinstance(content, str):
        return content.strip()
    parts: List[str] = []
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") in ("input_text", "output_text", "text"):
                parts.append(b.get("text", ""))
    return "\n".join(p for p in parts if p).strip()


def _output_text(output) -> str:
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    if isinstance(output, dict):
        for k in ("output", "content", "text"):
            v = output.get(k)
            if isinstance(v, str):
                return v
        return json.dumps(output)
    return str(output)


def _output_is_error(out: str) -> bool:
    m = _EXIT_RE.search(out)
    if m:  # an explicit exit code is authoritative
        return int(m.group(1)) != 0
    return "Traceback (most recent call last)" in out


def _ingest_item(session: Session, payload: dict, ts: Optional[str], call_names: Dict[str, str]) -> None:
    ptype = payload.get("type")
    if ptype == "message":
        role = payload.get("role")
        text = _message_text(payload)
        if role == "user":
            if text and not _is_injected_user(text):
                session.add(Event(PROMPT, text=text, timestamp=ts))
        elif role == "assistant" and text:
            session.add(Event(ASSISTANT, text=text, timestamp=ts))
        # developer / system messages are plumbing → skip
    elif ptype in _TOOL_CALL_TYPES:
        name = payload.get("name") or ""
        cid = payload.get("call_id")
        if cid:
            call_names[cid] = name
        session.add(Event(TOOL_USE, tool_name=name, timestamp=ts))
    elif ptype == "web_search_call":
        session.add(Event(TOOL_USE, tool_name="web_search", timestamp=ts))
    elif ptype in _TOOL_OUTPUT_TYPES:
        out = _output_text(payload.get("output"))
        name = call_names.get(payload.get("call_id"), "")
        session.add(
            Event(
                TOOL_RESULT,
                text=out[:2000],
                tool_name=name,
                is_error=_output_is_error(out),
                timestamp=ts,
            )
        )
    # "reasoning" items are intentionally dropped.


def parse_lines(
    lines: Iterable[str], path: Optional[str] = None, fallback_id: str = ""
) -> Session:
    session = Session(session_id=fallback_id, source=SOURCE, path=path)
    timestamps: List[str] = []
    call_names: Dict[str, str] = {}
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
        payload = rec.get("payload") or {}
        rtype = rec.get("type")

        if rtype == "session_meta":
            if payload.get("id"):
                session.session_id = payload["id"]
            if payload.get("cwd"):
                session.cwd = payload["cwd"]
        elif rtype == "turn_context":
            session.record_model(payload.get("model"))
        elif rtype == "response_item":
            _ingest_item(session, payload, ts, call_names)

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
