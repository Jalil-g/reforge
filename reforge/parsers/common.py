"""Helpers shared by the parsers."""
from __future__ import annotations

import json
from typing import Any

_SUMMARY_LIMIT = 200

# Which input field best says "what was attempted" for well-known tools.
_PREFERRED_KEYS = ("command", "cmd", "file_path", "path", "notebook_path", "pattern", "url", "query")


def summarize_tool_input(tool_input: Any, limit: int = _SUMMARY_LIMIT) -> str:
    """A short, single-line description of a tool call's input.

    Bash-like tools -> the command; file tools -> the path; otherwise the
    first `limit` characters of the JSON-encoded input.
    """
    if tool_input is None or tool_input == {} or tool_input == "":
        return ""
    if isinstance(tool_input, str):
        try:
            parsed = json.loads(tool_input)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            tool_input = parsed
    if isinstance(tool_input, dict):
        for key in _PREFERRED_KEYS:
            v = tool_input.get(key)
            if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                v = " ".join(v)
            if isinstance(v, str) and v.strip():
                return _clip(v, limit)
        text = json.dumps(tool_input, ensure_ascii=False, sort_keys=True)
    elif isinstance(tool_input, list):
        text = " ".join(str(x) for x in tool_input)
    else:
        text = str(tool_input)
    return _clip(text, limit)


def _clip(text: str, limit: int) -> str:
    t = " ".join(text.split())
    return t if len(t) <= limit else t[: limit - 1] + "…"
