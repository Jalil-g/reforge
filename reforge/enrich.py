"""Optional: use Claude to polish a distilled bundle into a crisp PRD.

This is the ONLY part of reforge that sends data off the machine, so it is
off by default and gated behind `reforge distill --enrich`. The bundle handed
here has been through `redact()`, which is best-effort: read the bundle first
if it may contain anything you would not send to the Anthropic API.

The prompt builder (`build_enrichment_messages`) is a pure function and is unit
tested; the actual API call is thin and lazily imports the SDK so the core has
zero dependencies.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

from .distill import Bundle

# The one place the default model is defined. Override with --model or the
# REFORGE_MODEL environment variable.
DEFAULT_MODEL = "claude-opus-5-5"
MODEL_ENV_VAR = "REFORGE_MODEL"
MAX_TOKENS = 16000
# Claude Opus 5.5 defaults to "medium"; a one-shot PRD rewrite is worth more.
EFFORT = "high"

TRUNCATION_NOTICE = (
    "> **Note:** this enriched spec was cut off because the model reached its "
    "output limit. Treat the end of the document as incomplete.\n\n"
)

ENRICH_SYSTEM = (
    "You turn a rough, auto-distilled record of a past AI coding session into a "
    "clean, model-agnostic build spec (a PRD) that a fresh model can implement "
    "from scratch. Infer the underlying intent from the ordered requests; do not "
    "invent requirements that aren't supported by them. Fold the 'lessons' into a "
    "short 'Pitfalls to avoid' section framed as guardrails, not build steps. "
    "Output only Markdown — no preamble, no commentary."
)


def resolve_model(cli_model: Optional[str] = None) -> str:
    """--model wins, then $REFORGE_MODEL, then DEFAULT_MODEL."""
    return cli_model or os.environ.get(MODEL_ENV_VAR) or DEFAULT_MODEL


@dataclass
class Enrichment:
    text: str
    truncated: bool = False


class EnrichmentUnavailable(RuntimeError):
    """Raised when enrichment can't run (SDK missing or no credentials)."""


class EnrichmentFailed(RuntimeError):
    """The API answered but there is no usable spec (refusal, empty output)."""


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


def _default_client() -> object:
    try:
        import anthropic
    except ImportError as e:
        raise EnrichmentUnavailable(
            "the 'anthropic' SDK isn't installed. Run: pip install -e '.[enrich]'. "
            "It reads credentials from ANTHROPIC_API_KEY or a profile created by "
            "`ant auth login`."
        ) from e
    return anthropic.Anthropic()


def payload_chars(bundle: Bundle) -> int:
    """Characters that `enrich_markdown` sends (system prompt + user message)."""
    return len(ENRICH_SYSTEM) + sum(len(m["content"]) for m in build_enrichment_messages(bundle))


def enrich_markdown(
    bundle: Bundle, model: str = DEFAULT_MODEL, client: Optional[object] = None
) -> Enrichment:
    """Call Claude to produce an enriched spec. Network + credentials required."""
    if client is None:
        client = _default_client()

    response = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=ENRICH_SYSTEM,
        thinking={"type": "adaptive"},
        output_config={"effort": EFFORT},
        messages=build_enrichment_messages(bundle),
    )
    stop = getattr(response, "stop_reason", None)
    if stop == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if details is not None else None
        raise EnrichmentFailed(
            "the model declined the request (stop_reason=refusal"
            + (f", category={category}" if category else "")
            + "); spec.enriched.md was not written"
        )
    text = "".join(
        getattr(b, "text", "") for b in response.content if getattr(b, "type", None) == "text"
    ).strip()
    if not text:
        raise EnrichmentFailed(f"the model returned no text (stop_reason={stop})")
    truncated = stop == "max_tokens"
    if truncated:
        text = TRUNCATION_NOTICE + text
    return Enrichment(text=text + "\n", truncated=truncated)
