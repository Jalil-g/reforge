"""Normalized session model.

Both the Claude Code and Codex parsers produce a `Session` made of ordered
`Event`s. Everything downstream (discovery, redaction, distillation) speaks only
this vocabulary, so adding a new source means writing one parser — nothing else
changes.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

# Event kinds — the only ones the rest of the system needs to reason about.
PROMPT = "prompt"           # a prompt the human actually typed
ASSISTANT = "assistant"     # the model's natural-language output
TOOL_USE = "tool_use"       # the model invoked a tool
TOOL_RESULT = "tool_result" # the result of a tool call (may be an error)

KINDS = {PROMPT, ASSISTANT, TOOL_USE, TOOL_RESULT}


_HOME_DIR_RE = re.compile(r"^(?:/Users|/home)/[^/]+$|^[A-Za-z]:[\\/]Users[\\/][^\\/]+$")
_CLAUDE_WORKTREE_RE = re.compile(r"^(.*)/\.claude/worktrees/[^/]+(?:/.*)?$")
_WORKTREE_RE = re.compile(r"^(.*)/worktrees/[^/]+$")


def project_name_from_cwd(cwd: Optional[str]) -> Optional[str]:
    if not cwd:
        return None
    path = cwd.rstrip("/\\")
    if not path:
        return None
    if _HOME_DIR_RE.match(path) or path == os.path.expanduser("~").rstrip("/"):
        return "home"
    for rx in (_CLAUDE_WORKTREE_RE, _WORKTREE_RE):
        m = rx.match(path)
        if m:
            repo = os.path.basename(m.group(1))
            if repo and not repo.startswith("."):
                return repo
    return re.split(r"[/\\]", path)[-1] or None


@dataclass
class Event:
    """One thing that happened in a session, in order."""

    kind: str
    text: str = ""
    tool_name: str = ""
    is_error: bool = False
    # For TOOL_USE / TOOL_RESULT: the call id and a one-line input summary
    # (e.g. the shell command or file path), so lessons can say what failed.
    tool_id: str = ""
    tool_input: str = ""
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
    # True for Codex threads spawned by another agent: their "user" turns come
    # from the parent agent, not from a human.
    is_subagent: bool = False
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
        """Best-effort project name from the working directory.

        Git worktrees created by Claude Code (``<repo>/.claude/worktrees/<name>``)
        or kept in a ``worktrees/`` folder map back to the repository name, and a
        session run from the home directory is called ``home`` rather than being
        named after the OS user.
        """
        return project_name_from_cwd(self.cwd)

    def tool_errors(self) -> List[Event]:
        """Tool results that failed — raw material for the lessons layer."""
        return [e for e in self.events if e.kind == TOOL_RESULT and e.is_error]

    def record_model(self, name: Optional[str]) -> None:
        """Track a model name seen in the session, de-duplicated, in order."""
        if name and name not in self.models:
            self.models.append(name)
