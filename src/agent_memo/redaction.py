"""Find and mask credentials. Used by the store (every note) and the guard (secret fragments)."""
import re

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"\b(sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,})"),            # OpenAI / Anthropic keys
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})"),   # GitHub (also cut-off ones)
    re.compile(r"\b(npm_[A-Za-z0-9]{8,})"),                              # npm
    re.compile(r"\b((?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,})"),          # Stripe secret / restricted keys
    re.compile(r"\b(pypi-[A-Za-z0-9_-]{16,})"),                          # PyPI
    re.compile(r"\b(glpat-[A-Za-z0-9_-]{8,})"),                          # GitLab
    re.compile(r"\b(hf_[A-Za-z0-9]{16,})"),                              # Hugging Face
    re.compile(r"(?i)\b(bearer\s+[A-Za-z0-9._~+/=-]{16,})"),             # Authorization: Bearer ...
    re.compile(r"\b((?:AKIA|ASIA)[A-Z0-9]{16})\b"),                     # AWS access key ids
    re.compile(r"\b(xox[abposr]-[A-Za-z0-9-]{10,})"),                   # Slack tokens
    re.compile(r"\b(AIza[0-9A-Za-z_-]{35})"),                           # Google API keys
    re.compile(r"\b(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"),  # JWTs
    # AWS secret access keys: 40 base64 chars with both cases, so 40-char hex git SHAs are left alone.
    re.compile(r"(?<![A-Za-z0-9/+])((?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*[a-z])[A-Za-z0-9/+]{40})(?![A-Za-z0-9/+=])"),
    # key = value, where the key may be part of a longer name (DB_PASSWORD, GITHUB_TOKEN, client_secret).
    re.compile(r"(?i)([A-Za-z0-9_.-]{0,40}(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|credential)"
               r"[A-Za-z0-9_.-]{0,40}[\"']?\s{0,5}[:=]\s{0,5})(['\"]?)([^\s'\",;]{1,500})\2?"),
]


# Passwords inside URLs: scheme://user:PASSWORD@host (database URLs, git remotes, proxies).
URL_CREDENTIALS = re.compile(r"(?i)([a-z][a-z0-9+.-]{1,20}://[^\s:/@]{1,100}:)[^\s@/]{1,200}(@)")

REDACT_INPUT_CAP = 4_000  # notes are cut to 700 chars anyway; this bounds regex work on model output


def redact(text: str) -> str:
    """Mask credentials the extractor should never have copied into a note.

    The input is capped first (with room to spare, so a secret near the cut is still whole)
    so that hostile or runaway model output cannot make the patterns slow.
    """
    text = URL_CREDENTIALS.sub(r"\1[REDACTED]\2", text[:REDACT_INPUT_CAP])
    for pat in SECRET_PATTERNS:
        if pat.groups >= 3:  # key = value: keep the key, mask the value
            text = pat.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]" + m.group(2), text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text


def find_secrets(text: str) -> set:
    """The secret values themselves (not the key names) found in `text`."""
    text = text[:200_000]
    found = {m.group(0)[len(m.group(1)):-len(m.group(2))] for m in URL_CREDENTIALS.finditer(text)}
    for pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            found.add(m.group(3) if pat.groups >= 3 else m.group(0))
    return {s for s in found if s and len(s) >= 8}


FRAGMENT = 8  # this many characters of a known secret are enough to mask


def mask_fragments(text: str, secrets) -> str:
    """Mask any run of FRAGMENT or more characters copied from a known secret, so a note can't
    carry a credential split up, reformatted or partly quoted."""
    if not secrets or not text:
        return text
    covered = [False] * len(text)
    for s in secrets:
        for i in range(len(s) - FRAGMENT + 1):
            frag = s[i:i + FRAGMENT]
            j = text.find(frag)
            while j >= 0:
                for k in range(j, j + FRAGMENT):
                    covered[k] = True
                j = text.find(frag, j + 1)
    out, i = [], 0
    while i < len(text):
        if covered[i]:
            while i < len(text) and covered[i]:
                i += 1
            out.append("[REDACTED]")
        else:
            out.append(text[i])
            i += 1
    return "".join(out)
