"""Distill a Session into a model-agnostic build spec bundle.

Output is two markdown files:

* ``spec.md``    — the brief: first request + every request in full, in order,
  + provenance.
* ``lessons.md`` — guardrails mined from the previous build's tool failures,
  each paired (best-effort) with what happened next (the likely fix).

This is deterministic and rule-based on purpose: no LLM, no network, so the
output is reproducible and unit-testable. Optional LLM enrichment lives in
``enrich.py`` behind a flag. Every string written here goes through `redact()`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .models import ASSISTANT, PROMPT, TOOL_RESULT, Session
from .redaction import redact

_MAX_LESSONS = 50
_FIX_LOOKAHEAD = 6
# Per-prompt cap in spec.md; 0 means unlimited (`--max-prompt-chars`).
DEFAULT_MAX_PROMPT_CHARS = 8000


@dataclass
class Lesson:
    tool: str
    error: str
    fix_hint: str = ""


@dataclass
class Bundle:
    slug: str
    spec_md: str
    lessons_md: str


def _one_line(text: str, limit: int) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _fence(text: str) -> str:
    """A backtick fence longer than any backtick run inside `text`."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _cap(text: str, limit: int) -> str:
    if limit and len(text) > limit:
        return text[:limit].rstrip() + f"\n[... truncated, {len(text) - limit} more characters]"
    return text


def _prompt_block(text: str) -> List[str]:
    fence = _fence(text)
    return [fence + "text", text, fence]


def _slug(session: Session) -> str:
    base = redact(session.project_name or session.session_id[:8] or "session")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-").lower() or "session"
    sid = session.session_id[:8] or "00000000"
    return f"{safe}-{sid}"


def mine_lessons(session: Session) -> List[Lesson]:
    events = session.events
    lessons: List[Lesson] = []
    for i, e in enumerate(events):
        if not (e.kind == TOOL_RESULT and e.is_error):
            continue
        fix = ""
        for j in range(i + 1, min(i + 1 + _FIX_LOOKAHEAD, len(events))):
            nxt = events[j]
            if nxt.kind == PROMPT and nxt.text.strip():
                fix = "user then asked: " + _one_line(redact(nxt.text), 160)
                break
            if nxt.kind == ASSISTANT and nxt.text.strip():
                fix = "model then noted: " + _one_line(redact(nxt.text), 160)
                break
        lessons.append(
            Lesson(
                tool=e.tool_name or "tool",
                error=_one_line(redact(e.text), 240),
                fix_hint=fix,
            )
        )
        if len(lessons) >= _MAX_LESSONS:
            break
    return lessons


def _first_request(session: Session) -> str:
    """Prompt 1, shortened to one line. Not a summary: it is what was typed."""
    prompts = session.prompts
    if prompts:
        return _one_line(redact(prompts[0]), 300)
    return "_No typed prompts were recovered from this session._"


def build_spec_md(session: Session, max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS) -> str:
    prompts = session.prompts
    models = ", ".join(session.models) or "an unknown model"
    date = (session.started_at or "")[:10] or "unknown date"
    header = redact(session.title or session.project_name or "Untitled build")

    lines = [
        f"# Build spec: {header}",
        "",
        f"> Reconstructed by reforge from a `{session.source}` session ({date}).",
        f"> The original build used {models}. Hand this brief to the newest model",
        "> and let it plan its own implementation — `lessons.md` lists what to avoid.",
        "",
    ]
    # The session title, when there is one, is the H1 above.
    lines += [
        "## First request",
        "",
        _first_request(session),
        "",
        f"## Requests, in order ({len(prompts)})",
        "",
    ]
    if prompts:
        for i, p in enumerate(prompts, 1):
            lines += [f"### {i}.", ""] + _prompt_block(_cap(redact(p).strip("\n"), max_prompt_chars)) + [""]
    else:
        lines += ["_No typed prompts were recovered from this session._", ""]
    lines += [
        "## Provenance",
        "",
        f"- Source: `{session.source}` · session `{session.session_id[:8]}`",
    ]
    if session.project_name:
        lines.append(f"- Project: `{redact(session.project_name)}`")
    if session.git_branch:
        lines.append(f"- Branch: `{redact(session.git_branch)}`")
    start = (session.started_at or "")[:10]
    end = (session.ended_at or "")[:10]
    if start:
        span = start if not end or end == start else f"{start} to {end}"
        lines.append(f"- Dates: {span} · {len(prompts)} prompt(s)")
    lines.append(f"- Original model(s): {models}")
    return "\n".join(lines).rstrip() + "\n"


def build_lessons_md(session: Session) -> str:
    lessons = mine_lessons(session)
    lines = [
        "# Lessons from the previous build",
        "",
        "Guardrails mined from the previous session's failures. **Do not repeat these.**",
        "They are not build steps — just mistakes to avoid.",
        "",
    ]
    if not lessons:
        lines += [
            "_No tool errors were recorded in this session. Nothing to avoid here —",
            "lean on the spec's ordered requests for intent._",
        ]
        return "\n".join(lines).rstrip() + "\n"

    lines.append(f"## Errors encountered ({len(lessons)})")
    lines.append("")
    for i, l in enumerate(lessons, 1):
        lines.append(f"{i}. **`{l.tool}` failed** — {l.error}")
        if l.fix_hint:
            lines.append(f"   - {l.fix_hint}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def distill(session: Session, max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS) -> Bundle:
    return Bundle(
        slug=_slug(session),
        spec_md=build_spec_md(session, max_prompt_chars=max_prompt_chars),
        lessons_md=build_lessons_md(session),
    )


def write_bundle(bundle: Bundle, out_dir: str) -> str:
    dest = Path(out_dir) / bundle.slug
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "spec.md").write_text(bundle.spec_md, encoding="utf-8")
    (dest / "lessons.md").write_text(bundle.lessons_md, encoding="utf-8")
    return str(dest)
