"""`memo setup --write/--remove` edits real agent configs, so it is tested hardest:
backups, validation, idempotence, exact restore, and never clobbering what isn't ours."""
import json
import sys

import pytest

from agent_memo import install
from agent_memo.cli import main

try:
    import tomllib
except ImportError:  # Python 3.10: Codex config writes are validated only on 3.11+
    tomllib = None
needs_toml = pytest.mark.skipif(sys.version_info < (3, 11), reason="Codex config validation needs tomllib")

USER_TOML = '''model = "gpt-5.6-luna"
approval_policy = "on-request"

[mcp_servers.docs]
command = "docs-mcp"

[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = "notify-send done"
'''


@pytest.fixture
def homes(tmp_path, monkeypatch):
    codex, claude = tmp_path / "codex", tmp_path / "claude"
    codex.mkdir()
    claude.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setattr(install.sys, "executable", "/opt/pipx/venvs/agent-memo/bin/python")
    monkeypatch.setattr(install, "works", lambda cmd: True)  # the fake interpreter above can't run
    monkeypatch.setattr(install.shutil, "which", lambda name: None)  # ignore a memo on this PATH
    return codex, claude


def backups(folder):
    return sorted(p.name for p in folder.iterdir() if ".bak-agent-memo-" in p.name)


@needs_toml
def test_codex_write_keeps_user_config_and_adds_valid_hooks(homes):
    codex, _ = homes
    cfg = codex / "config.toml"
    cfg.write_text(USER_TOML)

    assert main(["setup", "codex", "--write"]) == 0

    parsed = tomllib.loads(cfg.read_text())
    assert parsed["model"] == "gpt-5.6-luna"
    assert parsed["mcp_servers"]["docs"]["command"] == "docs-mcp"
    stop_commands = [h["command"] for g in parsed["hooks"]["Stop"] for h in g["hooks"]]
    assert stop_commands[0] == "notify-send done"  # the user's own hook is untouched
    assert stop_commands[1].endswith("-m agent_memo hook Stop --agent codex")
    for event in install.HOOK_EVENTS:
        assert any(install.is_ours(h["command"]) for g in parsed["hooks"][event] for h in g["hooks"])
    assert len(backups(codex)) == 1
    assert (codex / backups(codex)[0]).read_text() == USER_TOML
    assert (codex / "skills" / "memo-recall" / "SKILL.md").exists()


@needs_toml
def test_codex_write_twice_is_idempotent_and_remove_restores_exactly(homes):
    codex, _ = homes
    cfg = codex / "config.toml"
    cfg.write_text(USER_TOML)
    main(["setup", "codex", "--write"])
    once = cfg.read_text()
    main(["setup", "codex", "--write"])
    assert cfg.read_text() == once
    assert len(backups(codex)) == 1  # no-op writes make no new backup

    assert main(["setup", "codex", "--remove"]) == 0
    assert cfg.read_text() == USER_TOML
    assert not (codex / "skills" / "memo-recall").exists()


@needs_toml
def test_codex_write_creates_config_when_missing(homes):
    codex, _ = homes
    main(["setup", "codex", "--write"])
    parsed = tomllib.loads((codex / "config.toml").read_text())
    assert set(install.HOOK_EVENTS) <= set(parsed["hooks"])
    main(["setup", "codex", "--remove"])
    assert (codex / "config.toml").read_text() == ""


@needs_toml
def test_codex_write_refuses_when_result_would_be_invalid(homes, capsys):
    codex, _ = homes
    cfg = codex / "config.toml"
    original = 'hooks = { Stop = "not a list" }\n'
    cfg.write_text(original)
    assert main(["setup", "codex", "--write"]) == 1
    assert "nothing was changed" in capsys.readouterr().err
    assert cfg.read_text() == original
    assert backups(codex) == []


@needs_toml
def test_codex_write_refuses_hand_added_hooks(homes, capsys):
    codex, _ = homes
    cfg = codex / "config.toml"
    cfg.write_text("[[hooks.Stop]]\n[[hooks.Stop.hooks]]\ntype = \"command\"\n"
                   "command = 'python -m agent_memo hook Stop'\n")
    before = cfg.read_text()
    assert main(["setup", "codex", "--write"]) == 1
    assert "added by hand" in capsys.readouterr().err
    assert cfg.read_text() == before


def test_claude_write_merges_and_remove_restores(homes):
    _, claude = homes
    settings = claude / "settings.json"
    user = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]},
            "permissions": {"allow": ["Bash(ls)"]}}
    settings.write_text(json.dumps(user, indent=2) + "\n")

    assert main(["setup", "claude", "--write"]) == 0
    data = json.loads(settings.read_text())
    assert data["model"] == "opus" and data["permissions"] == user["permissions"]
    assert data["hooks"]["Stop"][0] == user["hooks"]["Stop"][0]
    assert install.is_ours(data["hooks"]["Stop"][1]["hooks"][0]["command"])
    assert set(install.HOOK_EVENTS) <= set(data["hooks"])
    assert len(backups(claude)) == 1

    main(["setup", "claude", "--write"])  # idempotent
    assert len(json.loads(settings.read_text())["hooks"]["Stop"]) == 2

    main(["setup", "claude", "--remove"])
    assert json.loads(settings.read_text()) == user


def test_claude_write_refuses_invalid_json(homes, capsys):
    _, claude = homes
    settings = claude / "settings.json"
    settings.write_text("{ not json")
    assert main(["setup", "claude", "--write"]) == 1
    assert "not valid JSON" in capsys.readouterr().err
    assert settings.read_text() == "{ not json"


@needs_toml
def test_skills_never_overwrite_someone_elses(homes):
    codex, _ = homes
    theirs = codex / "skills" / "memo-recall" / "SKILL.md"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("---\nname: memo-recall\n---\nA different tool's skill.\n")
    messages = install.setup("codex")
    assert theirs.read_text().endswith("A different tool's skill.\n")
    assert any("Skipped skill memo-recall" in m for m in messages)
    install.setup("codex", remove=True)
    assert theirs.exists()  # --remove only deletes agent-memo's own skills


def test_refuses_temporary_interpreter(homes, monkeypatch, capsys):
    codex, _ = homes
    monkeypatch.setattr(install.sys, "executable", "/Users/x/.cache/uv/archive-v0/abc/bin/python")
    assert main(["setup", "codex", "--write"]) == 1
    assert "temporary environment" in capsys.readouterr().err
    assert not (codex / "config.toml").exists()


def test_print_mode_writes_nothing(homes, capsys):
    codex, claude = homes
    main(["setup", "codex"])
    main(["setup", "claude"])
    assert "[[hooks.SessionStart]]" in capsys.readouterr().out
    assert list(codex.iterdir()) == [] and list(claude.iterdir()) == []


def test_setup_refuses_when_memo_cannot_start_from_a_hook(homes, monkeypatch, capsys):
    monkeypatch.setattr(install, "works", lambda cmd: False)
    assert main(["setup", "claude", "--write"]) == 1
    assert "could not be started" in capsys.readouterr().err


def test_codex_hook_command_is_a_valid_toml_string_for_any_path(homes, monkeypatch):
    if tomllib is None:
        pytest.skip("needs tomllib")
    monkeypatch.setattr(install, "launcher", lambda: ["/Users/o'brien/.local/bin/memo"])
    parsed = tomllib.loads(install.codex_block())
    assert parsed["hooks"]["Stop"][0]["hooks"][0]["command"].startswith('"/Users/o\'brien/.local/bin/memo" hook Stop')


def test_works_rejects_a_command_that_is_not_memo(tmp_path):
    assert not install.works([sys.executable, "-c", "print('hello')"])
    assert install.works([sys.executable, "-I", "-m", "agent_memo"])


def test_doctor_names_hook_events_an_older_install_lacks(homes):
    codex, claude = homes
    assert main(["setup", "claude", "--write"]) == 0
    assert install.missing_events(install.CLAUDE) == []
    settings = claude / "settings.json"
    data = json.loads(settings.read_text())
    del data["hooks"]["UserPromptSubmit"]  # what a 0.3 install looks like
    settings.write_text(json.dumps(data))
    assert install.missing_events(install.CLAUDE) == ["UserPromptSubmit"]
