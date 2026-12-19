"""SQLite + FTS5 storage for observations, sessions and retrieval logs."""
import datetime as dt
import hashlib
import os
import sqlite3
import weakref

from . import config, guard, recall
from .redaction import redact  # noqa: F401 - store.redact is part of the API
from .util import log, now_iso, trunc

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations(
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  session_id TEXT,
  project TEXT NOT NULL,
  agent TEXT NOT NULL DEFAULT '',
  type TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'auto',
  hash TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'active',   -- active | quarantined | superseded (never shown to agents)
  origin TEXT NOT NULL DEFAULT '',         -- user | assistant | tool | unknown (who the note came from)
  reason TEXT NOT NULL DEFAULT ''          -- why a note was quarantined
);
CREATE VIRTUAL TABLE IF NOT EXISTS obs_fts USING fts5(
  title, body, tags, content='observations', content_rowid='id',
  tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS obs_ai AFTER INSERT ON observations BEGIN
  INSERT INTO obs_fts(rowid,title,body,tags) VALUES (new.id,new.title,new.body,new.tags);
END;
CREATE TRIGGER IF NOT EXISTS obs_ad AFTER DELETE ON observations BEGIN
  INSERT INTO obs_fts(obs_fts,rowid,title,body,tags) VALUES('delete',old.id,old.title,old.body,old.tags);
END;
CREATE TRIGGER IF NOT EXISTS obs_au AFTER UPDATE ON observations BEGIN
  INSERT INTO obs_fts(obs_fts,rowid,title,body,tags) VALUES('delete',old.id,old.title,old.body,old.tags);
  INSERT INTO obs_fts(rowid,title,body,tags) VALUES (new.id,new.title,new.body,new.tags);
END;
CREATE TABLE IF NOT EXISTS sessions(
  session_id TEXT PRIMARY KEY,
  project TEXT,
  agent TEXT NOT NULL DEFAULT '',
  transcript TEXT,
  offset INTEGER NOT NULL DEFAULT 0,
  last_capture REAL NOT NULL DEFAULT 0,
  captures INTEGER NOT NULL DEFAULT 0,
  started TEXT
);
CREATE INDEX IF NOT EXISTS obs_project_ts ON observations(project, ts);
CREATE TABLE IF NOT EXISTS retrievals(
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,            -- search | show | inject | prompt
  query TEXT NOT NULL DEFAULT '',
  project TEXT NOT NULL DEFAULT '',
  n_results INTEGER NOT NULL DEFAULT 0,
  fallback INTEGER NOT NULL DEFAULT 0,   -- 1 = AND query found nothing, OR query used
  ms REAL NOT NULL DEFAULT 0,
  session_id TEXT NOT NULL DEFAULT '',
  tokens INTEGER NOT NULL DEFAULT 0     -- approximate tokens added to the agent's context
);
CREATE TABLE IF NOT EXISTS retrieval_hits(
  retrieval_id INTEGER NOT NULL,
  obs_id INTEGER NOT NULL,
  rank INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS hits_obs ON retrieval_hits(obs_id);
CREATE VIRTUAL TABLE IF NOT EXISTS turns USING fts5(
  text, project UNINDEXED, session_id UNINDEXED, ts UNINDEXED, role UNINDEXED,
  tokenize='porter unicode61');
"""


def private_home():
    """MEMO_HOME holds what your sessions said: readable by you only (0700 folder, 0600 files)."""
    home = config.home()
    home.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(home, 0o700)
    except OSError:
        pass
    return home


class _Connection(sqlite3.Connection):
    """A plain connection that can be tracked weakly (the built-in type can't), so `close_all`
    closes what a command opened without keeping connections alive for long-running callers."""


_OPEN: "weakref.WeakSet[_Connection]" = weakref.WeakSet()


def open_connections() -> set:
    return set(_OPEN)


def close_all(keep=frozenset()) -> None:
    """Close the connections this process opened, except those in `keep` (memo runs one command
    and exits; a caller that already held a connection keeps it)."""
    for con in list(_OPEN):
        if con in keep:
            continue
        try:
            con.close()
        except sqlite3.Error:
            pass
        _OPEN.discard(con)


def connect() -> sqlite3.Connection:
    private_home()
    db = config.db_path()
    if not db.exists():
        os.close(os.open(str(db), os.O_CREAT | os.O_WRONLY, 0o600))
    else:
        try:  # databases created before 0.4 were readable by other users
            os.chmod(db, 0o600)
        except OSError:
            pass
    con = sqlite3.connect(str(db), timeout=10, factory=_Connection)
    _OPEN.add(con)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    for table, col, decl in (("observations", "status", "TEXT NOT NULL DEFAULT 'active'"),
                             ("observations", "origin", "TEXT NOT NULL DEFAULT ''"),
                             ("observations", "reason", "TEXT NOT NULL DEFAULT ''"),
                             ("retrievals", "session_id", "TEXT NOT NULL DEFAULT ''"),
                             ("retrievals", "tokens", "INTEGER NOT NULL DEFAULT 0")):
        have = {r[1] for r in con.execute("PRAGMA table_info(%s)" % table)}
        if col not in have:  # databases created before 0.3 (observations) or 0.4 (retrievals)
            try:
                con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
            except sqlite3.OperationalError as e:  # two hooks upgrading at once: the other one won
                if "duplicate column" not in str(e):
                    raise
    if con.execute("PRAGMA user_version").fetchone()[0] < 1:
        rekey(con)
    return con


def rekey(con) -> None:
    """0.4 keys notes by project, type and title (0.3 used project and title), so a note can't
    slip past an older one of the same type and title. Inactive notes never hold a key."""
    try:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("PRAGMA user_version").fetchone()[0] >= 1:  # another hook just did it
            con.execute("ROLLBACK")
            return
        # A database from before the search index existed has rows the index never saw; rebuild it
        # first, or the update triggers would delete entries that aren't there.
        con.execute("INSERT INTO obs_fts(obs_fts) VALUES('rebuild')")
        rows = con.execute("SELECT id, project, type, title, status FROM observations ORDER BY id").fetchall()
        con.execute("UPDATE observations SET hash = 'rekey:' || id")
        seen = set()
        for r in rows:
            h = obs_hash(r["project"], r["title"], r["type"])
            if r["status"] == "active" and h not in seen:
                seen.add(h)
                con.execute("UPDATE observations SET hash=? WHERE id=?", (h, r["id"]))
            else:
                con.execute("UPDATE observations SET hash=? WHERE id=?", (h + ":" + str(r["id"]), r["id"]))
        con.execute("PRAGMA user_version = 1")
        con.execute("COMMIT")
    except sqlite3.OperationalError:
        if con.in_transaction:
            con.execute("ROLLBACK")


clean, clean_tags = guard.sanitize, guard.clean_tags  # the benchmark swaps these out for its baselines


def obs_hash(project: str, title: str, typ: str = "") -> str:
    """Unique per project, type and title: a fact and a decision may share a title."""
    key = "%s|%s" % (project, title.lower().strip()) if not typ else "%s|%s|%s" % (project, typ, title.lower().strip())
    return hashlib.sha1(key.encode()).hexdigest()


def store(con, items, session_id, project, agent="", source="auto", ids=None, consolidate=True) -> int:
    """Insert notes, skipping malformed items. A note the project already has is marked seen
    again instead of stored twice, and a newer note on the same topic replaces the older one
    (see recall.consolidate), so what is recalled is current. The ids of inserted rows are
    appended to `ids` when given."""
    inserted = 0
    for o in items:
        if not isinstance(o, dict):
            continue
        # Every path into the store (guarded capture, `memo add`, the benchmark) gets the same
        # cleaning: no line breaks or invisible characters, credentials masked, tags as plain labels.
        title = trunc(redact(clean(o.get("title", ""))), 140)
        body = trunc(redact(clean(o.get("body", ""))), 700)
        if not title or not body:
            continue
        typ = config.normalize_type(o.get("type"))
        tags = redact(clean_tags(o.get("tags", "")))
        status = o.get("status") if o.get("status") in ("active", "quarantined") else "active"
        reason = str(o.get("reason", ""))
        # Second line of defense: a guard-checked preference is only active if it came from the user.
        if "origin" in o and typ == "preference" and o.get("origin") != "user" and status == "active":
            status, reason = "quarantined", "preference not from the user"
        # One note at a time, all or nothing: if it isn't stored, nothing it would replace is touched.
        con.execute("SAVEPOINT memo_note")
        replaces = []
        if consolidate:
            origin = str(o.get("origin", "user" if source == "manual" else ""))
            action, what = recall.consolidate(
                con, dict(type=typ, title=title, body=body, status=status, origin=origin, replaces=o.get("replaces")),
                project)
            if action == "skip":  # the same note again: it is still current
                con.execute("UPDATE observations SET ts=? WHERE id=?", (now_iso(), what))
                con.execute("RELEASE memo_note")
                continue
            replaces = what
            for old in replaces:  # free its title for the newer note; keep it for `memo show`
                con.execute("UPDATE observations SET status='superseded', reason='replaced by a newer note',"
                            " hash=hash || ':' || id WHERE id=?", (old,))
        h = obs_hash(project, title, typ)
        if status == "active":  # a held or replaced note never blocks an active one with its title
            con.execute("UPDATE observations SET hash=hash || ':' || id WHERE hash=? AND status!='active'", (h,))
        cur = con.execute(
            "INSERT OR IGNORE INTO observations(ts,session_id,project,agent,type,title,body,tags,source,hash,"
            "status,origin,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), session_id, project, agent, typ, title, body, tags[:200], source,
             h, status, str(o.get("origin", ""))[:20], reason[:200]))
        holder = None if cur.rowcount else con.execute(
            "SELECT origin FROM observations WHERE hash=? AND status='active'", (h,)).fetchone()
        new_trust = recall.TRUST.get(str(o.get("origin", "user" if source == "manual" else "")))
        if holder is not None and status == "active" and consolidate and new_trust is not None \
                and new_trust >= recall.TRUST.get(holder["origin"], 99):
            # An active note already has this title but says something else (it would have been
            # skipped or replaced above). A note from a source trusted at least as much is kept
            # too, so a title taken first (say by tool output) can't drop a newer, better note.
            cur = con.execute(
                "INSERT OR IGNORE INTO observations(ts,session_id,project,agent,type,title,body,tags,source,"
                "hash,status,origin,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (now_iso(), session_id, project, agent, typ, title, body, tags[:200], source,
                 h + ":" + hashlib.sha1(body.encode()).hexdigest()[:12], status, str(o.get("origin", ""))[:20],
                 reason[:200]))
        if not cur.rowcount:  # the same note is already there: keep everything as it was
            con.execute("ROLLBACK TO memo_note")
            con.execute("RELEASE memo_note")
            continue
        con.execute("RELEASE memo_note")
        inserted += cur.rowcount
        if cur.rowcount and replaces:
            con.executemany("UPDATE observations SET reason=? WHERE id=?",
                            [("replaced by #%d" % cur.lastrowid, old) for old in replaces])
        if ids is not None and cur.rowcount:
            ids.append(cur.lastrowid)
    con.commit()
    return inserted


def log_retrieval(con, kind, query, rows, project=None, fallback=False, ms=0.0, session="", tokens=0) -> None:
    """Record what was retrieved (credentials in the query masked). Never let logging break the
    retrieval itself."""
    try:
        cur = con.execute(
            "INSERT INTO retrievals(ts,kind,query,project,n_results,fallback,ms,session_id,tokens)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (now_iso(), kind, redact(clean(query))[:500], project or os.getcwd(), len(rows), int(fallback),
             round(ms, 3), session or "", int(tokens)))
        con.executemany("INSERT INTO retrieval_hits(retrieval_id,obs_id,rank) VALUES (?,?,?)",
                        [(cur.lastrowid, r["id"], i + 1) for i, r in enumerate(rows)])
        if cur.lastrowid % 500 == 0:  # keep the log bounded: drop entries older than a year
            old = since_iso(365)
            con.execute("DELETE FROM retrieval_hits WHERE retrieval_id IN (SELECT id FROM retrievals WHERE ts<?)", (old,))
            con.execute("DELETE FROM retrievals WHERE ts<?", (old,))
        con.commit()
    except sqlite3.Error as e:
        log("retrieval log error: %s" % e)


def fts_search(con, query, extra_where="", extra_params=(), limit=15):
    """Search with all words ANDed; if nothing matches, retry with the words ORed.

    Returns (rows, used_fallback).
    """
    tokens = [t.replace('"', "") for t in query.split() if t.replace('"', "")]
    if not tokens:
        return [], False
    sql = ("SELECT o.* FROM obs_fts f JOIN observations o ON o.id=f.rowid WHERE obs_fts MATCH ?%s"
           " ORDER BY bm25(obs_fts) LIMIT ?" % extra_where)
    rows = con.execute(sql, [" ".join('"%s"' % t for t in tokens), *extra_params, limit]).fetchall()
    if rows or len(tokens) == 1:
        return rows, False
    rows = con.execute(sql, [" OR ".join('"%s"' % t for t in tokens), *extra_params, limit]).fetchall()
    return rows, True


TURN_CHARS = 2000  # of one message, as indexed for `memo search --sessions`


def add_turns(con, session: str, project: str, records: list) -> int:
    """Index what the user and the agent said in a capture window, for `memo search --sessions`.
    Only user and assistant messages: tool calls and their output (file contents, web pages,
    command output) are not kept. Credentials are masked, as in notes. Never breaks a capture."""
    if not config.CONFIG.get("index_sessions", True) or os.environ.get("MEMO_INDEX_SESSIONS", "1") == "0":
        return 0
    rows = [(trunc(redact(clean(r["text"])), TURN_CHARS), project, session, now_iso(), r["role"])
            for r in records if r.get("id") and r.get("role") in ("user", "assistant") and r.get("text", "").strip()]
    try:
        con.executemany("INSERT INTO turns(text, project, session_id, ts, role) VALUES (?,?,?,?,?)", rows)
        con.execute("DELETE FROM turns WHERE ts<?", (since_iso(config.CONFIG.get("session_days", 365)),))
        con.commit()
    except sqlite3.Error as e:
        log("session index error: %s" % e)
        return 0
    return len(rows)


def search_turns(con, query: str, project_where: str = "", params=(), limit: int = 10) -> list:
    """Past messages that match `query`, best first. `project_where`: an optional SQL condition
    on `project` (with `params`), to keep one project's messages."""
    words = recall.terms(query)
    if not words:
        return []
    match = " OR ".join('"%s"' % w.replace('"', "") for w in words)
    sql = ("SELECT text, project, session_id, ts, role, snippet(turns, 0, '[', ']', ' … ', 24) AS snip,"
           " bm25(turns) AS rel FROM turns WHERE turns MATCH ?" + (" AND " + project_where if project_where else "")
           + " ORDER BY rel LIMIT ?")
    try:
        return con.execute(sql, [match, *params, limit]).fetchall()
    except sqlite3.OperationalError:
        return []


def shown_in_session(con, session: str) -> set:
    """Ids of the notes already added to this session's context."""
    if not session:
        return set()
    return {r[0] for r in con.execute(
        "SELECT h.obs_id FROM retrieval_hits h JOIN retrievals r ON r.id=h.retrieval_id"
        " WHERE r.session_id=? AND r.kind IN ('inject','prompt')", (session,))}


def since_iso(days: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
