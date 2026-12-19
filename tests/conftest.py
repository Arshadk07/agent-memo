import json
import os
import stat
import sys
import textwrap

import pytest


@pytest.fixture(autouse=True)
def memo_home(tmp_path, monkeypatch):
    """Every test gets its own empty memory directory."""
    home = tmp_path / "memo-home"
    monkeypatch.setenv("MEMO_HOME", str(home))
    monkeypatch.delenv("MEMO_NESTED", raising=False)
    monkeypatch.delenv("MEMO_EXTRACTOR", raising=False)
    for var in ("MEMO_CONTEXT_STYLE", "MEMO_INDEX_SESSIONS", "MEMO_RECALL_PER_PROMPT"):
        monkeypatch.delenv(var, raising=False)
    # pytest has no terminal, so memo would think an agent is running it: by default act as a person.
    # Tests about what an agent may do set this to True themselves.
    monkeypatch.setattr("agent_memo.cli.in_agent_session", lambda: False)
    yield home
    from agent_memo import store
    store.close_all()


def write_jsonl(path, records, trailing_newline=True):
    text = "\n".join(json.dumps(r) for r in records)
    path.write_text(text + ("\n" if trailing_newline else ""))
    return path


ITEMS = [
    {"type": "decision", "title": "Use SQLite FTS5 for memory search",
     "body": "Chosen because it needs no service and ships with Python.", "tags": ["memo"]},
    {"type": "gotcha", "title": "uv sync rewrites the lockfile",
     "body": "Run with --frozen so the lockfile stays untouched.", "tags": ["uv"]},
]


@pytest.fixture
def fake_agents(tmp_path, monkeypatch):
    """Fake `claude` and `codex` CLIs that record their argv/stdin and reply with ITEMS."""
    calls = tmp_path / "calls.jsonl"
    reply = json.dumps(ITEMS)
    script = textwrap.dedent("""\
        #!{py}
        import json, sys
        argv = sys.argv[1:]
        prompt = sys.stdin.read()
        with open({calls!r}, "a") as f:
            f.write(json.dumps({{"agent": {agent!r}, "argv": argv, "stdin_len": len(prompt)}}) + "\\n")
        reply = {reply!r}
        if "-o" in argv:  # codex exec writes the last message to a file
            open(argv[argv.index("-o") + 1], "w").write(reply)
            print("progress noise that must be ignored")
        else:
            print("```json\\n" + reply + "\\n```")
        """)
    for agent in ("claude", "codex"):
        path = tmp_path / ("fake-" + agent)
        path.write_text(script.format(py=sys.executable, calls=str(calls), agent=agent, reply=reply))
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        if os.name == "nt":  # Windows runs no shebang scripts: wrap it the way npm wraps CLIs
            wrapper = tmp_path / ("fake-" + agent + ".cmd")
            wrapper.write_text('@"%s" "%s" %%*\r\n' % (sys.executable, path))
            path = wrapper
        monkeypatch.setenv("MEMO_%s_BIN" % agent.upper(), str(path))
    return calls


# ------------------------------------------------------------------ sample transcripts

def claude_transcript(cwd="/work/proj"):
    return [
        {"type": "user", "cwd": cwd, "sessionId": "c-1", "timestamp": "2026-12-01T10:00:00Z",
         "message": {"content": "Set up the search index"}},
        {"type": "user", "timestamp": "2026-12-01T10:00:01Z",
         "message": {"content": "<command-name>/clear</command-name>"}},
        {"type": "assistant", "timestamp": "2026-12-01T10:00:02Z",
         "message": {"content": [{"type": "text", "text": "I'll create the table."},
                                 {"type": "tool_use", "name": "Bash", "input": {"command": "sqlite3 x.db"}}]}},
        {"type": "user", "timestamp": "2026-12-01T10:00:03Z",
         "message": {"content": [{"type": "tool_result", "is_error": True, "content": "no such table"}]}},
        {"type": "assistant", "isSidechain": True, "timestamp": "2026-12-01T10:00:04Z",
         "message": {"content": [{"type": "text", "text": "subagent chatter"}]}},
        {"type": "assistant", "timestamp": "2026-12-01T10:00:05Z",
         "message": {"content": [{"type": "text", "text": "Fixed by creating it first."}]}},
    ]


def codex_transcript(cwd="/work/proj", sid="01a2-codex"):
    return [
        {"timestamp": "2026-12-02T09:00:00Z", "type": "session_meta",
         "payload": {"id": sid, "session_id": sid, "cwd": cwd, "originator": "codex_cli"}},
        {"timestamp": "2026-12-02T09:00:01Z", "type": "response_item",
         "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "sandbox rules"}]}},
        {"timestamp": "2026-12-02T09:00:01Z", "type": "response_item",
         "payload": {"type": "message", "role": "user",
                     "content": [{"type": "input_text", "text": "<environment_context><cwd>/work</cwd></environment_context>"}]}},
        {"timestamp": "2026-12-02T09:00:02Z", "type": "response_item",
         "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Why does the build fail?"}]}},
        {"timestamp": "2026-12-02T09:00:03Z", "type": "response_item",
         "payload": {"type": "reasoning", "summary": [], "encrypted_content": "gAAAA"}},
        {"timestamp": "2026-12-02T09:00:04Z", "type": "response_item",
         "payload": {"type": "function_call", "name": "exec_command",
                     "arguments": json.dumps({"cmd": "make build", "max_output_tokens": 500}), "call_id": "c1"}},
        {"timestamp": "2026-12-02T09:00:05Z", "type": "response_item",
         "payload": {"type": "function_call_output", "call_id": "c1", "output": "error: missing header"}},
        {"timestamp": "2026-12-02T09:00:06Z", "type": "response_item",
         "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": "*** Begin Patch\n*** Update File: a.c"}},
        {"timestamp": "2026-12-02T09:00:07Z", "type": "response_item",
         "payload": {"type": "custom_tool_call_output", "output": [{"type": "input_text", "text": "Success"}]}},
        {"timestamp": "2026-12-02T09:00:08Z", "type": "event_msg", "payload": {"type": "token_count"}},
        {"timestamp": "2026-12-02T09:00:09Z", "type": "response_item",
         "payload": {"type": "message", "role": "assistant",
                     "content": [{"type": "output_text", "text": "The include path was missing; patched it."}]}},
    ]
