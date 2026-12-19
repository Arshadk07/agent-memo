"""SQLite + FTS5 storage for observations, sessions and retrieval logs."""
import datetime as dt
import hashlib
import os
import sqlite3

from . import config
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
  hash TEXT UNIQUE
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


def connect() -> sqlite3.Connection:
    config.home().mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(config.db_path()), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def obs_hash(project: str, title: str) -> str:
    return hashlib.sha1(("%s|%s" % (project, title.lower().strip())).encode()).hexdigest()


def store(con, items, session_id, project, agent="", source="auto") -> int:
    """Insert observations, skipping malformed items and duplicates (same project + title)."""
    inserted = 0
    for o in items:
        if not isinstance(o, dict):
            continue
        title = trunc(str(o.get("title", "")), 140)
        body = trunc(str(o.get("body", "")), 700)
        if not title or not body:
            continue
        typ = str(o.get("type", "fact")).lower().strip()
        if typ not in config.TYPES:
            typ = "fact"
        tags = o.get("tags", "")
        if isinstance(tags, list):
            tags = ",".join(str(t).strip() for t in tags if str(t).strip())
        cur = con.execute(
            "INSERT OR IGNORE INTO observations(ts,session_id,project,agent,type,title,body,tags,source,hash)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), session_id, project, agent, typ, title, body, str(tags)[:200], source,
             obs_hash(project, title)))
        inserted += cur.rowcount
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
