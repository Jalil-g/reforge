"""Redact secrets and identifying details before they are written to a bundle.

Every prompt and lesson string passes through `redact()` before it is written
into a spec bundle. This is best-effort pattern matching, not a guarantee:
read a bundle before you share it or send it anywhere.

What it masks:
  * PEM private key blocks
  * known-prefix credentials (OpenAI incl. ``sk-proj-``/``sk-svcacct-``/
    ``sk-admin-``, Anthropic, GitHub, AWS, Google, Slack, JWT) and Slack
    webhook URLs
  * ``user:password@`` in URLs
  * ``Bearer <token>`` and ``Basic <credentials>``
  * ``KEY=value`` / ``KEY: value`` / ``"key": "value"`` where the key name ends
    in a sensitive word (TOKEN, SECRET, PASSWORD, API_KEY, AUTH, ...)
  * email addresses (but not ``git@host`` remotes)
  * home directories (``/Users/<name>``, ``/home/<name>``, ``C:\\Users\\<name>``
    -> ``~``) and the Claude Code project-slug form ``-Users-<name>-``
  * your OS username anywhere, plus any extra terms you pass
    (``reforge distill --redact-term``)

It does not try to guess at unlabelled high-entropy strings (hashes and ids
look the same as secrets).
"""
from __future__ import annotations

import getpass
import re
from typing import Iterable, List, Optional, Sequence

REDACTED = "[REDACTED]"
USER_PLACEHOLDER = "<user>"

# 0. PEM private keys, through the matching END line (or to the end of text).
_PEM_RE = re.compile(
    r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)", re.DOTALL
)

# 1. Known-prefix credentials. Longer / more specific prefixes first.
_TOKEN_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),                                   # Anthropic
    # OpenAI: sk-..., sk-proj-..., sk-svcacct-..., sk-admin-... Must contain a
    # digit so hyphenated words like "sk-learn-..." are left alone.
    re.compile(r"(?<![A-Za-z0-9_\-])sk-(?:[a-z]+-)?(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),                                  # GitHub fine-grained PAT
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                                    # GitHub classic tokens
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),                                # Slack
    re.compile(r"AKIA[0-9A-Z]{16}"),                                              # AWS access key id
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),                                        # Google API key
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
]

# 2. Slack incoming-webhook URLs.
_SLACK_WEBHOOK_RE = re.compile(r"(https://hooks\.slack\.com/)(?:services|workflows|triggers)/[A-Za-z0-9/_\-]+")

# 3. user:password@ in URLs.
_URL_USERINFO_RE = re.compile(
    r"(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]{0,30}://)[^/\s:@]{1,200}:[^/\s@]{1,200}@"
)

# 4. Authorization schemes.
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/\-]{8,}=*")
_BASIC_RE = re.compile(r"(?i)\b(Basic\s+)[A-Za-z0-9+/]{8,}=*")

# 5. KEY=value secrets. The regex finds candidate keys that contain a sensitive
# word; `_is_secret_key` then decides on the whole key so that `author`,
# `max_tokens` or `TOKEN_LIMIT` are not masked.
_KV_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])([\"']?)"
    r"((?:[A-Za-z][A-Za-z0-9_.\-]{0,60}?)?(?:token|secret|passw(?:or)?d|key|credentials?|auth(?:orization)?)"
    r"[A-Za-z0-9_.\-]{0,40})"
    r"\1(\s*[=:]\s*)"
    r"(?!(?:Bearer|Basic|Token|Digest)\b)"
    r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'`,;]{2,})"
)
_SENSITIVE_LAST = {
    "token", "secret", "password", "passwd", "pwd", "apikey", "credential", "credentials",
    "auth", "authorization", "privatekey", "accesstoken", "refreshtoken", "secretkey",
}
_KEY_QUALIFIERS = {"api", "access", "secret", "private", "signing", "encryption", "master", "client"}


def _key_parts(key: str) -> List[str]:
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)  # camelCase -> camel_Case
    return [p for p in re.split(r"[_.\-]+", key.lower()) if p]


def _is_secret_key(key: str) -> bool:
    parts = _key_parts(key)
    if not parts:
        return False
    last = parts[-1]
    if last in _SENSITIVE_LAST:
        return True
    if last == "key" and len(parts) >= 2 and parts[-2] in _KEY_QUALIFIERS:
        return True
    # Unseparated names such as SLACKTOKEN or dbpassword.
    return any(last.endswith(w) for w in ("token", "secret", "password", "passwd", "apikey"))


def _kv_sub(m: "re.Match[str]") -> str:
    quote, key, sep, value = m.group(1), m.group(2), m.group(3), m.group(4)
    if not _is_secret_key(key):
        return m.group(0)
    if value[:1] in ("'", '"'):
        masked = value[0] + REDACTED + value[0]
    else:
        masked = REDACTED
    return f"{quote}{key}{quote}{sep}{masked}"


# 6. Emails. `git@github.com:owner/repo` is a remote, not an address.
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+\-]+)@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")


def _email_sub(m: "re.Match[str]") -> str:
    return m.group(0) if m.group(1) == "git" else "<email>"


# 7. Home directories -> ~ (drops the username).
_HOME_RE = re.compile(r"/(?:Users|home)/[^/\s:\"']+")
_WIN_HOME_RE = re.compile(r"\b[A-Za-z]:(?:\\\\?|/)Users(?:\\\\?|/)[^\\/\s:\"']+")
# Claude Code project-slug form: ~/.claude/projects/-Users-alex-Code-todo
_SLUG_HOME_RE = re.compile(r"(?<![^\s/\"'`(=])-(Users|home)-[^-/\s\"'`]+")


_DEFAULT_USERNAMES: Optional[List[str]] = None
# Usernames shorter than this, or generic ones, would mask ordinary words.
_MIN_USERNAME_LEN = 4
_GENERIC_USERNAMES = {"user", "admin", "root", "test", "home", "guest", "runner", "ubuntu", "build"}


def default_usernames() -> List[str]:
    """The current OS username, unless it is too short or generic to mask safely."""
    global _DEFAULT_USERNAMES
    if _DEFAULT_USERNAMES is None:
        try:
            name = getpass.getuser()
        except Exception:  # noqa: BLE001 - no username is fine
            name = ""
        ok = len(name) >= _MIN_USERNAME_LEN and name.lower() not in _GENERIC_USERNAMES
        _DEFAULT_USERNAMES = [name] if ok else []
    return _DEFAULT_USERNAMES


def _term_re(term: str) -> "re.Pattern[str]":
    return re.compile(r"(?i)(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])")


def redact(
    text: Optional[str],
    usernames: Optional[Sequence[str]] = None,
    extra_terms: Iterable[str] = (),
) -> str:
    """Mask secrets and identifying details in `text`.

    `usernames` defaults to the current OS user; pass ``[]`` to disable. Every
    username and extra term is masked wherever it appears as a whole word.
    """
    if not text:
        return ""
    out = _PEM_RE.sub(lambda m: f"-----BEGIN {m.group(1)}-----{REDACTED}", text)
    for pat in _TOKEN_PATTERNS:
        out = pat.sub(REDACTED, out)
    out = _SLACK_WEBHOOK_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _URL_USERINFO_RE.sub(lambda m: f"{m.group(1)}{REDACTED}@", out)
    # Schemes before KV so "Authorization: Bearer <token>" masks the token,
    # not the scheme word.
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _BASIC_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _KV_RE.sub(_kv_sub, out)
    out = _EMAIL_RE.sub(_email_sub, out)
    out = _WIN_HOME_RE.sub("~", out)
    out = _HOME_RE.sub("~", out)
    out = _SLUG_HOME_RE.sub(lambda m: f"-{m.group(1)}-{USER_PLACEHOLDER}", out)
    names = default_usernames() if usernames is None else usernames
    for name in names:
        if name and len(name) >= _MIN_USERNAME_LEN:
            out = _term_re(name).sub(USER_PLACEHOLDER, out)
    for term in extra_terms:
        if term and term.strip():
            out = _term_re(term.strip()).sub(REDACTED, out)
    return out
