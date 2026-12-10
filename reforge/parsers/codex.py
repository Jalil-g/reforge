"""Parse Codex session logs (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl[.zst]``).

Each line wraps a ``payload`` with a top-level ``type``:

* ``session_meta``   — id, cwd, source (a dict with ``subagent`` for threads
  spawned by another agent). A forked thread repeats its parent's meta later
  in the file, so the first one wins.
* ``response_item``  — the conversation: ``message`` (roles user/assistant/
  developer), ``function_call`` / ``custom_tool_call`` and their outputs, etc.
* ``turn_context``   — per-turn settings (model)
* ``event_msg``      — UI events; ``item_completed`` carries a structured
  status and exit code for ``CommandExecution`` and ``McpToolCall`` items.

Codex injects ``<environment_context>`` and app/plugin messages with role
``user``; those are filtered so only typed prompts survive. Tool failures come
from failed ``item_completed`` items when a turn has them, otherwise from the
tool output text (see `_output_is_error`). Field names were checked against
Codex CLI 0.58 to 0.173 rollouts (December 2026).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ..fileio import read_lines
from ..models import ASSISTANT, PROMPT, TOOL_RESULT, TOOL_USE, Event, Session
from .common import summarize_tool_input

SOURCE = "codex"

_TOOL_CALL_TYPES = {"function_call", "custom_tool_call"}
_TOOL_OUTPUT_TYPES = {"function_call_output", "custom_tool_call_output"}
# Role "user" messages that Codex or its apps inject. Expected to grow.
_INJECTED_USER_PREFIXES = (
    "<environment_context",
    "<user_instructions",
    "<turn_aborted",  # Codex injects this when a turn is interrupted — not a prompt
    "<external_codex_apps_",
    "<realtime_delegation",
    "<recommended_plugins",
    "# AGENTS.md instructions",  # project instructions Codex sends as a user turn
)
# Your answer to a question the agent asked: kept as a prompt, tags removed.
_QUESTION_REPLY_RE = re.compile(
    r"^\s*<send_user_message_question_reply[^>]*>(.*?)</send_user_message_question_reply>\s*$",
    re.DOTALL,
)
_EXIT_RE = re.compile(r"exited with code (-?\d+)")
_EXIT_HEADER_RE = re.compile(r"^Exit code:?\s*(-?\d+)")
_FAILED_ITEM_TYPES = {"CommandExecution", "McpToolCall"}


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
    if isinstance(output, list):
        return "\n".join(
            b.get("text", "") if isinstance(b, dict) else str(b) for b in output
        ).strip()
    if isinstance(output, dict):
        for k in ("output", "content", "text"):
            v = output.get(k)
            if isinstance(v, str):
                return v
        return json.dumps(output)
    return str(output)


def _output_is_error(out: str) -> bool:
    """Decide from tool output text, first rule that applies wins:

    1. JSON with ``metadata.exit_code``: non-zero is an error
    2. first line ``Script failed`` / ``Script completed``
    3. first line ``Exit code: N``: non-zero is an error
    4. ``exited with code N`` in the first 500 characters
    5. a Python traceback anywhere
    """
    stripped = out.lstrip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("metadata"), dict):
            code = obj["metadata"].get("exit_code")
            if isinstance(code, int):
                return code != 0
    first = stripped.split("\n", 1)[0].strip()
    if first.startswith("Script failed"):
        return True
    if first.startswith("Script completed"):
        return False
    m = _EXIT_HEADER_RE.match(first)
    if m:
        return int(m.group(1)) != 0
    m = _EXIT_RE.search(out[:500])
    if m:  # an explicit exit code is authoritative
        return int(m.group(1)) != 0
    return "Traceback (most recent call last)" in out


def _command_summary(command) -> str:
    """CommandExecution.command is an argv list such as [shell, "-lc", cmd]."""
    if isinstance(command, list):
        argv = [str(c) for c in command]
        if len(argv) >= 3 and argv[-2] in ("-lc", "-c"):
            return summarize_tool_input(argv[-1])
        return summarize_tool_input(" ".join(argv))
    return summarize_tool_input(command)


def _failed_item_event(item: dict, ts: Optional[str]) -> Optional[Event]:
    if item.get("type") not in _FAILED_ITEM_TYPES or item.get("status") != "failed":
        return None
    if item.get("type") == "CommandExecution":
        code = item.get("exit_code")
        text = (f"Exit code {code}\n" if code is not None else "") + str(
            item.get("aggregated_output") or ""
        )
        return Event(
            TOOL_RESULT,
            text=text[:2000],
            tool_name="shell",
            tool_id=str(item.get("id") or ""),
            tool_input=_command_summary(item.get("command")),
            is_error=True,
            timestamp=ts,
        )
    result = item.get("result")
    text = ""
    if isinstance(result, dict):
        text = _output_text(result.get("content"))
    elif result is not None:
        text = str(result)
    name = ".".join(str(x) for x in (item.get("server"), item.get("tool")) if x)
    return Event(
        TOOL_RESULT,
        text=text[:2000],
        tool_name=name or "mcp",
        tool_id=str(item.get("id") or ""),
        tool_input=summarize_tool_input(item.get("arguments")),
        is_error=True,
        timestamp=ts,
    )


class _State:
    def __init__(self) -> None:
        self.calls: Dict[str, Tuple[str, str]] = {}
        self.turn: Optional[str] = None
        # (event, turn) for errors detected from output text
        self.output_errors: List[Tuple[Event, Optional[str]]] = []
        self.turns_with_item_failures: Set[Optional[str]] = set()
        self.saw_meta = False


def _ingest_item(session: Session, payload: dict, ts: Optional[str], st: _State) -> None:
    ptype = payload.get("type")
    if ptype == "message":
        role = payload.get("role")
        text = _message_text(payload)
        if role == "user":
            m = _QUESTION_REPLY_RE.match(text)
            if m:
                text = m.group(1).strip()
            if text and not _is_injected_user(text):
                session.add(Event(PROMPT, text=text, timestamp=ts))
        elif role == "assistant" and text:
            session.add(Event(ASSISTANT, text=text, timestamp=ts))
        # developer / system messages are plumbing → skip
    elif ptype in _TOOL_CALL_TYPES:
        name = payload.get("name") or ""
        args = payload.get("arguments") if "arguments" in payload else payload.get("input")
        summary = summarize_tool_input(args)
        cid = payload.get("call_id") or ""
        if cid:
            st.calls[cid] = (name, summary)
        session.add(Event(TOOL_USE, tool_name=name, tool_id=cid, tool_input=summary, timestamp=ts))
    elif ptype == "web_search_call":
        session.add(Event(TOOL_USE, tool_name="web_search", timestamp=ts))
    elif ptype in _TOOL_OUTPUT_TYPES:
        out = _output_text(payload.get("output"))
        cid = payload.get("call_id") or ""
        name, summary = st.calls.get(cid, (payload.get("name") or "", ""))
        ev = Event(
            TOOL_RESULT,
            text=out[:2000],
            tool_name=name,
            tool_id=cid,
            tool_input=summary,
            is_error=_output_is_error(out),
            timestamp=ts,
        )
        session.add(ev)
        if ev.is_error:
            st.output_errors.append((ev, st.turn))
    # "reasoning" items are intentionally dropped.


def _ingest_event(session: Session, payload: dict, ts: Optional[str], st: _State) -> None:
    ptype = payload.get("type")
    if payload.get("turn_id") and ptype in ("task_started", "item_completed"):
        st.turn = payload["turn_id"]
    if ptype == "item_completed" and isinstance(payload.get("item"), dict):
        ev = _failed_item_event(payload["item"], ts)
        if ev is not None:
            session.add(ev)
            st.turns_with_item_failures.add(payload.get("turn_id") or st.turn)


_ROLLOUT_NAME_RE = re.compile(r"^rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-(.+)$")


def rollout_id(stem: str) -> Optional[str]:
    """The session id encoded in a rollout file name, if it is one."""
    m = _ROLLOUT_NAME_RE.match(stem)
    return m.group(1) if m else None


def parse_lines(
    lines: Iterable[str],
    path: Optional[str] = None,
    fallback_id: str = "",
    file_id: Optional[str] = None,
) -> Session:
    """`file_id` (the id in the rollout file name) beats session_meta: some
    rollouts carry the session_meta of the thread they continue, so several
    files can share that id while their file names stay unique."""
    session = Session(session_id=fallback_id, source=SOURCE, path=path)
    timestamps: List[str] = []
    st = _State()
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
        if not isinstance(payload, dict):
            continue
        rtype = rec.get("type")

        if rtype == "session_meta":
            if not st.saw_meta:  # later metas belong to the parent of a fork
                st.saw_meta = True
                if payload.get("id"):
                    session.session_id = payload["id"]
                if payload.get("cwd"):
                    session.cwd = payload["cwd"]
                src = payload.get("source")
                session.is_subagent = isinstance(src, dict) and "subagent" in src
        elif rtype == "turn_context":
            session.record_model(payload.get("model"))
            if payload.get("turn_id"):
                st.turn = payload["turn_id"]
        elif rtype == "response_item":
            _ingest_item(session, payload, ts, st)
        elif rtype == "event_msg":
            _ingest_event(session, payload, ts, st)

    # The same failure can show up as tool output text and as a failed
    # item_completed. Where a turn has the structured version, keep only that.
    for ev, turn in st.output_errors:
        if turn in st.turns_with_item_failures:
            ev.is_error = False

    if file_id:
        session.session_id = file_id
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
    return parse_lines(read_lines(str(p)), path=str(p), fallback_id=stem, file_id=rollout_id(stem))
