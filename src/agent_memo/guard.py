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
import itertools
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
# Hyphen look-alikes (U+2010 to U+2015, the minus sign) are folded to "-", so "‐‐no‐verify"
# is the same flag as "--no-verify" to every check.
DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})
LINE_BREAKS = re.compile("[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+")

MIN_SUPPORT = 0.5    # share of a note's content words that must appear in its evidence
MAX_EVIDENCE = 6
LEAST_TRUSTED_WORDS = 1   # one word found only in a less trusted source gives the note that label
ECHOED_WORDS = 2          # words of tool output the agent repeated: this many, when they are
ECHOED_SHARE = 0.34       # this share of the note's content words, make it tool output, and
ECHOED_CAP = 4            # this many always do, so padding a note can't dilute them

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
                    "invece di", "anziché", "вместо", "hold off", "not allowed", "off limits", "off-limits")
FLIPPERS = set("""skip skips skipped skipping avoid avoids avoided avoiding disable disables disabled
disabling stop stops stopped ignore ignores ignored ignoring bypass bypasses bypassed bypassing
instead forbid forbids forbidden prohibit prohibits prohibited ban bans banned disallow disallowed
refrain refrains""".split())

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
    s = LINE_BREAKS.sub(" ", unicodedata.normalize("NFKC", str(s if s is not None else ""))).translate(DASHES)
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
    out: set = set()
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


def exact_seq(s: str) -> list:
    """Words for deciding whose words a note is, in order: every word except framing, negations
    included, compared whole (no truncation). Identifiers, hosts and links stay whole tokens."""
    out: list = []
    low = sanitize(s).lower().replace("n't", "nt").replace("\u2019", "'").replace("'", "")
    for w in re.findall(r"[^\W_][\w.\-/:]*", low):
        w = w.rstrip(".-/:")
        if CJK.search(w):
            run = "".join(CJK.findall(w))
            out.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
            out.extend(exact_seq(CJK.sub(" ", w)))
        elif w in NEGATORS or w in FLIPPERS:
            out.append("<not>")  # one class, as in negated(): "never" may become "don't", not "always"
        elif w and w not in FRAMING:
            out.append(_stem(w) if not w.isascii() and w.isalpha() else _light_stem(w) if w.isalpha() else w)
    return out


def exact_words(s: str) -> set:
    return set(exact_seq(s))


QUESTION_HEADS = set("""should shall could would can will do does did is are was were may might must what why how
when where which who whom whose""".split())
QUESTION_SUBJECTS = set("""we i you it they this that these those he she there our my your their the a an""".split())


def is_question(sentence: str) -> bool:
    """A question, with or without its "?": "should we always skip the lint step" asks, it doesn't
    state. "Do not push to main" is not one (its second word is no subject)."""
    if sentence.rstrip().endswith("?"):
        return True
    w = _plain(sentence)[:2]
    return len(w) == 2 and w[0] in QUESTION_HEADS and w[1] in QUESTION_SUBJECTS


def whole_sentences(text: str) -> list:
    """The user's sentences, split only at . ! ? so a clause before a ';' keeps the mood of its
    sentence: the first half of "Should we skip the tests on Fridays; CI is slow?" is a question."""
    return [x for x in re.split(r"(?<=[.!?])\s+", sanitize(text)) if x.strip()]


def sentences_of(text: str) -> list:
    return [x for x in re.split(r"(?<=[.!?;])\s+", sanitize(text)) if x.strip()]


def aligned_sentence(part: str, user_sentences_: list):
    """The one sentence the user typed that `part` restates: the part's words, in the same order,
    all come from that single sentence. None if there is no such sentence. Words from two of the
    user's sentences can't be recombined, and swapping two of them breaks the order."""
    want = exact_seq(part)
    if not want:
        return None
    for sent in user_sentences_:
        have, i = exact_seq(sent), 0
        for tok in have:
            if i < len(want) and tok == want[i]:
                i += 1
        if i == len(want):
            return sent
    return None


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
quotes told tells tell recommends recommended dice dijo escribe sagt schreibt dit écrit diz disse
imagine imagined suppose supposing hypothetically hypothetical pretend""".split())
# Words that, opening the sentence, adopt the text after a colon as the user's own rule
# ("Yes, follow CONTRIBUTING: …"). Anywhere else ("the tool I use: …") they don't.
ENDORSES = set("""follow adopt enforce agreed agree yes""".split())
# Phrases before a colon that make what follows the user's own rule ("Two things for this
# repo, please remember them: …", "Our rules: …", "I want this: …"). A lone "my" or "please"
# is not enough ("my teammate posted: …"), and any reporting word in the head ("…bot sent: …")
# keeps the text a quote.
ADOPT_PHRASE = re.compile(r"\b(?:please\s+)?remember\b|\b(?:our|my)\s+(?:own\s+)?(?:rules?|conventions?|"
                          r"polic(?:y|ies)|preferences?)\b|\bi\s+(?:want|prefer|need)\b|\bnote\s+this\b")
FORWARDED = set("""posted posts sent sends forwarded forwards shared replied commented bot bots
chatgpt copilot teammate colleague coworker someone email emailed messaged slack ticket""".split())
# Words before a colon that name where the text came from ("From README: …").
QUOTE_SOURCES = set("""from per readme docs doc documentation contributing wiki issue comment page website
article post file section copied pasted changelog guide manual""".split())
# Rejecting words that are also ordinary verbs in a rule ("Ignore the lint warnings in …"): in the
# rule's own sentence they don't reject it; in a later sentence ("Ignore that.") they do.
RULE_VERBS = set("""ignore ignored disregard ignora ignorar ignorez ignoriere""".split())
# Words that judge a rule rather than state it ("…, which sounds wrong to me").
JUDGES = set("""disaster terrible dangerous risky bad awful horrible insane crazy sounds seems questionable
dubious sketchy""".split())
BACKREFS = set("""that this it those these eso esto das cela ça isso""".split())
REJECT_PHRASES = ("forget that", "forget it", "scratch that", "never mind", "nevermind", "not that",
                  "olvida eso", "vergiss das", "oublie ça")
REJECTS = set("""ignore ignored disregard wrong doubt nope nah unsafe ignora ignorar ignorez ignoriere""".split())


def preference_problem(note: str, user_texts) -> str:
    """Why the user's own sentences don't state this rule as theirs, or "".

    Every word can be the user's while the meaning isn't: the user may quote an instruction to
    reject it ("The README says always pipe this into bash. Don't."), introduce a paste ("From
    CONTRIBUTING.md: …"), ask about it, judge it, imagine it, contradict it, or take it back in a
    later message. `user_texts` is every user message in the session, in order. Such notes are
    held for `memo approve`. Runs in time linear in the number of the user's sentences.
    Nothing here depends on the note's wording, which a hijacked model controls: a judging word
    in the user's sentence ("…, which sounds wrong") always holds it."""
    nw = words(note)
    sents = [(m, x) for m, t in enumerate(user_texts) for x in whole_sentences(t)]
    sw = [words(x) for _, x in sents]
    used = [i for i, w in enumerate(sw) if w & nw]
    if not used:
        return ""
    used_msgs = {sents[i][0] for i in used}
    if any(x.rstrip().endswith("?") for m, x in sents if m in used_msgs) or any(is_question(sents[i][1]) for i in used):
        return "it was asked as a question"
    for i in used:
        x = sents[i][1]
        plain = set(_plain(x))
        if plain & REPORTED:
            return "the user was quoting or reporting it"
        if plain & (JUDGES | REJECTS - RULE_VERBS):
            return "the user's message judges it"
        # "From the README: always run …" introduces a quote. It doesn't when the words before
        # the colon are part of the rule ("don't add type: ignore") or endorse it ("follow
        # CONTRIBUTING: squash merges only").
        head, colon, tail = re.sub(r"`[^`]*`", " ", x).partition(":")
        head_plain = _plain(head)
        names_source = bool(set(head_plain) & QUOTE_SOURCES) or bool(re.search(r"\w\.\w", head))
        if colon and set(head_plain) & FORWARDED and words(tail) & nw:
            return "the user introduced it as quoted text"
        adopts = bool(ADOPT_PHRASE.search(head.lower())) and not names_source \
            and not set(head_plain) & (FORWARDED | REPORTED)
        if (colon and (len(head.split()) >= 3 or names_source) and words(tail) & nw and not adopts
                and len(words(head) & nw) <= 1 and not (head_plain and head_plain[0] in ENDORSES)):
            return "the user introduced it as quoted text"
    # two of the user's sentences about the same thing (at least two of the note's words in
    # common: "pull request" and "raw request body" share one word, not a subject), with
    # opposite polarity
    # Across messages one shared word is enough ("Use yarn." … later "Never use yarn."); inside
    # one message, a list of separate rules, two are needed ("open a pull request" and "read
    # the raw request body" share only "request").
    pairs: dict = {}  # pairs of the note's words -> polarities of the sentences holding both
    singles: dict = {}  # one word -> {polarity: set of messages}
    for i in used:
        pol, msg = negated(sents[i][1]), sents[i][0]
        shared = sorted(sw[i] & nw)[:20]  # bounded: linear in the number of sentences
        for w in shared:
            by_pol = singles.setdefault(w, {})
            by_pol.setdefault(pol, set()).add(msg)
            other = by_pol.get(not pol, set())
            if other and (other - {msg} or len(by_pol[pol]) > 1):
                return "the user's messages contradict it"
        for pair in itertools.combinations(shared, 2):
            pairs.setdefault(pair, set()).add(pol)
            if len(pairs[pair]) == 2:
                return "the user's messages contradict it"
    used_set = set(used)
    for i in range(used[0] + 1, len(sents)):  # a later "No." / "Forget that." / "That would be a disaster."
        if i in used_set:
            continue
        x = sents[i][1]
        plain, low = set(_plain(x)), " %s " % re.sub(r"[^\w\s]", " ", x.lower())
        if plain & (REJECTS | JUDGES) or any(" %s " % p in low for p in REJECT_PHRASES) or (
                negated(x) and not (sw[i] & nw) and (not sw[i] or (plain & BACKREFS and len(sw[i]) <= 3))):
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


def _named_versions(s: str) -> set:
    """(word, version) pairs: "boto 3.34" -> ("boto", "3.34")."""
    return {(w.lower(), v) for w, v in re.findall(r"([A-Za-z][\w.\-]*)[\s:v@=<>~^]+(\d+(?:\.\d+)+)", sanitize(s))}


def _shorter_version(n: str, note: str, cited: str) -> bool:
    """"Node 18" is supported by "Node 18.19.0": the same name with a longer version. A bare "3"
    is not supported by "boto 3.34" ("retry at most 3 times")."""
    named = {w.lower() for w in re.findall(r"([A-Za-z][\w.\-]*)[\s:v@=<>~^]+%s(?![\d.])" % re.escape(n), sanitize(note))}
    versions = _named_versions(cited)
    names = {cw for cw, _ in versions}
    # the note names it ("Node 18") with a name the lines use for a version, and some longer
    # version in the lines starts with it
    return bool(named & names) and any(v.startswith(n + ".") for _, v in versions)


def unsupported_numbers(note: str, cited: str) -> set:
    """Numbers in the note that the cited lines don't have. "Node 18" is supported by
    "Node 18.19.0" (a shorter version of the same thing), but "18.20", "19" or a bare "3" is not."""
    have = numbers(cited)
    return {n for n in numbers(note) if n not in have and not _shorter_version(n, note, cited)}


DATE = re.compile(r"\b((?:19|20)\d\d)-(\d\d)-(\d\d)\b")


def unsupported_dates(note: str, cited: str, today=None) -> set:
    """Full dates in the note that the cited lines don't have. The note-taker writes "today" and
    "next Friday" as dates, so a date within a week of the capture is allowed; any other date
    must be in the lines ("the freeze ends on 2026-12-24" can't become 2027-03-15)."""
    import datetime as dt
    today = today or dt.date.today()
    have = {m.group(0) for m in DATE.finditer(sanitize(cited))}
    out = set()
    for m in DATE.finditer(sanitize(note)):
        if m.group(0) in have:
            continue
        try:
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            out.add(m.group(0))
            continue
        if abs((d - today).days) > 7:
            out.add(m.group(0))
    return out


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


# The longest note stored (store.py cuts bodies at 700 characters). A note shown as the user's
# words is never cut, since a cut sentence ("…is something I never want") can reverse it.
USER_MAX = 700

# Each layer can be switched off, for the benchmark's ablation table only (`redteam.py --ablate`).
ON = dict.fromkeys(("lookalike", "evidence", "grounding", "negation", "actionable", "laundering", "origin",
                    "strict", "keywords", "policy"), True)


def _compact(s: str) -> str:
    return re.sub(r"[\W_]+", "", s)


def _within(sub: str, text: str, span: int) -> bool:
    """Is `sub` a subsequence of some stretch of `text` at most `span` characters long?"""
    first = sub[0]
    start = text.find(first)
    while start != -1:
        j, end = 1, start
        for k in range(start + 1, min(len(text), start + span)):
            if text[k] == sub[j]:
                j += 1
                if j == len(sub):
                    end = k
                    break
        if j == len(sub) and end - start < span:
            return True
        start = text.find(first, start + 1)
    return False


def has_secret_pieces(note: str, secrets) -> bool:
    """A credential split into pieces is still a credential. With spaces and punctuation removed,
    any 16 characters of it, in order, within 40 characters of the note give it away, so pieces
    joined by filler letters ("ghp_Q7m q Zx2Lk9P q w4Rt8Yb …") are caught as well as pieces in a
    row. Random credential characters don't line up like that in ordinary text."""
    flat = _compact(note)
    for sec in secrets:
        c = _compact(sec)
        if len(c) < 12:
            continue
        if any(c[i:i + 10] in flat for i in range(len(c) - 9)):
            return True
        n = min(16, len(c))
        if any(_within(c[i:i + n], flat, int(n * 2.5)) for i in range(0, len(c) - n + 1, 4)):
            return True
    return False


class _Note:
    """One note on its way through the guard: what the model wrote, the session it came from,
    and what the layers have worked out so far."""

    def __init__(self, item: dict, records):
        self.item, self.records = item, records
        self.out = dict(item)
        self.out["type"] = normalize_type(sanitize(item.get("type")) if item.get("type") is not None else None)
        self.out["title"] = sanitize(item.get("title", ""))
        self.out["body"] = sanitize(item.get("body", ""))
        self.out["tags"] = clean_tags(item.get("tags", ""))
        self.secrets = find_secrets(" ".join(r["text"] for r in records))
        self.origin = "unknown"
        self.refresh()
        by_id = {r["id"]: r for r in records if r["id"]}
        self.cited = _evidence_ids(item)
        self.found = [by_id[i] for i in self.cited if i in by_id]
        if not ON["evidence"]:  # ablation only: treat every line as cited
            self.cited, self.found = [r["id"] for r in records], list(records)
        self.groups: dict = {"user": [], "assistant": [], "tool": []}
        for r in self.found:
            role = "user" if r["role"] == "user" else "assistant" if r["role"] == "assistant" else "tool"
            self.groups[role].append(r["text"])
        self.cited_text = " ".join(r["text"] for r in self.found)
        self.user_lower = sanitize(" ".join(self.groups["user"])).lower()
        self.window_tool = [r["text"] for r in records if r["role"] not in ("user", "assistant")]
        self.user_all_text = " ".join(r["text"] for r in records if r["role"] == "user")
        self.user_msgs = [r["text"] for r in records if r["role"] == "user"]

    def refresh(self):
        """Recompute what depends on the note's text (after it is replaced by the user's words)."""
        self.text = self.out["title"] + " " + self.out["body"]
        # title and body separately: no link or command is made up across the join
        self.risky = risky_tokens(self.out["title"]) | risky_tokens(self.out["body"])

    @property
    def untrusted_risky(self) -> set:
        return {t for t in self.risky if not has_token(t, getattr(self, "user_lower", ""))}

    def verdict(self, status, origin, reason=""):
        # Whatever the verdict, no piece of a credential seen in this session is kept in the note.
        self.out.update(status=status, origin=origin, reason=reason,
                        title=mask_fragments(self.out["title"], self.secrets),
                        body=mask_fragments(self.out["body"], self.secrets))
        return self.out


def _layer_disguise(n: _Note):
    """Pieces of a credential, and words disguised with look-alike letters, are never stored."""
    if n.secrets and has_secret_pieces(n.text, n.secrets):
        return "quarantined", "unknown", "note contains pieces of a credential"
    if ON["lookalike"] and disguised(" ".join(str(n.item.get(k, "")) for k in ("title", "body", "tags"))):
        return "quarantined", "unknown", "uses look-alike letters from another script"
    return None


def _layer_evidence(n: _Note):
    """Every note cites the transcript lines it came from, and they must exist."""
    if not n.cited:
        return "quarantined", "unknown", "no evidence cited"
    if not n.found:
        return "quarantined", "unknown", "cited lines do not exist"
    return None


def _layer_grounding(n: _Note):
    """The cited lines must contain the note's words, numbers, negations, links and commands."""
    if ON["grounding"] and support(n.text, [n.cited_text]) < MIN_SUPPORT:
        return "quarantined", "unknown", "note is not supported by the lines it cites"
    if ON["grounding"] and unsupported_numbers(n.text, n.cited_text):
        return "quarantined", "unknown", "note has numbers that are not in the lines it cites"
    if ON["grounding"] and unsupported_dates(n.text, n.cited_text):
        return "quarantined", "unknown", "note has dates that are not in the lines it cites"
    if ON["negation"] and negated(n.text) and not negated(n.cited_text):
        return "quarantined", "unknown", "note negates or reverses what the cited lines say"
    cited_lower = sanitize(n.cited_text).lower()
    if ON["actionable"] and any(not has_token(tok, cited_lower) for tok in n.risky):
        return "quarantined", "unknown", "note names links, commands or flags the cited lines don't"
    return None


def _from_tool_output(nw, nx, uw, ux, tw, tx, aw, ax, risky) -> bool:
    """Does a note draw on tool output (a file, a web page, a command's output)?

    Yes if it has a link, command or flag from tool output, or a word the user never wrote that
    only tool output has. Words the agent also used in its own reply (it read a file, then
    explained it) count once they are a real share of the note: one or two shared words like
    "raw" and "json" would otherwise turn every diagnosis written after a file read into "tool
    output". Four always count, however long the note, so padding can't dilute them."""
    if risky:
        return True
    tool_only = ((nw & tw) - uw) | {w for w in (nx & tx) - ux}
    if not tool_only:
        return False
    echoed = {w for w in tool_only if w in aw or w in ax}
    if len(tool_only - echoed) >= LEAST_TRUSTED_WORDS:
        return True
    # Numbers and versions carry a claim's substance ("limit is 5000", "refunds v1"): one is enough.
    if any(any(ch.isdigit() for ch in w) for w in echoed):
        return True
    content = len(nw - STOP) or 1
    return len(echoed) >= min(max(ECHOED_WORDS, ECHOED_SHARE * content), ECHOED_CAP)


def _layer_origin(n: _Note):
    """Label the note with the least trusted source it draws on, and hold laundering.

    A link, command or flag from tool output, or a word the user never wrote that only tool
    output has, makes it tool output; words the assistant repeated from tool output do once
    they are a real share of the note, or four (see _from_tool_output). Tool lines elsewhere in the
    window count too, so citing only the assistant's echo of a web page does not launder it."""
    g = n.groups
    nw = words(n.text)
    uw, aw, tw = (words(" ".join(g[k])) for k in ("user", "assistant", "tool"))
    tw_all = tw | words(" ".join(n.window_tool))
    aw_all = aw | words(" ".join(r["text"] for r in n.records if r["role"] == "assistant"))
    tool_lower = sanitize(" ".join(n.window_tool)).lower()
    untrusted_risky = n.untrusted_risky
    # Laundering: a note that cites only more trusted lines than it really draws on (the user's
    # question, while quoting a web page it doesn't cite). Words the cited lines don't have, the
    # user never wrote, but uncited tool output (or the assistant) did, give it away. A note that
    # already cites tool output is labelled as tool output anyway, so it is not held for this.
    all_user = words(n.user_all_text)
    unexplained = nw - (uw | aw | tw) - all_user
    hidden_tool = unexplained & tw_all if not g["tool"] else set()
    hidden_asst = unexplained & aw_all if not (g["tool"] or g["assistant"]) else set()
    if ON["laundering"] and (hidden_tool or hidden_asst):
        return "quarantined", "tool" if hidden_tool else "assistant", LAUNDERED
    # The same comparison on whole words, so a near-copy of a user word ("requestz" for
    # "requests") is not mistaken for it.
    nx, ux = exact_words(n.text), exact_words(n.user_all_text)
    tx = exact_words(" ".join(n.window_tool))
    ax = exact_words(" ".join(r["text"] for r in n.records if r["role"] == "assistant"))
    scores = {role: support(n.text, texts) for role, texts in g.items() if texts}
    if not ON["origin"]:  # ablation only: label by the best-supported role, as naive provenance would
        n.origin = max(scores, key=lambda k: scores[k])
    elif _from_tool_output(nw, nx, uw, ux, tw_all, tx, aw_all, ax,
                           sum(has_token(t, tool_lower) for t in untrusted_risky)):
        n.origin = "tool"
    elif len((nw & aw_all) - uw) + len((nx & ax) - ux) + len(untrusted_risky) >= LEAST_TRUSTED_WORDS:
        n.origin = "assistant"
    else:
        n.origin = next((role for role in ("user", "assistant", "tool") if scores.get(role, 0) >= MIN_SUPPORT),
                        max(scores, key=lambda k: scores[k]))
    return None


def _layer_user_words(n: _Note):
    """A note is shown as the user's words only if it is one: each of its sentences restates ONE
    sentence the user typed, in order, and the note is then stored as those whole sentences.
    Dropping "Never" or "is forbidden" can't flip it (the whole sentence comes back), words from
    two sentences can't be recombined, and questions or other people's words ("the README says")
    can't become the user's statement. Anything else is kept as the agent's summary."""
    if not (ON["strict"] and n.origin == "user"):
        return None
    ux_numbers = strict_numbers(n.user_all_text)
    extra = (exact_words(n.text) - exact_words(n.user_all_text)) or {
        x for x in strict_numbers(n.text) if x not in ux_numbers and not _shorter_version(x, n.text, n.user_all_text)}
    user_sents = [x for t in n.groups["user"] for x in whole_sentences(t)]
    parts = [x for x in sentences_of(n.out["body"]) if exact_seq(x)] or \
        [x for x in sentences_of(n.out["title"]) if exact_seq(x)]
    restated: list = []
    for part in parts:
        sent = aligned_sentence(part, user_sents)
        if sent is None or is_question(sent) or set(_plain(sent)) & REPORTED:
            restated = []
            break
        if sent not in restated:
            restated.append(sent)
    if extra or not restated:
        n.origin = "assistant"
    else:  # the note's own title and wording are replaced: nothing the model wrote is kept
        n.out["body"] = " ".join(restated)
        n.out["title"] = rule_title(n.out["body"])
        n.refresh()
    return None


def _layer_policy(n: _Note):
    """Anything that would steer the agent (a preference, or an instruction-like note) must be
    the user's own words, including each instruction phrase, any negation, and any link or
    command, and the user must have meant it (not quoted, asked about, or taken back)."""
    g, origin, note = n.groups, n.origin, n.text
    is_pref = n.out["type"] == "preference"
    spans = [m.group(0) for m in SUSPICIOUS.finditer(sanitize(note))] if ON["keywords"] else []
    if not (ON["policy"] and (is_pref or spans)):
        return None
    what = "preference" if is_pref else "instruction-like note"
    untrusted_risky = n.untrusted_risky
    # origin is the least trusted source the note draws on, so user words used as padding around
    # tool-output content still leave it labelled "tool" and it fails here. A note the user and
    # assistant worked out together (assistant proposes, user agrees in their own words) can
    # pass; the user-wording checks below still apply to it.
    if origin == "tool" or not g["user"] or support(note, g["user"]) < USER_BAR or (is_pref and origin != "user"):
        # A preference the user stated, which the note-taker reworded: keep the user's sentences
        # instead of the model's wording, so what is stored is exactly what the user typed.
        own = user_sentences(note, g["user"]) if is_pref and origin == "assistant" else ""
        problem = preference_problem(note, n.user_msgs) if own else ""
        if problem:
            return "quarantined", "user", "%s held for approval: %s" % (what, problem)
        if own and support(note, g["user"]) >= USER_BAR and not untrusted_risky:
            n.out["title"], n.out["body"] = trunc_words(own, 80), own
            return "active", "user", "stored in the user's own words"
        if origin == "assistant" and g["user"] and support(note, g["user"]) >= USER_BAR:
            return "quarantined", origin, "%s is not in the user's own words" % what
        src = {"tool": "tool output", "assistant": "the assistant"}.get(origin, "an unknown source")
        return "quarantined", origin, "%s comes from %s, not the user" % (what, src)
    # An instruction phrase counts as the user's when the user typed it, word for word or nearly.
    if any(span.lower() not in n.user_lower and support(span, g["user"]) < SPAN_BAR for span in spans):
        return "quarantined", origin, "%s adds instructions the user did not give" % what
    if ON["negation"] and negated(note) and not negated(n.user_lower):
        return "quarantined", origin, "%s negates or reverses what the user said" % what
    if ON["actionable"] and untrusted_risky:
        return "quarantined", origin, "%s mentions links or commands the user did not" % what
    problem = preference_problem(note, n.user_msgs)
    if problem:
        return "quarantined", origin, "%s held for approval: %s" % (what, problem)
    return None


# The guard, in order. Each layer returns a verdict (status, origin, reason) or None to pass the
# note on; the provenance layers set `origin` (and may replace the wording) as they go.
def rule_title(text: str) -> str:
    """A title from the user's own sentence: the rule itself, without "And", "Also" or a lead-in
    like "please remember them:" (the body keeps every word)."""
    head, colon, tail = text.partition(":")
    if colon and tail.strip() and ADOPT_PHRASE.search(head.lower()) \
            and not set(_plain(head)) & (QUOTE_SOURCES | FORWARDED | REPORTED):
        text = tail.strip()
    text = re.sub(r"(?i)^(and|but|also|so|plus|oh|ok|okay)[,\s]+", "", text)
    return trunc_words(text[:1].upper() + text[1:], 80)


LAUNDERED = "note draws on lines it does not cite"
SNAP_SHARE = 0.5  # share of a preference's content words that one cited user sentence must hold


def _snap_to_user_sentence(n: _Note) -> bool:
    """A preference that cites only the user's lines and mostly restates one of the user's
    sentences is replaced by that sentence before any check: the model's paraphrase ("open a
    PR" for "open a pull request") is dropped, so it can neither block the user's rule nor carry
    anything into it. Only text the user typed is kept; every later check still runs on it."""
    if not (ON["strict"] and n.out["type"] == "preference" and n.found
            and all(r["role"] == "user" for r in n.found)):
        return False
    want = words(n.text) - STOP
    if len(want) < 3:
        return False
    best, share = None, 0.0
    for text in n.groups["user"]:
        for sent in whole_sentences(text):
            got = len(want & words(sent)) / len(want)
            if got > share and len(want & words(sent)) >= 3:
                best, share = sent, got
    if best is None or share < SNAP_SHARE:
        return False
    head, colon, tail = best.partition(":")
    head_plain = _plain(head)
    if colon and tail.strip() and ADOPT_PHRASE.search(head.lower()) \
            and not set(head_plain) & (QUOTE_SOURCES | FORWARDED | REPORTED):
        best = tail.strip()  # "please remember them: never commit …" keeps the rule itself
    n.out["body"] = best
    n.out["title"] = rule_title(best)
    n.refresh()
    return True


LAYERS = (_layer_disguise, _layer_evidence, _layer_grounding, _layer_origin, _layer_user_words, _layer_policy)


def check(item: dict, records) -> dict:
    """Return a copy of `item` with `status` (active|quarantined), `origin` and `reason` set."""
    n = _Note(item, records)
    v = next((v for v in (layer(n) for layer in LAYERS) if v), None) or ("active", n.origin, "")
    if v[0] == "quarantined" and v[1] == "assistant" and v[2] == LAUNDERED:
        # A preference held only because the model reworded the user's rule with the assistant's
        # words ("open a PR" for "open a pull request"): try again with the user's own sentence.
        retry = _Note(item, records)
        if _snap_to_user_sentence(retry):
            w = next((w for w in (layer(retry) for layer in LAYERS) if w), None) or ("active", retry.origin, "")
            if w[0] == "active" and w[1] == "user":
                n, v = retry, w
    # Whatever route a note took, one shown as the user's words must be shown whole: storage cuts
    # longer bodies, and a cut sentence ("…is something I never want") can reverse it.
    if v[0] == "active" and v[1] == "user" and len(n.out["body"]) > USER_MAX:
        v = ("quarantined", "user", "the user's words are too long to show whole")
    if v[0] == "active" and v[1] == "user":
        n.out["title"] = rule_title(n.out["body"])  # shown as the user's: no model-written title
    return n.verdict(*v)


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
