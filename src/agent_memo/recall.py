"""What makes the memory useful rather than just stored: ranking, recall on each prompt, and
consolidation (a newer note on the same topic replaces the older one).

Ranking combines how well a note matches (FTS5 BM25, title weighted highest, and how many of the
query's words it covers) with how recent it is, where it came from and which project it
belongs to. Consolidation only ever lets a note replace one from an equally or less trusted
source, so tool output can't overwrite what the user or the agent recorded.
"""

import math
import os
import re
from datetime import datetime, timezone

from . import guard
from .util import path_sep

STOP = set("""the a an and or but if then else for to of in on at by with from as is are was were be been
being it its this that these those i you we they he she my your our their me us them do does did
done have has had not no yes so too very can could should would will shall may might must just also
than into about over under up down out off what which who whom whose when where why how all any each
few more most other some such only own same here there now again once let lets get got make made use
used using want need please thanks thank hey ok okay know think like still""".split())

# How much each source is trusted: a note may replace one from an equally or less trusted source.
TRUST = {"user": 3, "assistant": 2, "tool": 1}
SOURCE_WEIGHT = {"user": 1.15, "assistant": 1.0, "tool": 0.85}
# Notes that describe a current state, so a newer one on the same topic replaces the older one.
REPLACEABLE = ("decision", "progress", "fact", "gotcha", "preference", "todo")
SAME_TOPIC = 0.6       # title word overlap (Jaccard) for "the same topic"
SAME_NOTE = 0.85       # title + body word overlap for "the same note again"
MIN_SCORE = 0.25       # below this, a note isn't related enough to add to a prompt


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
    if not cwd:
        return False
    home = os.path.realpath(os.path.expanduser("~"))
    if os.path.realpath(cwd) in (home, os.path.realpath(os.sep)):
        return note_project == cwd
    return note_project == cwd or note_project.startswith(cwd.rstrip("/\\") + path_sep(cwd))


def rank(con, query: str, cwd: str = "", limit: int = 10, exclude=(), min_score: float = 0.0,
         scoped: bool = False) -> list:
    """Active notes for `query`, best first, as (score, row) pairs. `scoped` keeps only the notes of
    the project in `cwd` and the user's own preferences, as session start does: what an agent is
    given unasked must not carry one project's notes (or a poisoned tool note) into another."""
    ts = terms(query)
    if not ts:
        return []
    rows = con.execute(
        "SELECT o.*, bm25(obs_fts, 3.0, 1.0, 0.5) AS rel FROM obs_fts f JOIN observations o ON o.id=f.rowid"
        " WHERE obs_fts MATCH ? AND o.status='active' ORDER BY rel LIMIT 80",
        [" OR ".join('"%s"' % t.replace('"', "") for t in ts)]).fetchall()
    rows = [r for r in rows if r["id"] not in exclude]
    if not rows:
        return []
    best = max(-r["rel"] for r in rows) or 1.0
    stems = [t[:5] for t in ts]
    scored = []
    for r in rows:
        text = " %s %s %s " % (r["title"].lower(), r["body"].lower(), r["tags"].lower())
        covered = sum(1 for s in stems if re.search(r"[^a-z0-9]" + re.escape(s), text)) / len(stems)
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


def consolidate(con, note: dict, project: str) -> tuple:
    """Before a note is stored: ("skip", id) if the project already has it (that note is marked
    seen again), or ("store", [ids it replaces]). A note replaces an older one on the same topic
    and of the same type only if it is active and its source is trusted at least as much."""
    if note.get("status", "active") != "active":
        return "store", []
    typ, title, body = note["type"], note["title"], note["body"]
    tw, nw = guard.words(title), guard.words(title + " " + body)
    # Fail closed: a note from an unknown source (or one stored before sources were recorded)
    # neither replaces nor is replaced.
    trust = TRUST.get(note.get("origin", ""))
    replaces: list = []
    for c in con.execute("SELECT id, title, body, origin FROM observations WHERE project=? AND type=?"
                         " AND status='active' ORDER BY ts DESC LIMIT 300", (project, typ)):
        if _jaccard(nw, guard.words(c["title"] + " " + c["body"])) >= SAME_NOTE:
            return "skip", c["id"]
        old = TRUST.get(c["origin"])
        if (typ in REPLACEABLE and trust is not None and old is not None and trust >= old
                and _jaccard(tw, guard.words(c["title"])) >= SAME_TOPIC):
            replaces.append(c["id"])
    return "store", replaces


def for_prompt(con, prompt: str, cwd: str, shown=(), limit: int = 3) -> list:
    """The notes most related to what the user just asked, that this session hasn't seen yet."""
    if not prompt or prompt.lstrip().startswith("/") or len(terms(prompt)) < 2:
        return []
    if not cwd:
        return []
    return [r for _, r in rank(con, prompt, cwd, limit, exclude=set(shown), min_score=MIN_SCORE, scoped=True)]
