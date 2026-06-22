"""Optional: use Claude to polish a distilled bundle into a crisp PRD.

This is the ONLY part of reforge that sends data off the machine, so it is
off by default and gated behind `reforge distill --enrich`. The bundle handed
here is already redacted by the deterministic distiller, so secrets never leave.

The prompt builder (`build_enrichment_messages`) is a pure function and is unit
tested; the actual API call is thin and lazily imports the SDK so the core has
zero dependencies.
"""
from __future__ import annotations

from typing import List, Optional

from .distill import Bundle

# Default to the most capable current model; overridable via --model.
DEFAULT_MODEL = "claude-opus-4-8"

ENRICH_SYSTEM = (
    "You turn a rough, auto-distilled record of a past AI coding session into a "
    "clean, model-agnostic build spec (a PRD) that a fresh model can implement "
    "from scratch. Infer the underlying intent from the ordered requests; do not "
    "invent requirements that aren't supported by them. Fold the 'lessons' into a "
    "short 'Pitfalls to avoid' section framed as guardrails, not build steps. "
    "Output only Markdown — no preamble, no commentary."
)


class EnrichmentUnavailable(RuntimeError):
    """Raised when enrichment can't run (SDK missing or no credentials)."""


def build_enrichment_messages(bundle: Bundle) -> List[dict]:
    """Pure: assemble the user message from the (already redacted) bundle."""
    user = (
        "Below is a raw, auto-distilled build spec and the lessons mined from a "
        "previous coding session. Rewrite the spec into a polished, self-contained "
        "PRD a new model can build from — clear goal, requirements, and a "
        "'Pitfalls to avoid' section derived from the lessons.\n\n"
        "----- spec.md -----\n"
        f"{bundle.spec_md}\n"
        "----- lessons.md -----\n"
        f"{bundle.lessons_md}\n"
    )
    return [{"role": "user", "content": user}]


def enrich_markdown(
    bundle: Bundle, model: str = DEFAULT_MODEL, client: Optional[object] = None
) -> str:
    """Call Claude to produce an enriched spec. Network + credentials required."""
    if client is None:
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover - exercised via flag, not tests
            raise EnrichmentUnavailable(
                "The 'anthropic' SDK isn't installed. Run: pip install -e '.[enrich]'"
            ) from e
        client = anthropic.Anthropic()

    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=ENRICH_SYSTEM,
        thinking={"type": "adaptive"},
        messages=build_enrichment_messages(bundle),
    )
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return text + "\n"
