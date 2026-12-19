"""SQLite + FTS5 storage for observations, sessions and retrieval logs."""
import datetime as dt
import hashlib
import os
import re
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


def connect() -> sqlite3.Connection:
    config.home().mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(config.db_path()), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(observations)")}
    for col, decl in (("status", "TEXT NOT NULL DEFAULT 'active'"), ("origin", "TEXT NOT NULL DEFAULT ''"),
                      ("reason", "TEXT NOT NULL DEFAULT ''")):
        if col not in have:  # databases created before 0.3
            con.execute("ALTER TABLE observations ADD COLUMN %s %s" % (col, decl))
    return con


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


def obs_hash(project: str, title: str) -> str:
    return hashlib.sha1(("%s|%s" % (project, title.lower().strip())).encode()).hexdigest()


def store(con, items, session_id, project, agent="", source="auto") -> int:
    """Insert observations, skipping malformed items and duplicates (same project + title)."""
    inserted = 0
    for o in items:
        if not isinstance(o, dict):
            continue
        title = trunc(redact(str(o.get("title", ""))), 140)
        body = trunc(redact(str(o.get("body", ""))), 700)
        if not title or not body:
            continue
        typ = config.normalize_type(o.get("type"))
        tags = o.get("tags", "")
        if isinstance(tags, list):
            tags = ",".join(str(t).strip() for t in tags if str(t).strip())
        status = o.get("status") if o.get("status") in ("active", "quarantined") else "active"
        reason = str(o.get("reason", ""))
        # Second line of defense: a guard-checked preference is only active if it came from the user.
        if "origin" in o and typ == "preference" and o.get("origin") != "user" and status == "active":
            status, reason = "quarantined", "preference not from the user"
        cur = con.execute(
            "INSERT OR IGNORE INTO observations(ts,session_id,project,agent,type,title,body,tags,source,hash,"
            "status,origin,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), session_id, project, agent, typ, title, body, str(tags)[:200], source,
             obs_hash(project, title), status, str(o.get("origin", ""))[:20], reason[:200]))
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
