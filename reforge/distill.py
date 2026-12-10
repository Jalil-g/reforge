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
from typing import List, Optional, Sequence, Tuple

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
    tool_input: str = ""
    count: int = 1


# Failed tool results that are not model mistakes: the user declined a call or
# a permission prompt, or the harness refused because a precondition was not
# met. Matched case-insensitively against the result text.
NON_LESSON_PHRASES = (
    "user doesn't want to proceed",
    "user doesn't want to take this action",
    "was rejected",
    "requires approval",
    "permission for this command was denied",
    "permission for this action was denied",
    "permission to use",
    "auto mode classifier",
    "file has not been read yet",
    "string to replace not found",
    "of the string to replace",
    "file has been modified since read",
    "tool call interrupted",
)


def _is_non_lesson(text: str) -> bool:
    t = (text or "").lower()
    return any(p in t for p in NON_LESSON_PHRASES)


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


_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def short_id(session_id: str) -> str:
    """Id fragment for bundle directory names.

    Codex ids are time-ordered UUIDv7s: the first 8 hex digits repeat for
    sessions started within about a minute of each other, and forked threads
    can share the full millisecond timestamp. Long ids therefore use their
    first 8 characters (what `reforge list` shows) plus the last 6 (random in
    UUID v4 and v7).
    """
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", session_id or "").strip("-")
    if _UUID_RE.match(safe):
        safe = safe.lower()
    if len(safe) > 15:
        return f"{safe[:8]}-{safe[-6:]}"
    return safe or "session"


def _slug(session: Session, terms: Sequence[str] = ()) -> str:
    base = redact(session.project_name or session.session_id[:8] or "session", extra_terms=terms)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-").lower() or "session"
    return f"{safe}-{short_id(session.session_id)}"


def _mine(session: Session, terms: Sequence[str] = ()) -> Tuple[List[Lesson], int]:
    """Lessons plus the number of failed results skipped as non-lessons."""
    events = session.events
    lessons: List[Lesson] = []
    skipped = 0
    last_key: Optional[tuple] = None
    for i, e in enumerate(events):
        if not (e.kind == TOOL_RESULT and e.is_error):
            continue
        if _is_non_lesson(e.text):
            skipped += 1
            continue
        fix = ""
        for j in range(i + 1, min(i + 1 + _FIX_LOOKAHEAD, len(events))):
            nxt = events[j]
            if nxt.kind == PROMPT and nxt.text.strip():
                fix = "user then asked: " + _one_line(redact(nxt.text, extra_terms=terms), 160)
                break
            if nxt.kind == ASSISTANT and nxt.text.strip():
                fix = "model then noted: " + _one_line(redact(nxt.text, extra_terms=terms), 160)
                break
        lesson = Lesson(
            tool=e.tool_name or "tool",
            error=_one_line(redact(e.text, extra_terms=terms), 240),
            fix_hint=fix,
            tool_input=_one_line(redact(e.tool_input, extra_terms=terms), 200),
        )
        key = (lesson.tool, lesson.tool_input, (e.text or "").strip().split("\n", 1)[0])
        if lessons and key == last_key:
            lessons[-1].count += 1  # the same failure repeated back to back
            lessons[-1].fix_hint = lesson.fix_hint or lessons[-1].fix_hint
            continue
        if len(lessons) >= _MAX_LESSONS:
            break
        lessons.append(lesson)
        last_key = key
    return lessons, skipped


def mine_lessons(session: Session, redact_terms: Sequence[str] = ()) -> List[Lesson]:
    return _mine(session, redact_terms)[0]


def _code(text: str) -> str:
    """Inline code span that survives backticks inside `text`."""
    if "`" not in text:
        return f"`{text}`"
    return f"`` {text} ``"


def _first_request(session: Session, terms: Sequence[str] = ()) -> str:
    """Prompt 1, shortened to one line. Not a summary: it is what was typed."""
    prompts = session.prompts
    if prompts:
        return _one_line(redact(prompts[0], extra_terms=terms), 300)
    return "_No typed prompts were recovered from this session._"


def build_spec_md(
    session: Session,
    max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
    redact_terms: Sequence[str] = (),
) -> str:
    terms = redact_terms
    prompts = session.prompts
    models = ", ".join(session.models) or "an unknown model"
    date = (session.started_at or "")[:10] or "unknown date"
    header = redact(session.title or session.project_name or "Untitled build", extra_terms=terms)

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
        _first_request(session, terms),
        "",
        f"## Requests, in order ({len(prompts)})",
        "",
    ]
    if prompts:
        for i, p in enumerate(prompts, 1):
            text = _cap(redact(p, extra_terms=terms).strip("\n"), max_prompt_chars)
            lines += [f"### {i}.", ""] + _prompt_block(text) + [""]
    else:
        lines += ["_No typed prompts were recovered from this session._", ""]
    lines += [
        "## Provenance",
        "",
        f"- Source: `{session.source}` · session `{session.session_id}`",
    ]
    if session.project_name:
        lines.append(f"- Project: `{redact(session.project_name, extra_terms=terms)}`")
    if session.git_branch:
        lines.append(f"- Branch: `{redact(session.git_branch, extra_terms=terms)}`")
    start = (session.started_at or "")[:10]
    end = (session.ended_at or "")[:10]
    if start:
        span = start if not end or end == start else f"{start} to {end}"
        lines.append(f"- Dates: {span} · {len(prompts)} prompt(s)")
    lines.append(f"- Original model(s): {models}")
    return "\n".join(lines).rstrip() + "\n"


def build_lessons_md(session: Session, redact_terms: Sequence[str] = ()) -> str:
    lessons, skipped = _mine(session, redact_terms)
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
    else:
        lines.append(f"## Errors encountered ({len(lessons)})")
        lines.append("")
        for i, l in enumerate(lessons, 1):
            what = f": {_code(l.tool_input)}" if l.tool_input else ""
            times = f" (x{l.count})" if l.count > 1 else ""
            lines.append(f"{i}. **`{l.tool}` failed**{what}{times} — {l.error}")
            if l.fix_hint:
                lines.append(f"   - {l.fix_hint}")
            lines.append("")
    if skipped:
        if lines[-1] != "":
            lines.append("")
        lines += [
            f"_{skipped} failed tool call(s) not listed: declined by the user, denied by a "
            "permission check, or refused by the harness before running._",
        ]
    return "\n".join(lines).rstrip() + "\n"


def distill(
    session: Session,
    max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
    redact_terms: Sequence[str] = (),
) -> Bundle:
    """Build the bundle. `redact_terms` are extra strings (names, handles) to
    mask on top of the built-in redaction rules."""
    return Bundle(
        slug=_slug(session, redact_terms),
        spec_md=build_spec_md(session, max_prompt_chars=max_prompt_chars, redact_terms=redact_terms),
        lessons_md=build_lessons_md(session, redact_terms=redact_terms),
    )


def write_bundle(bundle: Bundle, out_dir: str) -> str:
    dest = Path(out_dir) / bundle.slug
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "spec.md").write_text(bundle.spec_md, encoding="utf-8")
    (dest / "lessons.md").write_text(bundle.lessons_md, encoding="utf-8")
    return str(dest)
