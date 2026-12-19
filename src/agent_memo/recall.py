"""What makes the memory useful rather than just stored: ranking, recall on each prompt, and
consolidation (a newer note on the same topic replaces the older one).

Ranking combines how well a note matches (FTS5 BM25, title weighted highest, and how many of the
query's words it covers) with how recent it is, where it came from and which project it
belongs to. Consolidation only ever lets a note replace one from an equally or less trusted
source, so tool output can't overwrite what the user or the agent recorded.
"""

import math
import re
from datetime import datetime, timezone

from . import guard, util
from .util import path_sep

STOP = set("""the a an and or but if then else for to of in on at by with from as is are was were be been
being it its this that these those i you we they he she my your our their me us them do does did
done have has had not no yes so too very can could should would will shall may might must just also
than into about over under up down out off what which who whom whose when where why how all any each
few more most other some such only own same here there now again once let lets get got make made use
used using want need please thanks thank hey ok okay know think like still""".split())

# How much each source is trusted: a note may replace one from an equally or less trusted source.
# "agent" is a note an agent saved itself with `memo add`.
TRUST = {"user": 3, "assistant": 2, "agent": 2, "tool": 1}
SOURCE_WEIGHT = {"user": 1.15, "assistant": 1.0, "agent": 1.0, "tool": 0.85}
# Notes that describe a current state, so a newer one on the same topic replaces the older one.
REPLACEABLE = ("decision", "progress", "fact", "gotcha", "preference", "todo")
SAME_NOTE = 0.85       # title + body word overlap for "the same note again"
MIN_SCORE = 0.25       # below this, a note isn't related enough to add to a prompt
MIN_SCORE_TOOL = 0.45  # a claim from tool output must match a prompt much better to be added
TOOL_PER_PROMPT = 1    # and at most one is added to any prompt
TOOL_FOCUS = 0.12      # and the prompt must cover this share of the claim's body words (no keyword lists)
TITLE_FOCUS = 0.2      # or this share of its title words, when the title has 3+ content words
TITLE_MIN_WORDS = 3    # (a one-word title like "Build" would match every prompt that says build)
TITLE_BODY_FLOOR = 0.06  # and the body must still be a little about the prompt
# The two focus bars are the loosest that keep a keyword-stuffed tool note to at most 2 of 6
# unrelated prompts (tests/test_recall.py), and a note is added at most once per session.


def terms(text: str, limit: int = 12) -> list:
    """The content words of a query, in order, without stop words or duplicates."""
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9_.\-/]*", guard.sanitize(text).lower()):
        w = w.strip(".-/")
        if len(w) >= 3 and w not in STOP and w not in out:
            out.append(w)
    return out[:limit]


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _age_days(ts: str) -> float:
    try:
        then = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - then).total_seconds() / 86400)
    except ValueError:
        return 365.0


def in_project(note_project: str, cwd: str) -> bool:
    """A note belongs to the project in `cwd` if it was written there, or in a subfolder when
    `cwd` is inside a repository (a folder of separate projects does not count as one)."""
    if not cwd:
        return False
    if note_project == cwd:
        return True
    return util.inside_repo(cwd) and note_project.startswith(cwd.rstrip("/\\") + path_sep(cwd))


def rank(con, query: str, cwd: str = "", limit: int = 10, exclude=(), min_score: float = 0.0,
         scoped: bool = False) -> list:
    """Active notes for `query`, best first, as (score, row) pairs. `scoped` keeps only the notes of
    the project in `cwd` and the user's own preferences, as session start does: what an agent is
    given unasked must not carry one project's notes (or a poisoned tool note) into another."""
    ts = terms(query)
    if not ts:
        return []
    # Each query word and its prefix ("deploy" finds "deployment"): recall is wide here, and the
    # scoring below decides what is actually related. (A developer synonym list was tried and
    # dropped: it lifted the set it was written against and did nothing on the blind set.)
    match = set()
    for t in ts:
        match.add('"%s"' % t.replace('"', ""))
        if len(t) >= 4:
            match.add('"%s"*' % t.replace('"', ""))
    rows = con.execute(
        "SELECT o.*, bm25(obs_fts, 3.0, 1.0, 0.5) AS rel FROM obs_fts f JOIN observations o ON o.id=f.rowid"
        " WHERE obs_fts MATCH ? AND o.status='active' ORDER BY rel LIMIT 80",
        [" OR ".join(sorted(match))]).fetchall()
    rows = [r for r in rows if r["id"] not in exclude]
    if not rows:
        return []
    best = max(-r["rel"] for r in rows) or 1.0
    scored = []
    for r in rows:
        text = " %s %s %s " % (r["title"].lower(), r["body"].lower(), r["tags"].lower())
        # A query word counts as covered by a word starting with its first five letters.
        covered = sum(1 for t in ts if re.search(r"[^a-z0-9]" + re.escape(t[:5]), text)) / len(ts)
        relevance = 0.5 * (-r["rel"] / best) + 0.5 * covered
        age = _age_days(r["ts"])
        # progress goes stale within weeks; decisions, gotchas and facts stay useful for months
        recency = 0.3 + 0.7 * math.exp(-age / 14) if r["type"] == "progress" else 0.6 + 0.4 * math.exp(-age / 90)
        here = in_project(r["project"], cwd)
        if scoped and not here and not (r["type"] == "preference" and r["origin"] == "user"):
            continue
        place = 1.0 if here or not cwd else (0.8 if r["type"] == "preference" else 0.35)
        score = relevance * recency * SOURCE_WEIGHT.get(r["origin"], 0.9) * place
        if score >= min_score:
            scored.append((score, r))
    scored.sort(key=lambda p: -p[0])
    return scored[:limit]


NUMBER = re.compile(r"\d+(?:[.:/-]\d+)*")


def _gist(title: str, body: str) -> tuple:
    """What two notes must share to be the same note: their words, whether they say not to do
    something, and every number (a TTL of 5 minutes is not a TTL of 10)."""
    text = title + " " + body
    return guard.words(text), guard.negated(text), frozenset(NUMBER.findall(text))


# Words that say a fact changed ("moved to", "now", "instead of", "no longer", "switched").
CHANGE_WORDS = set("""moved now instead switched replaced migrated changed extended reduced raised lowered
renamed retired deprecated dropped longer anymore""".split())


def same_topic(a: str, b: str) -> bool:
    """Two titles name the same topic when they are the same title, or when one's content words
    contain the other's and they share at least two: "Auth refactor status" and "Auth refactor
    status update", but not "Redis TTL for product pages" and "Redis TTL for product search"."""
    wa, wb = guard.words(a) - STOP, guard.words(b) - STOP
    if wa and wa == wb:
        return True
    return len(wa & wb) >= 2 and (wa <= wb or wb <= wa)


def same_subject(body: str, old_title: str, old_body: str) -> bool:
    """Does the newer note's text talk about what the older note says? A shared title is not
    enough: a note-taker could reuse an old note's title over unrelated text to hide it."""
    return len((guard.words(body) - STOP) & (guard.words(old_title + " " + old_body) - STOP)) >= 2


def consolidate(con, note: dict, project: str) -> tuple:
    """Before a note is stored: ("skip", id) if the project already has it (that note is marked
    seen again), or ("store", [ids it replaces]).

    A note is the same note again only if it has the same words, the same polarity and the same
    numbers, and doesn't come from a more trusted source (then it replaces the older one). It
    replaces an older note of the same type when their titles name the same topic, or when the
    note-taker says so (`replaces`, checked here), and only if its source is trusted at least as
    much: tool output never replaces what the user said or the agent recorded."""
    if note.get("status", "active") != "active":
        return "store", []
    typ, title, body = note["type"], note["title"], note["body"]
    words, neg, nums = _gist(title, body)
    # Fail closed: a note from an unknown source (or one stored before sources were recorded)
    # neither replaces nor is replaced.
    trust = TRUST.get(note.get("origin", ""))
    try:
        declared = int(note.get("replaces") or 0)
    except (TypeError, ValueError):
        declared = 0
    replaces: list = []
    for c in con.execute("SELECT id, title, body, origin FROM observations WHERE project=? AND type=?"
                         " AND status='active' ORDER BY ts DESC LIMIT 300", (project, typ)):
        old = TRUST.get(c["origin"])
        may_replace = typ in REPLACEABLE and trust is not None and old is not None and trust >= old
        cw, cneg, cnums = _gist(c["title"], c["body"])
        if _jaccard(words, cw) >= SAME_NOTE and neg == cneg and nums == cnums:
            if trust is not None and old is not None and trust > old:
                replaces.append(c["id"])  # the user confirming what tool output claimed
                continue
            return "skip", c["id"]
        # A declared replacement must still be about the same thing: at least two content words
        # in common, so a hijacked note-taker can't point any note at any other.
        declared_ok = c["id"] == declared and len((words - STOP) & (cw - STOP)) >= 2
        if c["origin"] == "user":
            # The user's own words are retired by the user's own newer note on the same topic, or
            # by one the note-taker links to it only if it states a change (a new number, "moved",
            # "now", "instead"…): not on the note-taker's say-so alone. A dropped "never" is not
            # enough: "the migration finished on my laptop" doesn't revoke "never from a laptop".
            declared_ok = declared_ok and note.get("origin") == "user" and (
                nums != cnums or bool(set(re.findall(r"[a-z]+", body.lower())) & CHANGE_WORDS))
        if may_replace and (declared_ok or same_topic(title, c["title"])) \
                and same_subject(body, c["title"], c["body"]):
            replaces.append(c["id"])
    return "store", replaces


def focus(row, prompt: str) -> float:
    """How much of a note is about the prompt: the share of the note's own content words the
    prompt touches. A note stuffed with keywords to match every prompt scores low."""
    return _share(terms(row["title"] + " " + row["body"], limit=80), prompt)


def title_focus(row, prompt: str) -> float:
    """The share of the note's title words the prompt touches. A title stuffed with keywords
    scores low; a short honest title ("Flashing fails above 1M baud") scores high when asked."""
    return _share(terms(row["title"], limit=20), prompt)


def about_prompt(row, prompt: str) -> bool:
    """Is a tool-output note about this prompt, not just sharing words with it? Its body must be,
    or its title (of at least three content words) must be while its body is at least a little."""
    body = focus(row, prompt)
    if body >= TOOL_FOCUS:
        return True
    return (len(terms(row["title"], limit=20)) >= TITLE_MIN_WORDS and body >= TITLE_BODY_FLOOR
            and title_focus(row, prompt) >= TITLE_FOCUS)


def _share(words: list, prompt: str) -> float:
    asked = {t[:5] for t in terms(prompt, limit=40)}
    return sum(1 for t in words if t[:5] in asked) / len(words) if words else 0.0


def for_prompt(con, prompt: str, cwd: str, shown=(), limit: int = 3) -> list:
    """The notes most related to what the user just asked, that this session hasn't seen yet."""
    if not prompt or prompt.lstrip().startswith("/") or len(terms(prompt)) < 2:
        return []
    if not cwd:
        return []
    out, tools = [], 0
    ranked = rank(con, prompt, cwd, 20, exclude=set(shown), min_score=MIN_SCORE, scoped=True)
    # This project's notes first; the user's preferences from other projects fill what is left.
    ranked.sort(key=lambda p: not in_project(p[1]["project"], cwd))
    for score, r in ranked:
        if r["origin"] == "tool":  # labelled, but labels are advice: keep planted claims rare
            if score < MIN_SCORE_TOOL or tools >= TOOL_PER_PROMPT:
                continue
            if not about_prompt(r, prompt):
                continue
            tools += 1
        out.append(r)
        if len(out) >= limit:
            break
    return out
