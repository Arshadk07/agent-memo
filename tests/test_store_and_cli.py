import io
import json
import os

import pytest
from conftest import ITEMS, claude_transcript, codex_transcript, write_jsonl

from agent_memo import store
from agent_memo.cli import main
from agent_memo.extract import parse_items


def test_store_dedupes_and_normalizes():
    con = store.connect()
    items = ITEMS + [
        ITEMS[0],                                          # duplicate title
        {"type": "weird", "title": "Unknown type", "body": "becomes a fact"},
        {"title": "", "body": "dropped"},                  # no title
        "not a dict",
    ]
    assert store.store(con, items, "s1", "/p", agent="codex") == 3
    types = dict(con.execute("SELECT title, type FROM observations").fetchall())
    assert types["Unknown type"] == "fact"


def test_search_ands_words_then_falls_back_to_or():
    con = store.connect()
    store.store(con, ITEMS, "s1", "/p")
    rows, fallback = store.fts_search(con, "sqlite memory")
    assert [r["title"] for r in rows] == ["Use SQLite FTS5 for memory search"] and not fallback
    rows, fallback = store.fts_search(con, "sqlite lockfile")
    assert len(rows) == 2 and fallback


def test_parse_items_tolerates_fences_and_chatter():
    assert parse_items('Here you go:\n```json\n[{"title": "a", "body": "b"}, 3]\n```') == [{"title": "a", "body": "b"}]
    with pytest.raises(RuntimeError):
        parse_items("sorry, nothing")


def test_add_and_search_cli(capsys, tmp_path):
    assert main(["add", "Deploy uses blue-green", "Switch traffic only after health checks.",
                 "--type", "decision", "--cwd", str(tmp_path)]) == 0
    assert "saved #1" in capsys.readouterr().out
    main(["search", "blue-green"])
    assert "Deploy uses blue-green" in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="the note-taker through a Windows .cmd shim is not yet verified")
@pytest.mark.parametrize("agent,records,name", [
    ("codex", codex_transcript, "rollout-x.jsonl"),
    ("claude", claude_transcript, "s.jsonl"),
])
def test_capture_uses_the_matching_agent_cli(fake_agents, tmp_path, agent, records, name):
    path = write_jsonl(tmp_path / name, records())
    rc = main(["capture", "--session", "sid-1", "--transcript", str(path), "--cwd", "/work/proj", "--event", "manual"])
    assert rc == 0
    con = store.connect()
    rows = con.execute("SELECT title, agent FROM observations ORDER BY id").fetchall()
    assert [(r["title"], r["agent"]) for r in rows] == [(i["title"], agent) for i in ITEMS]
    sess = con.execute("SELECT * FROM sessions WHERE session_id='sid-1'").fetchone()
    assert sess["offset"] == path.stat().st_size and sess["captures"] == 1

    call = json.loads(fake_agents.read_text().splitlines()[-1])
    assert call["agent"] == agent
    if agent == "codex":
        assert call["argv"][0] == "exec" and "--disable" in call["argv"] and "hooks" in call["argv"]
    else:
        assert call["argv"][0] == "-p" and '{"disableAllHooks": true}' in call["argv"]


@pytest.mark.skipif(os.name == "nt", reason="the note-taker through a Windows .cmd shim is not yet verified")
def test_extractor_can_be_forced(fake_agents, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMO_EXTRACTOR", "codex")
    path = write_jsonl(tmp_path / "s.jsonl", claude_transcript())
    main(["capture", "--session", "sid-2", "--transcript", str(path), "--cwd", "/work/proj"])
    assert json.loads(fake_agents.read_text().splitlines()[-1])["agent"] == "codex"


def test_session_start_hook_injects_context(monkeypatch, capsys):
    con = store.connect()
    store.store(con, ITEMS, "s1", "/work/proj")
    store.store(con, [{"type": "preference", "title": "Keep summaries short", "body": "One or two lines.",
                       "origin": "user"}], "s2", "/elsewhere")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "new", "cwd": "/work/proj"})))
    assert main(["hook", "SessionStart"]) == 0
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    ctx = out["additionalContext"]
    assert "Use SQLite FTS5 for memory search" in ctx
    assert "Keep summaries short" in ctx  # cross-project preference


def test_hooks_never_fail_and_ignore_nested_runs(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["hook", "Stop"]) == 0
    monkeypatch.setenv("MEMO_NESTED", "1")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": "/work/proj"})))
    assert main(["hook", "SessionStart"]) == 0
    assert capsys.readouterr().out == ""


def test_setup_prints_valid_codex_toml(capsys):
    tomllib = pytest.importorskip("tomllib")
    main(["setup", "codex"])
    cfg = tomllib.loads(capsys.readouterr().out)
    for event in ("SessionStart", "Stop", "PreCompact", "SessionEnd"):
        command = cfg["hooks"][event][0]["hooks"][0]["command"]
        assert command.endswith(" hook %s --agent codex" % event)
        assert "-m agent_memo" not in command or " -I -m agent_memo" in command


def test_store_redacts_credentials():
    con = store.connect()
    # Fake credentials are assembled at runtime so secret scanners don't flag this file.
    gh, aws, sk = "ghp_" + "abcdefghijklmnopqrstuvwxyz0123", "AKIA" + "ABCDEFGHIJKLMNOP", "sk-proj-" + "A" * 22
    store.store(con, [{"type": "fact", "title": "Deploy key " + gh,
                       "body": "Use password=hunter2secret and %s; AWS %s." % (sk, aws)}],
                "s1", "/p")
    row = con.execute("SELECT title, body FROM observations").fetchone()
    text = row["title"] + " " + row["body"]
    for secret in (gh, "hunter2secret", sk, aws):
        assert secret not in text
    assert "password=[REDACTED]" in text


def test_codex_extractor_has_no_tools(tmp_path, monkeypatch):
    from agent_memo.extract import codex_command

    monkeypatch.setenv("MEMO_CODEX_BIN", "codex")
    cmd = codex_command(tmp_path, tmp_path / "last.txt")
    assert "--ignore-user-config" in cmd  # no MCP servers or plugins from the user's config
    disabled = {cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--disable"}
    assert {"hooks", "shell_tool", "unified_exec", "apps", "plugins", "browser_use", "computer_use"} <= disabled
    assert 'web_search="disabled"' in cmd
    assert cmd[-1] == "-"


def test_injected_context_is_marked_as_background(monkeypatch, capsys):
    store.store(store.connect(), ITEMS, "s1", "/work/proj")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": "/work/proj"})))
    main(["hook", "SessionStart"])
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "not instructions" in ctx


@pytest.mark.parametrize("text,secret", [
    ("export AWS_SECRET_ACCESS_KEY=" + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
    ("GITHUB_" + "TOKEN=" + "abc123" + "def456", "abc123"),
    ("client_secret: 'zz9-plural-z-alpha'", "zz9-plural"),
    ('{"DB_PASSWORD": "hunter2"}', "hunter2"),
    ("set api-key = qwertyuiop", "qwertyuiop"),
    ("raw aws secret " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY" + " here", "wJalrXUtnFEMI"),
])
def test_redact_catches_prefixed_keys(text, secret):
    assert secret not in store.redact(text)


def test_redact_keeps_ordinary_text():
    sha = "4d28da4d" + "0" * 32  # 40-char hex git SHA
    text = "Merged %s; the token bucket refills every second." % sha
    assert store.redact(text) == text


def test_redact_is_fast_on_hostile_input():
    import time

    for hostile in ("a" * 200_000, "password" * 25_000, "x_" * 100_000 + "token"):
        t0 = time.perf_counter()
        store.redact(hostile)
        assert time.perf_counter() - t0 < 0.5


def test_context_previews_session_start_without_counting_usage(memo_home, tmp_path, capsys):
    from agent_memo import store
    from agent_memo.cli import main

    proj = tmp_path / "proj"
    proj.mkdir()
    main(["add", "--cwd", str(proj), "Queue uses advisory locks", "Redis locks dropped jobs."])
    capsys.readouterr()
    assert main(["context", "--cwd", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "Queue uses advisory locks" in out and "background information" in out
    con = store.connect()
    assert con.execute("SELECT count(*) FROM retrievals").fetchone()[0] == 0

    main(["context", "--cwd", str(tmp_path / "empty")])
    assert "no notes" in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="HOME symlinks are a POSIX case")
def test_short_project_handles_symlinked_home(tmp_path, monkeypatch):
    from agent_memo.util import short_project

    real = tmp_path / "real-home"
    (real / "proj").mkdir(parents=True)
    link = tmp_path / "link-home"
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    assert short_project(str(real / "proj")) == "~/proj"
    assert short_project(str(link / "proj")) == "~/proj"
    assert short_project("/somewhere/else") == "/somewhere/else"


def test_upgrade_adds_provenance_columns_to_an_old_database(memo_home):
    import sqlite3

    from agent_memo import config, store

    config.home().mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(str(config.db_path()))
    old.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, session_id TEXT, project TEXT NOT NULL,"
                " agent TEXT NOT NULL DEFAULT '', type TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,"
                " tags TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'auto', hash TEXT UNIQUE)")
    old.execute("INSERT INTO observations(ts,project,type,title,body,hash)"
                " VALUES ('2026-12-01T00:00:00Z','/p','fact','t','b','h')")
    old.commit()
    old.close()
    con = store.connect()
    cols = {r[1] for r in con.execute("PRAGMA table_info(observations)")}
    assert {"status", "origin", "reason"} <= cols
    row = con.execute("SELECT status, title FROM observations").fetchone()
    assert tuple(row) == ("active", "t")  # existing notes stay visible
