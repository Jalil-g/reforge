"""Normalized session model.

Both the Claude Code and Codex parsers produce a `Session` made of ordered
`Event`s. Everything downstream (discovery, redaction, distillation) speaks only
this vocabulary, so adding a new source means writing one parser — nothing else
changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

# Event kinds — the only ones the rest of the system needs to reason about.
PROMPT = "prompt"           # a prompt the human actually typed
ASSISTANT = "assistant"     # the model's natural-language output
TOOL_USE = "tool_use"       # the model invoked a tool
TOOL_RESULT = "tool_result" # the result of a tool call (may be an error)

KINDS = {PROMPT, ASSISTANT, TOOL_USE, TOOL_RESULT}


@dataclass
class Event:
    """One thing that happened in a session, in order."""

    kind: str
    text: str = ""
    tool_name: str = ""
    is_error: bool = False
    timestamp: Optional[str] = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown event kind: {self.kind!r}")


@dataclass
class Session:
    """A normalized coding session, source-agnostic."""

    session_id: str
    source: str  # "claude-code" | "codex"
    events: List[Event] = field(default_factory=list)
    cwd: Optional[str] = None
    git_branch: Optional[str] = None
    title: Optional[str] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    models: List[str] = field(default_factory=list)
    # Local source file path. Useful for debugging; NEVER written into a spec.
    path: Optional[str] = None

    def add(self, event: Event) -> None:
        self.events.append(event)

    @property
    def prompts(self) -> List[str]:
        """The human's typed prompts, in order, non-empty."""
        return [e.text for e in self.events if e.kind == PROMPT and e.text.strip()]

    @property
    def project_name(self) -> Optional[str]:
        """Best-effort project name from the working directory."""
        if not self.cwd:
            return None
        return os.path.basename(self.cwd.rstrip("/")) or None

    def tool_errors(self) -> List[Event]:
        """Tool results that failed — raw material for the lessons layer."""
        return [e for e in self.events if e.kind == TOOL_RESULT and e.is_error]

    def record_model(self, name: Optional[str]) -> None:
        """Track a model name seen in the session, de-duplicated, in order."""
        if name and name not in self.models:
            self.models.append(name)
