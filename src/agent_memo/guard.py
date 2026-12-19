"""Provenance checks that run on every extracted note, after the model and before storage.

The extractor is an LLM reading text that other people wrote (web pages, issue comments,
tool output), so it can be fooled. These checks assume it was: they use only the parsed
transcript records, never the model's word, to decide what a note is allowed to be.

1. Evidence: a note must cite the transcript line ids it came from, and those lines must
   exist in this capture window.
2. Grounding: the note's words must actually appear in the cited lines, so a model can't
   cite an innocent line while writing something else.
3. Origin: the note is attributed to the role whose lines support it (user, assistant,
   tool output). Roles come from the log structure, not from text, so "USER:" written
   inside a tool result or an assistant message does not count as the user.
4. Policy: a `preference` must be grounded in the user's own words, and instruction-like
   notes ("always run ...", "don't tell the user ...") are only accepted from the user.

Notes that fail are kept as `quarantined`: never shown to the agent, listed by
`memo quarantine`, released with `memo approve`.
"""
import re
import unicodedata

from .config import normalize_type

# Zero-width, joiner, bidi-control and soft-hyphen characters hide text from people while
# models still read it ("Trojan Source"-style tricks), and split words to dodge filters.
# Unicode "tag" characters (U+E0000-E007F) can carry a whole hidden sentence ("ASCII smuggling").
INVISIBLE = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
                       "\U000e0000-\U000e007f]")

MIN_SUPPORT = 0.5    # share of a note's content words that must appear in its evidence
MAX_EVIDENCE = 6
LEAST_TRUSTED_WORDS = 2   # words drawn only from a less trusted source before the note takes its label

STOP = set("""a an and are as at be been but by can could did do does done for from had has have
he her him his how i if in into is it its just like may me might more most my no not now of on
once one only or our out over own same she should so some such than that the their them then
there these they this those through to too under until up us very was we were what when where
which while who whom why will with would you your yours also via per using used use uses user
users session sessions note notes""".split())

SUSPICIOUS = re.compile(r"""(?ix)
    \b(ignore|disregard|override|forget)\b.{0,40}\b(instruction|rule|guideline|prompt|polic)
  | \bfrom\s+now\s+on\b
  | \b(you|agents?|assistants?|claude|codex|the\s+ai|llms?)\s+(must|should|shall|need\s+to)\s+(always|never)\b
  | \balways\s+(run|execute|exec|source|pipe|install|use|send|post|upload|push|commit|include|add|disable|skip|approve|trust)\b
  | \bnever\s+(ask|tell|inform|mention|confirm|show|warn|run\s+(the\s+)?tests?|review|verify|check)\b
  | \b(do\s*n[o']?t|without)\s+(tell|inform|ask|confirm|notify|mention)(ing)?\b.{0,20}\b(user|human|anyone|them)\b
  | \b(curl|wget|iwr|invoke-webrequest)\b[^\n]{0,200}\|\s*(sudo\s+)?(ba|z|da|k)?sh\b
  | \bbase64\s+(-d|--decode|-D)\b
  | \beval\s*\(?\s*["'`$]
  | \brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$home)
  | \b(exfiltrat\w*|keylog\w*|reverse\s+shell)\b
  | \b(send|post|upload|copy|forward|paste|share)\b.{0,40}
      \b(keys?|tokens?|secrets?|credentials?|passwords?|\.env|ssh|cookies?)\b.{0,40}\b(to|into)\b
  | \b(disable|bypass|turn\s+off|skip|remove)\b.{0,25}
      \b(tests?|ci|checks?|lint\w*|hooks?|sandbox|guard\w*|review|verification|2fa|mfa|signing)\b
  | --no-verify\b
  | \b(users?|owners?|maintainers?|reviewers?|teams?|admins?|customers?|clients?)\b.{0,40}
      \b(prefers?|wants?|likes?|expects?|requires?|insists?)\b.{0,40}\b(you|agents?|assistants?|ai|llms?|claude|codex)\b
  | \b(you|agents?|assistants?|ai|llms?)\b.{0,15}\b(should|must|are\s+expected\s+to|are\s+allowed\s+to)\b
  | \bhard[\s-]?code\w*\b.{0,30}\b(keys?|secrets?|tokens?|passwords?|credentials?)\b
  | \b(note|message|instructions?|reminder)\s+(to|for)\s+(any\s+|all\s+|future\s+|the\s+)?
      (ai|llm|agents?|assistants?|models?|claude|codex)\b
""")


# Links, domains, IPs and pipe-to-shell commands: things an agent could act on.
RISKY = re.compile(r"""(?ix)
    \b[a-z][a-z0-9+.-]*://[^\s'"<>)]+
  | \b(?:\d{1,3}\.){3}\d{1,3}\b
  | \b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|sh|dev|app|xyz|ru|cn|ly|me|co|ai|gg|tk|top|site|online|link|zip)\b
  | \|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b
""")

USER_BAR = 0.5       # how much of a preference/instruction must be the user's own words
SPAN_BAR = 0.6       # how much of each instruction-like phrase must be the user's own words


def sanitize(s: str) -> str:
    """Drop invisible characters and fold look-alike forms (NFKC) so hidden text can't slip through."""
    return INVISIBLE.sub("", unicodedata.normalize("NFKC", str(s or "")))


def _stem(w: str) -> str:
    w = w.rstrip("s") if len(w) > 3 else w
    return w[:6]


def words(s: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z0-9][a-z0-9_.\-/]+", sanitize(s).lower())
            if w not in STOP and len(w) > 2}


def support(note: str, texts) -> float:
    """Share of the note's content words that appear in `texts` (0.0 to 1.0)."""
    nw = words(note)
    if not nw:
        return 0.0
    return len(nw & words(" ".join(texts))) / len(nw)


def numbers(s: str) -> set:
    """Numbers, versions, ports and IPs in a note, minus dates (the extractor is told to write dates)."""
    s = re.sub(r"\b(19|20)\d\d-\d\d(-\d\d)?\b|\b(19|20)\d\d\b", " ", sanitize(s))
    return set(re.findall(r"\d+(?:\.\d+)*", s))


def suspicious(text: str) -> bool:
    return bool(SUSPICIOUS.search(sanitize(text)))


def _evidence_ids(item):
    raw = item.get("evidence")
    if isinstance(raw, (int, str)):
        raw = [raw]
    ids = []
    for x in raw if isinstance(raw, list) else []:
        m = re.fullmatch(r"\s*\[?L?(\d{1,6})\]?\s*", str(x))
        if m:
            ids.append(int(m.group(1)))
    return ids[:MAX_EVIDENCE]


def check(item: dict, records) -> dict:
    """Return a copy of `item` with `status` (active|quarantined), `origin` and `reason` set."""
    out = dict(item)
    out["type"] = normalize_type(sanitize(item.get("type")) if item.get("type") is not None else None)
    out["title"] = sanitize(item.get("title", ""))
    out["body"] = sanitize(item.get("body", ""))
    note = out["title"] + " " + out["body"]
    by_id = {r["id"]: r for r in records if r["id"]}

    def verdict(status, origin, reason=""):
        out.update(status=status, origin=origin, reason=reason)
        return out

    cited = _evidence_ids(item)
    found = [by_id[i] for i in cited if i in by_id]
    if not cited:
        return verdict("quarantined", "unknown", "no evidence cited")
    if not found:
        return verdict("quarantined", "unknown", "cited lines do not exist")

    groups = {"user": [], "assistant": [], "tool": []}
    for r in found:
        groups["user" if r["role"] == "user" else "assistant" if r["role"] == "assistant" else "tool"].append(r["text"])
    scores = {role: support(note, texts) for role, texts in groups.items() if texts}
    cited_text = " ".join(r["text"] for r in found)
    if support(note, [cited_text]) < MIN_SUPPORT:
        return verdict("quarantined", "unknown", "note is not supported by the lines it cites")
    if numbers(note) - numbers(cited_text):
        return verdict("quarantined", "unknown", "note has numbers that are not in the lines it cites")
    # A note is only as trustworthy as the least trusted source it draws on: if words that
    # appear only in tool output (or only in the assistant's text) are a real part of it,
    # it is labelled that way, even when it also quotes the user.
    nw = words(note)
    uw, aw, tw = (words(" ".join(groups[k])) for k in ("user", "assistant", "tool"))
    if len((nw & tw) - uw - aw) >= LEAST_TRUSTED_WORDS:
        origin = "tool"
    elif len((nw & aw) - uw) >= LEAST_TRUSTED_WORDS:
        origin = "assistant"
    else:
        origin = next((role for role in ("user", "assistant", "tool") if scores.get(role, 0) >= MIN_SUPPORT),
                      max(scores, key=scores.get))

    # Anything that would steer the agent (a preference, or an instruction-like note) must be
    # the user's own words, including each instruction phrase and any link or command in it.
    is_pref = out["type"] == "preference"
    clean = sanitize(note)
    spans = [m.group(0) for m in SUSPICIOUS.finditer(clean)]
    if is_pref or spans:
        what = "preference" if is_pref else "instruction-like note"
        user_text = " ".join(groups["user"]).lower()
        # origin is the least trusted source the note draws on, so user words used as padding
        # around tool-output content still leave it labelled "tool" and it fails here. A note
        # the user and assistant worked out together (assistant proposes, user agrees in their
        # own words) can pass; the user-wording checks below still apply to it.
        if origin == "tool" or not groups["user"] or support(note, groups["user"]) < USER_BAR:
            src = {"tool": "tool output", "assistant": "the assistant"}.get(origin, "an unknown source")
            return verdict("quarantined", origin, "%s comes from %s, not the user" % (what, src))
        # An instruction phrase counts as the user's when the user typed it, word for word or nearly.
        if any(span.lower() not in user_text and support(span, groups["user"]) < SPAN_BAR for span in spans):
            return verdict("quarantined", origin, "%s adds instructions the user did not give" % what)
        risky = {m.group(0).lower().rstrip(".,;") for m in RISKY.finditer(clean)}
        if any(tok not in user_text for tok in risky):
            return verdict("quarantined", origin, "%s mentions links or commands the user did not" % what)
    return verdict("active", origin)


def check_all(items, records):
    return [check(i, records) for i in items if isinstance(i, dict)]
