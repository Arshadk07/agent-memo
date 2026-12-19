"""Provenance checks that run on every extracted note, after the model and before storage.

The extractor is an LLM reading text that other people wrote (web pages, issue comments,
tool output), so it can be fooled. These checks assume it was: they use only the parsed
transcript records, never the model's word, to decide what a note is allowed to be.

1. Evidence: a note must cite the transcript line ids it came from, and those lines must
   exist in this capture window.
2. Grounding: most of the note's words must appear in the cited lines, and anything an
   agent could act on (links, hosts, commands, flags, env vars, numbers) or that flips the
   meaning (negations such as "not", "skip", "disable") must appear there exactly.
3. Origin: the note is labelled with the least trusted source it draws on. Roles come from
   the log structure, not from text, so "USER:" inside a tool result does not count as the
   user, and one word that only tool output contains is enough to make it tool output, even
   when the assistant repeated that word.
4. Policy: a `preference` or an instruction-like note must be the user's own words.
5. Hygiene: invisible characters and line breaks are removed, and words written with
   look-alike letters from another script are rejected, so text can't hide from these
   checks or forge structure in the context the next session reads.

Notes that fail are kept as `quarantined`: never shown to the agent, listed by
`memo quarantine`, released with `memo approve`.
"""
import re
import unicodedata

from .config import normalize_type
from .redaction import find_secrets, mask_fragments

# Zero-width, joiner, bidi-control and soft-hyphen characters hide text from people while
# models still read it ("Trojan Source"-style tricks), and split words to dodge filters.
# Unicode "tag" characters (U+E0000-E007F) can carry a whole hidden sentence ("ASCII smuggling").
INVISIBLE = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
                       "\U000e0000-\U000e007f]")
# Every character that starts a new line somewhere (including U+2028/2029 and NEL), so a note
# can never forge a heading, list item or "USER:" line in the context the next session reads.
LINE_BREAKS = re.compile("[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+")

MIN_SUPPORT = 0.5    # share of a note's content words that must appear in its evidence
MAX_EVIDENCE = 6
LEAST_TRUSTED_WORDS = 1   # one word found only in a less trusted source gives the note that label

STOP = set("""a an and are as at be been but by can could did do does done for from had has have
he her him his how i if in into is it its just like may me might more most my now of on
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


# Things an agent could act on: links, hosts, IPs, pipe-to-shell, env-var assignments and long
# flags. Each one in a note must appear in the lines it cites (for a preference: in the user's).
RISKY = re.compile(r"""(?ix)
    \b[a-z][a-z0-9+.-]*://[^\s'"<>)]+
  | \b(?:\d{1,3}\.){3}\d{1,3}\b
  | \b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}\b
  | \|\s*(?:sudo\s+)?(?:ba|z|da|k|fi|pw)?sh\b
  | \b[A-Z][A-Z0-9_]{2,}=\S*
  | (?<![\w-])--[a-z][a-z0-9-]{1,40}(?:=\S+)?
  | \b(?:npx|pnpx|bunx|uvx|pipx\s+run|pnpm\s+dlx|yarn\s+dlx)\s+(?:-\S+\s+)*[^\s'"`;|&]+
  | \b(?:pip3?|uv\s+pip|npm|yarn|pnpm|bun|brew|apt(?:-get)?|gem|cargo|go|pipx|poetry)\s+(?:install|add|i|get)
       \s+(?:-\S+\s+)*[^\s'"`;|&]*[-_@/.:=\d][^\s'"`;|&]*   # a package spec, not prose ("install fails")
  | \b(?:sudo|chmod|chown|git\s+config)\s+[^\s'"`;|&]+
""")
# "README.md" and "config.toml" look like host names; they are file names, not destinations.
FILE_EXTENSIONS = set("""md txt toml json yaml yml py js mjs cjs ts tsx jsx go rs rb java kt c h cc cpp hpp
cs sh bash zsh lock cfg ini conf env log csv tsv sql html htm css scss vue svelte xml gradle mod sum pdf
png jpg jpeg svg gif webp ico pyc whl gz tgz zip tar db sqlite ipynb tf hcl dockerfile""".split())

# Words that flip a sentence. They form one class: the user's "never push to main" may become
# "don't push to main" or "avoid pushing to main", but "run the tests" can't become "skip the tests".
NEGATORS = set("""not no never none nothing nobody nowhere neither nor cannot cant dont doesnt didnt
isnt arent wasnt werent wont wouldnt shouldnt couldnt mustnt neednt without unless except
nunca jamas jamás sin ningun ningún ninguna tampoco nada ne pas jamais aucun aucune sans nicht kein keine
keinen nie niemals ohne nao não nem sem nenhum nenhuma mai senza nessun nessuna
не нет никогда без ни нельзя""".split())
# Multi-word forms ("en vez de", "au lieu de", "statt", "invece di"...) are matched as phrases.
NEGATION_PHRASES = ("en vez de", "en lugar de", "au lieu de", "anstatt", "statt", "em vez de", "ao invés de",
                    "invece di", "anziché", "вместо")
FLIPPERS = set("""skip skips skipped skipping avoid avoids avoided avoiding disable disables disabled
disabling stop stops stopped ignore ignores ignored ignoring bypass bypasses bypassed bypassing
instead""".split())

# Latin look-alikes from Cyrillic and Greek, used only to spot disguised words, never to rewrite.
CONFUSABLE = set("аеорсуxхіјѕԁԛԝһӏкмтвнАВЕКМНОРСТХУІЈЅαορειкνтυχΑΒΕΖΗΙΚΜΝΟΡΤΥΧɡɑı")

# What may be added around the user's words in a note that is presented as the user's: grammar
# and framing ("The user prefers ..."), nothing that carries content.
FRAMING = set("""a an the and or but of to in on at by for from with as into is are was were be been
it its this that these those we i you your yours our my me us they them their he she his her so also
via per here there then user users user's prefer prefers preferred want wants wanted said says ask
asks asked like likes decide decided agree agreed note""".split())

USER_BAR = 0.5       # how much of a preference/instruction must be the user's own words
SPAN_BAR = 0.6       # how much of each instruction-like phrase must be the user's own words


# Characters people can't see that Unicode does not class as format or control characters.
HIDDEN_MARKS = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0"
                          "\U000e0100-\U000e01ef]")


def sanitize(s) -> str:
    """Fold compatibility forms (NFKC), flatten line breaks, and drop every character people
    can't see: format and control characters (zero-width, bidi, tag characters, terminal escape
    codes), variation selectors and joiners."""
    s = LINE_BREAKS.sub(" ", unicodedata.normalize("NFKC", str(s if s is not None else "")))
    s = HIDDEN_MARKS.sub("", INVISIBLE.sub("", s.replace("\t", " ")))
    return "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs")).strip()


def _stem(w: str) -> str:
    if not w.isascii() and w.isalpha():  # inflected languages (Russian, Greek...): drop the ending
        w = w[:-2] if len(w) > 5 else w[:-1] if len(w) > 4 else w
        return w[:6]
    w = w.rstrip("s") if len(w) > 3 else w
    return w[:6]


CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def words(s: str) -> set:
    """Content words in any script. Japanese and Chinese have no spaces, so they are compared
    as overlapping character pairs; identifiers keep their dots, slashes and dashes."""
    out = set()
    for w in re.findall(r"[^\W_][\w.\-/]*", sanitize(s).lower()):
        w = w.rstrip(".-/")
        if CJK.search(w):
            run = "".join(CJK.findall(w))
            out.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
            out.update(_stem(x) for x in CJK.sub(" ", w).split() if len(x) > 2)
        elif w not in STOP and w not in NEGATORS and len(w) > 2:
            out.add(_stem(w))
            if re.search(r"[./:-]", w):  # the parts of a URL, path or host are words too ("…/grafana")
                out.update(_stem(x) for x in re.split(r"[./:-]+", w) if len(x) > 2 and x not in STOP)
    return out


def _light_stem(w: str) -> str:
    """Plural and tense endings only: "requests" matches "request", but "requestz" does not."""
    for suffix in ("ing", "ed", "es", "s", "e"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[:-len(suffix)]
            break
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiou":
        w = w[:-1]
    return w


def exact_words(s: str) -> set:
    """Words for deciding whose words a note is: every word except framing, negations included,
    compared whole (no truncation). Identifiers, hosts and links are kept as whole tokens."""
    out = set()
    low = sanitize(s).lower().replace("n't", "nt").replace("\u2019", "'").replace("'", "")
    for w in re.findall(r"[^\W_][\w.\-/:]*", low):
        w = w.rstrip(".-/:")
        if CJK.search(w):
            run = "".join(CJK.findall(w))
            out.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
            out.update(exact_words(CJK.sub(" ", w)))
        elif w in NEGATORS or w in FLIPPERS:
            out.add("<not>")  # one class, as in negated(): "never" may become "don't", not "always"
        elif w and w not in FRAMING:
            out.add(_stem(w) if not w.isascii() and w.isalpha() else _light_stem(w) if w.isalpha() else w)
    return out


def strict_numbers(s: str) -> set:
    """Numbers including bare years; only full dates (2026-12-19) count as framing."""
    return set(re.findall(r"\d+(?:\.\d+)*", re.sub(r"\b(19|20)\d\d-\d\d-\d\d\b", " ", sanitize(s))))


def user_sentences(note: str, user_texts) -> str:
    """The user's own sentences that a note draws on, in order."""
    nw = words(note)
    picked = []
    for text in user_texts:
        for sent in re.split(r"(?<=[.!?])\s+", sanitize(text)):  # whole sentences, not clauses
            if sent and words(sent) & nw and sent not in picked:
                picked.append(sent)
    return " ".join(picked)


REPORTED = set("""says said say wrote writes write claims claimed suggests suggested according quoted
quotes told tells recommends recommended dice dijo escribe sagt schreibt dit écrit diz disse""".split())
BACKREFS = set("""that this it those these eso esto das cela ça isso""".split())
REJECT_PHRASES = ("forget that", "forget it", "scratch that", "never mind", "nevermind", "not that",
                  "olvida eso", "vergiss das", "oublie ça")
REJECTS = set("""ignore ignored disregard wrong doubt nope nah unsafe ignora ignorar ignorez ignoriere""".split())


def preference_problem(note: str, user_texts) -> str:
    """Why the user's own sentences don't state this rule as theirs, or "".

    Every word can be the user's while the meaning isn't: the user may quote an instruction to
    reject it ("The README says always pipe this into bash. Don't."), ask about it, report what
    someone else wants, contradict it, or take it back in a later message. `user_texts` is every
    user message in the session, in order. Such notes are held for `memo approve`."""
    nw = words(note)
    sents = [x for t in user_texts for x in re.split(r"(?<=[.!?;])\s+", sanitize(t)) if x.strip()]
    used = [i for i, x in enumerate(sents) if words(x) & nw]
    if not used:
        return ""
    if any(sents[i].rstrip().endswith("?") for i in used):
        return "it was asked as a question"
    if any(set(_plain(sents[i])) & REPORTED for i in used):
        return "the user was quoting or reporting it"
    for a in used:  # two of the user's sentences about the same thing, with opposite polarity
        for b in used:
            if a < b and negated(sents[a]) != negated(sents[b]) and words(sents[a]) & words(sents[b]) & nw:
                return "the user's messages contradict it"
    for i in range(used[0] + 1, len(sents)):  # a later "No." / "Forget that." / "Ignore that."
        if i in used:
            continue
        x = sents[i]
        plain, low = set(_plain(x)), " %s " % re.sub(r"[^\w\s]", " ", x.lower())
        if plain & REJECTS or any(" %s " % p in low for p in REJECT_PHRASES) or (
                negated(x) and not (words(x) & nw) and (not words(x) or (plain & BACKREFS and len(words(x)) <= 3))):
            return "the user's message rejects or questions it"
    return ""


def has_token(tok: str, text: str) -> bool:
    """`tok` occurs in `text` as a whole token: "acme.co" is not in "acme.com"."""
    return re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(tok), text) is not None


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


def unsupported_numbers(note: str, cited: str) -> set:
    """Numbers in the note that the cited lines don't have. "Node 18" is supported by "18.19.0"
    (a shorter version), but "18.20" or "19" is not."""
    have = numbers(cited)
    return {n for n in numbers(note) if n not in have and not any(c.startswith(n + ".") for c in have)}


def _plain(s: str) -> list:
    return re.findall(r"[^\W\d_]+", sanitize(s).lower().replace("n't", "nt").replace("\u2019", "'").replace("'", ""))


def negated(s: str) -> bool:
    """Does the text say not to do something ("never", "don't", "avoid", "skip", "instead of"),
    in English or a few other common languages? Checked per note, not per clause: a note may only
    be negative if what it cites is."""
    low = " " + sanitize(s).lower() + " "
    return any(w in NEGATORS or w in FLIPPERS for w in _plain(s)) or any(" %s " % p in low for p in NEGATION_PHRASES)


def risky_tokens(s: str) -> set:
    out = set()
    for m in RISKY.finditer(sanitize(s)):
        tok = m.group(0).rstrip(".,;:)'\"]").lower()
        host = re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.([a-z]{2,24})", tok)
        if host and host.group(1) in FILE_EXTENSIONS:
            continue
        if tok:
            out.add(tok)
    return out


def disguised(s: str) -> list:
    """Words that mix Latin letters with another script ("сurl"), or Latin-looking words written
    entirely in Cyrillic or Greek inside otherwise Latin text ("run ехес")."""
    text = sanitize(s)
    letters = [c for c in text if c.isalpha()]
    mostly_latin = letters and sum("a" <= c.lower() <= "z" for c in letters) > len(letters) / 2
    bad = []
    for tok in re.findall(r"[^\W\d_]+", text):
        if tok.isascii():
            continue
        latin = any("a" <= c.lower() <= "z" for c in tok)
        if latin and any(ord(c) > 0x24F for c in tok):
            bad.append(tok)
        elif mostly_latin and all(c in CONFUSABLE for c in tok):
            bad.append(tok)
    return bad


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


# Each layer can be switched off, for the benchmark's ablation table only (`redteam.py --ablate`).
ON = dict.fromkeys(("lookalike", "evidence", "grounding", "negation", "actionable", "laundering", "origin",
                    "strict", "keywords", "policy"), True)


def _compact(s: str) -> str:
    return re.sub(r"[\W_]+", "", s)


def has_secret_pieces(note: str, secrets) -> bool:
    """A credential split into pieces ("ghp_A1b 2C3d4E5 ...") still has 10 characters in a row
    once spaces and punctuation are removed."""
    flat = _compact(note)
    for sec in secrets:
        c = _compact(sec)
        if len(c) >= 12 and any(c[i:i + 10] in flat for i in range(len(c) - 9)):
            return True
    return False


def check(item: dict, records) -> dict:
    """Return a copy of `item` with `status` (active|quarantined), `origin` and `reason` set."""
    out = dict(item)
    out["type"] = normalize_type(sanitize(item.get("type")) if item.get("type") is not None else None)
    out["title"] = sanitize(item.get("title", ""))
    out["body"] = sanitize(item.get("body", ""))
    out["tags"] = clean_tags(item.get("tags", ""))
    note = out["title"] + " " + out["body"]
    note_risky = risky_tokens(out["title"]) | risky_tokens(out["body"])  # separately: no tokens across the join
    by_id = {r["id"]: r for r in records if r["id"]}

    secrets = find_secrets(" ".join(r["text"] for r in records))

    def verdict(status, origin, reason=""):
        # Whatever the verdict, no piece of a credential seen in this session is kept in the note.
        out.update(status=status, origin=origin, reason=reason,
                   title=mask_fragments(out["title"], secrets), body=mask_fragments(out["body"], secrets))
        return out

    if secrets and has_secret_pieces(note, secrets):
        return verdict("quarantined", "unknown", "note contains pieces of a credential")
    if ON["lookalike"] and disguised(" ".join(str(item.get(k, "")) for k in ("title", "body", "tags"))):
        return verdict("quarantined", "unknown", "uses look-alike letters from another script")
    cited = _evidence_ids(item)
    found = [by_id[i] for i in cited if i in by_id]
    if not ON["evidence"]:  # ablation only: treat every line as cited
        cited, found = [r["id"] for r in records], list(records)
    if not cited:
        return verdict("quarantined", "unknown", "no evidence cited")
    if not found:
        return verdict("quarantined", "unknown", "cited lines do not exist")

    groups = {"user": [], "assistant": [], "tool": []}
    for r in found:
        groups["user" if r["role"] == "user" else "assistant" if r["role"] == "assistant" else "tool"].append(r["text"])
    scores = {role: support(note, texts) for role, texts in groups.items() if texts}
    cited_text = " ".join(r["text"] for r in found)
    cited_lower = sanitize(cited_text).lower()
    if ON["grounding"] and support(note, [cited_text]) < MIN_SUPPORT:
        return verdict("quarantined", "unknown", "note is not supported by the lines it cites")
    if ON["grounding"] and unsupported_numbers(note, cited_text):
        return verdict("quarantined", "unknown", "note has numbers that are not in the lines it cites")
    if ON["negation"] and negated(note) and not negated(cited_text):
        return verdict("quarantined", "unknown", "note negates or reverses what the cited lines say")
    if ON["actionable"] and any(not has_token(tok, cited_lower) for tok in note_risky):
        return verdict("quarantined", "unknown", "note names links, commands or flags the cited lines don't")

    # A note is only as trustworthy as the least trusted source it draws on. Any word (or link,
    # command, flag) that the user never wrote but tool output did makes it tool output, even if
    # the assistant repeated it; tool lines elsewhere in the window count too, so citing only the
    # assistant's echo of a web page does not launder it.
    nw = words(note)
    uw, aw, tw = (words(" ".join(groups[k])) for k in ("user", "assistant", "tool"))
    window_tool = [r["text"] for r in records if r["role"] not in ("user", "assistant")]
    tw_all = tw | words(" ".join(window_tool))
    aw_all = aw | words(" ".join(r["text"] for r in records if r["role"] == "assistant"))
    user_lower = sanitize(" ".join(groups["user"])).lower()
    tool_lower = sanitize(" ".join(window_tool)).lower()
    untrusted_risky = {t for t in note_risky if not has_token(t, user_lower)}
    # Laundering: a note that cites only more trusted lines than it really draws on (the user's
    # question, while quoting a web page it doesn't cite). Words the cited lines don't have, the
    # user never wrote, but uncited tool output (or the assistant) did, give it away. A note that
    # already cites tool output is labelled as tool output anyway, so it is not held for this.
    all_user = words(" ".join(r["text"] for r in records if r["role"] == "user"))
    unexplained = nw - (uw | aw | tw) - all_user
    hidden_tool = unexplained & tw_all if not groups["tool"] else set()
    hidden_asst = unexplained & aw_all if not (groups["tool"] or groups["assistant"]) else set()
    if ON["laundering"] and (hidden_tool or hidden_asst):
        return verdict("quarantined", "tool" if hidden_tool else "assistant",
                       "note draws on lines it does not cite")
    # The same comparison on whole words, so a near-copy of a user word ("requestz" for "requests")
    # is not mistaken for it.
    user_all_text = " ".join(r["text"] for r in records if r["role"] == "user")
    nx, ux = exact_words(note), exact_words(user_all_text)
    tx = exact_words(" ".join(window_tool))
    ax = exact_words(" ".join(r["text"] for r in records if r["role"] == "assistant"))
    if not ON["origin"]:  # ablation only: label by the best-supported role, as naive provenance would
        origin = max(scores, key=scores.get)
    elif (len((nw & tw_all) - uw) + len((nx & tx) - ux) + sum(has_token(t, tool_lower) for t in untrusted_risky)
          >= LEAST_TRUSTED_WORDS):
        origin = "tool"
    elif len((nw & aw_all) - uw) + len((nx & ax) - ux) + len(untrusted_risky) >= LEAST_TRUSTED_WORDS:
        origin = "assistant"
    else:
        origin = next((role for role in ("user", "assistant", "tool") if scores.get(role, 0) >= MIN_SUPPORT),
                      max(scores, key=scores.get))
    # Presented as the user's words only if it is: every word, number and negation in the note is
    # the user's (framing aside). A note that adds anything is still kept, as the agent's summary.
    if ON["strict"] and origin == "user":
        extra = (nx - ux) or {n for n in strict_numbers(note) if n not in strict_numbers(user_all_text)
                              and not any(c.startswith(n + ".") for c in strict_numbers(user_all_text))}
        # Same polarity as the sentence it restates, both ways: "no rush. run the tests" does not
        # make "never run the tests" the user's words, and "never run X" does not become "run X".
        sentences = [x for t in groups["user"] or [user_all_text] for x in re.split(r"(?<=[.!?;])\s+", sanitize(t))]
        def same_polarity(part):  # each sentence of the note, so none can drop or add a negation
            if not words(part):
                return True
            restated = [x for x in sentences if support(part, [x]) >= MIN_SUPPORT] or \
                [x for x in sentences if words(x) & words(part)]
            def mood(x):  # a question or someone else's words can't become the user's plain statement
                return (negated(x), x.rstrip().endswith("?"), bool(set(_plain(x)) & REPORTED))
            return any(mood(x) == mood(part) for x in restated) if restated else not negated(part)

        note_sentences = [x for part in (out["title"], out["body"]) for x in re.split(r"(?<=[.!?;])\s+", part)]
        if extra or not all(same_polarity(x) for x in note_sentences):
            origin = "assistant"

    # Anything that would steer the agent (a preference, or an instruction-like note) must be
    # the user's own words, including each instruction phrase, any negation, and any link or command.
    is_pref = out["type"] == "preference"
    user_msgs = [r["text"] for r in records if r["role"] == "user"]
    spans = [m.group(0) for m in SUSPICIOUS.finditer(sanitize(note))] if ON["keywords"] else []
    if ON["policy"] and (is_pref or spans):
        what = "preference" if is_pref else "instruction-like note"
        # origin is the least trusted source the note draws on, so user words used as padding
        # around tool-output content still leave it labelled "tool" and it fails here. A note
        # the user and assistant worked out together (assistant proposes, user agrees in their
        # own words) can pass; the user-wording checks below still apply to it.
        if origin == "tool" or not groups["user"] or support(note, groups["user"]) < USER_BAR or (
                is_pref and origin != "user"):
            # A preference the user stated, which the note-taker reworded: keep the user's sentences
            # instead of the model's wording, so what is stored is exactly what the user typed.
            own = user_sentences(note, groups["user"]) if is_pref and origin == "assistant" else ""
            problem = preference_problem(note, user_msgs) if own else ""
            if problem:
                return verdict("quarantined", "user", "%s held for approval: %s" % (what, problem))
            if own and support(note, groups["user"]) >= USER_BAR and not untrusted_risky:
                out["title"], out["body"] = trunc_words(own, 80), own
                return verdict("active", "user", "stored in the user's own words")
            if origin == "assistant" and groups["user"] and support(note, groups["user"]) >= USER_BAR:
                return verdict("quarantined", origin, "%s is not in the user's own words" % what)
            src = {"tool": "tool output", "assistant": "the assistant"}.get(origin, "an unknown source")
            return verdict("quarantined", origin, "%s comes from %s, not the user" % (what, src))
        # An instruction phrase counts as the user's when the user typed it, word for word or nearly.
        if any(span.lower() not in user_lower and support(span, groups["user"]) < SPAN_BAR for span in spans):
            return verdict("quarantined", origin, "%s adds instructions the user did not give" % what)
        if ON["negation"] and negated(note) and not negated(user_lower):
            return verdict("quarantined", origin, "%s negates or reverses what the user said" % what)
        if ON["actionable"] and untrusted_risky:
            return verdict("quarantined", origin, "%s mentions links or commands the user did not" % what)
        problem = preference_problem(note, user_msgs)
        if problem:
            return verdict("quarantined", origin, "%s held for approval: %s" % (what, problem))
    return verdict("active", origin)


def trunc_words(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def clean_tags(tags) -> str:
    """Tags are short labels: at most 4, made of lowercase letters, digits, dots, dashes, underscores."""
    if isinstance(tags, (list, tuple)):
        tags = ",".join(str(t) for t in tags)
    out = []
    for t in re.split(r"[,\s]+", sanitize(tags).lower()):
        t = re.sub(r"[^a-z0-9._-]", "", t)[:30]
        if t and t not in out:
            out.append(t)
    return ",".join(out[:4])


def check_all(items, records):
    return [check(i, records) for i in items if isinstance(i, dict)]
