import io
import json

import pytest

from agent_recall import store
from agent_recall.cli import main
from agent_recall.extract import parse_items

from conftest import ITEMS, codex_transcript, claude_transcript, write_jsonl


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


def test_extractor_can_be_forced(fake_agents, tmp_path, monkeypatch):
    monkeypatch.setenv("RECALL_EXTRACTOR", "codex")
    path = write_jsonl(tmp_path / "s.jsonl", claude_transcript())
    main(["capture", "--session", "sid-2", "--transcript", str(path), "--cwd", "/work/proj"])
    assert json.loads(fake_agents.read_text().splitlines()[-1])["agent"] == "codex"


def test_session_start_hook_injects_context(monkeypatch, capsys):
    con = store.connect()
    store.store(con, ITEMS, "s1", "/work/proj")
    store.store(con, [{"type": "preference", "title": "Keep summaries short", "body": "One or two lines."}],
                "s2", "/elsewhere")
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
    monkeypatch.setenv("RECALL_NESTED", "1")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": "/work/proj"})))
    assert main(["hook", "SessionStart"]) == 0
    assert capsys.readouterr().out == ""


def test_setup_prints_valid_codex_toml(capsys):
    tomllib = pytest.importorskip("tomllib")
    main(["setup", "codex"])
    cfg = tomllib.loads(capsys.readouterr().out)
    for event in ("SessionStart", "Stop", "PreCompact", "SessionEnd"):
        command = cfg["hooks"][event][0]["hooks"][0]["command"]
        assert command.endswith("-m agent_recall hook %s --agent codex" % event)
