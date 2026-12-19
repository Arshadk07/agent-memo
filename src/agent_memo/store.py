"""SQLite + FTS5 storage for observations, sessions and retrieval logs."""
import datetime as dt
import hashlib
import os
import sqlite3

from . import config, guard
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
  status TEXT NOT NULL DEFAULT 'active',   -- active | quarantined (never shown to agents)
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
  kind TEXT NOT NULL,            -- search | show | inject
  query TEXT NOT NULL DEFAULT '',
  project TEXT NOT NULL DEFAULT '',
  n_results INTEGER NOT NULL DEFAULT 0,
  fallback INTEGER NOT NULL DEFAULT 0,   -- 1 = AND query found nothing, OR query used
  ms REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS retrieval_hits(
  retrieval_id INTEGER NOT NULL,
  obs_id INTEGER NOT NULL,
  rank INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS hits_obs ON retrieval_hits(obs_id);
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
    con = sqlite3.connect(str(db), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(observations)")}
    for col, decl in (("status", "TEXT NOT NULL DEFAULT 'active'"), ("origin", "TEXT NOT NULL DEFAULT ''"),
                      ("reason", "TEXT NOT NULL DEFAULT ''")):
        if col not in have:  # databases created before 0.3
            try:
                con.execute("ALTER TABLE observations ADD COLUMN %s %s" % (col, decl))
            except sqlite3.OperationalError as e:  # two hooks upgrading at once: the other one won
                if "duplicate column" not in str(e):
                    raise
    return con


clean, clean_tags = guard.sanitize, guard.clean_tags  # the benchmark swaps these out for its baselines


def obs_hash(project: str, title: str) -> str:
    return hashlib.sha1(("%s|%s" % (project, title.lower().strip())).encode()).hexdigest()


def store(con, items, session_id, project, agent="", source="auto", ids=None) -> int:
    """Insert notes, skipping malformed items and duplicates (same project + title). The ids of
    inserted rows are appended to `ids` when given."""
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
        cur = con.execute(
            "INSERT OR IGNORE INTO observations(ts,session_id,project,agent,type,title,body,tags,source,hash,"
            "status,origin,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), session_id, project, agent, typ, title, body, tags[:200], source,
             obs_hash(project, title), status, str(o.get("origin", ""))[:20], reason[:200]))
        inserted += cur.rowcount
        if ids is not None and cur.rowcount:
            ids.append(cur.lastrowid)
    con.commit()
    return inserted


def log_retrieval(con, kind, query, rows, project=None, fallback=False, ms=0.0) -> None:
    """Record what was retrieved. Never let logging break the retrieval itself."""
    try:
        cur = con.execute(
            "INSERT INTO retrievals(ts,kind,query,project,n_results,fallback,ms) VALUES (?,?,?,?,?,?,?)",
            (now_iso(), kind, query, project or os.getcwd(), len(rows), int(fallback), round(ms, 3)))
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


def since_iso(days: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
