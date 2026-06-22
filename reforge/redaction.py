"""Redact secrets and identifying paths before anything leaves a session.

This is the privacy gate: every prompt and lesson string passes through
`redact()` before it is written into a spec bundle. It deliberately errs toward
*over*-redaction — masking a rare false positive is far cheaper than leaking a
real token (we found an ``APIFY_API_TOKEN`` reference in real logs during
testing).

What it masks:
  * known-prefix credentials (OpenAI, Anthropic, GitHub, AWS, Google, Slack, JWT)
  * ``KEY=value`` / ``KEY: value`` where the key name looks sensitive
  * ``Bearer <token>``
  * email addresses
  * home directory paths (``/Users/<name>`` / ``/home/<name>`` -> ``~``)
"""
from __future__ import annotations

import re
from typing import Optional

REDACTED = "[REDACTED]"

# 1. Known-prefix credentials. sk-ant must precede sk- (longer prefix first).
_TOKEN_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),                  # Anthropic
    re.compile(r"sk-[A-Za-z0-9]{20,}"),                          # OpenAI
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),                 # GitHub fine-grained PAT
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                   # GitHub classic tokens
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),               # Slack
    re.compile(r"AKIA[0-9A-Z]{16}"),                             # AWS access key id
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),                       # Google API key
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
]

# 2. KEY=value secrets. Key name must contain a sensitive word.
_SECRET_KEY = (
    r"[A-Za-z0-9_]*"
    r"(?:TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|APIKEY|ACCESS[_-]?KEY"
    r"|PRIVATE[_-]?KEY|CREDENTIAL|AUTH)"
    r"[A-Za-z0-9_]*"
)
# The negative lookahead stops this rule from swallowing the auth *scheme* word
# (e.g. "Authorization: Bearer <token>") and leaving the real token exposed;
# the Bearer rule, applied first, handles those.
_KV_RE = re.compile(
    r"(?i)\b(" + _SECRET_KEY + r")(\s*[=:]\s*)"
    r"(?!Bearer\b|Basic\b|Token\b|Digest\b)(\"|')?[^\s\"'`,;]{2,}\3?"
)

# 3. Bearer tokens.
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._\-]{8,}")

# 4. Emails.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")

# 5. Home directory paths -> ~  (drops the username/machine identifier).
_HOME_RE = re.compile(r"/(?:Users|home)/[^/\s:\"']+")


def redact(text: Optional[str]) -> str:
    if not text:
        return ""
    out = text
    for pat in _TOKEN_PATTERNS:
        out = pat.sub(REDACTED, out)
    # Bearer before KV so "Authorization: Bearer <token>" masks the token, not
    # the scheme word.
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _EMAIL_RE.sub("<email>", out)
    out = _HOME_RE.sub("~", out)
    return out
