"""Add or remove agent-memo's hooks and skills in an agent's own config, safely.

Every write follows the same rules:
- back up the existing file next to it before changing anything,
- validate the new content (TOML or JSON) and leave the file untouched if it would break,
- write atomically, so a crash never leaves a half-written config,
- only touch what agent-memo added, so `--remove` restores the user's config.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config
from .transcripts import CLAUDE, CODEX
from .util import short_project

HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "PreCompact", "SessionEnd")
# Our hook commands, old and new: `python -m agent_memo hook ...` or `.../bin/memo hook ...`.
OURS = re.compile(r"""(-m\s+agent_memo|[\\/]memo(\.exe)?["']?)\s+hook\s+(%s)\b""" % "|".join(HOOK_EVENTS))
BLOCK_BEGIN = "# >>> agent-memo hooks (managed by `memo setup codex --write`) >>>"
BLOCK_END = "# <<< agent-memo hooks <<<"
SKILLS_DIR = Path(__file__).parent / "skills"
SKILL_OWNER_MARK = "agent-memo"


class SetupError(Exception):
    """The config was left unchanged; the message says why and what to do."""


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def launcher() -> list:
    """How hooks start memo. Agents run hooks from inside the project, and `python -m` puts the
    current folder first on the import path, so a repo with its own `agent_memo/` folder could
    run its code. The console script (next to this Python) imports from its own environment
    only; when it is missing, `-I` keeps the current folder and PYTHON* variables out."""
    exe = Path(sys.executable)
    for name in ("memo", "memo.exe"):
        script = exe.parent / name
        if script.is_file():
            return [str(script)]
    found = shutil.which("memo")  # e.g. `pip install --user` puts it in ~/.local/bin
    if found and works([found]):
        return [str(Path(found).resolve())]
    return [sys.executable, "-I", "-m", "agent_memo"]


def works(cmd: list) -> bool:
    """Does this command start memo, from a folder that has nothing of ours in it?"""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(cmd + ["--version"], cwd=tmp, capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and r.stdout.startswith("memo ")
    except (OSError, subprocess.SubprocessError):
        return False


def is_ours(command: str) -> bool:
    return bool(OURS.search(command or ""))


def hook_command(event: str, agent: str) -> str:
    return " ".join('"%s"' % part if i == 0 else part for i, part in enumerate(launcher())) + \
        " hook %s --agent %s" % (event, agent)


def check_interpreter() -> None:
    """Refuse to wire hooks to a Python that will disappear (uvx cache, temp dirs)."""
    exe = sys.executable
    if os.environ.get("MEMO_ALLOW_TEMP"):
        return
    temporary = ("/uv/cache/", "/.cache/uv/", "/archive-v0/", "/tmp/", "/private/var/folders/", "\\Temp\\")
    if any(part in exe for part in temporary):
        raise SetupError(
            "memo is running from a temporary environment (%s). Hooks would break when it is cleaned up.\n"
            "Install it permanently first: `pipx install agent-memo-cli` or `uv tool install agent-memo-cli`.\n"
            "(If this environment is permanent, set MEMO_ALLOW_TEMP=1 and run setup again.)" % exe)


# --------------------------------------------------------------------------- file helpers


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = path.with_name("%s.bak-agent-memo-%s" % (path.name, stamp))
    shutil.copy2(path, dest)
    return dest


def _atomic_write(path: Path, text: str) -> None:
    path = path.resolve()  # write through a symlinked config (dotfiles repos), don't replace the link
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".%s." % path.name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _show(path: Path) -> str:
    return short_project(str(path))


def _write(path: Path, old: str, new: str, messages: list) -> None:
    if new == old:
        messages.append("%s already up to date." % _show(path))
        return
    backup = _backup(path)
    _atomic_write(path, new)
    messages.append("Updated %s%s." % (_show(path), " (backup: %s)" % backup.name if backup else ""))


# ------------------------------------------------------------------------------- codex


def codex_block() -> str:
    parts = []
    for ev in HOOK_EVENTS:
        parts.append("[[hooks.%s]]\n[[hooks.%s.hooks]]\ntype = \"command\"\ncommand = %s\ntimeout = 10\n"
                     % (ev, ev, json.dumps(hook_command(ev, CODEX))))  # a JSON string is a valid TOML basic string
    return "\n".join(parts)


def _strip_codex_block(text: str) -> str:
    start = text.find(BLOCK_BEGIN)
    if start < 0:
        return text
    end = text.find(BLOCK_END, start)
    if end < 0:
        raise SetupError("Found the start of the agent-memo block but not its end in config.toml; "
                         "fix or remove it by hand, then run this again.")
    before = text[:start].rstrip("\n")
    after = text[end + len(BLOCK_END):].lstrip("\n")
    if not before:
        return after
    return before + "\n" + ("\n" + after if after else "")


def _validate_toml(text: str, expect_ours: bool) -> None:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        if not expect_ours:  # removing only deletes our own marked block; nothing to validate it with
            return
        raise SetupError("Editing config.toml safely needs Python 3.11+ (to validate the result). "
                         "Run `memo setup codex` and paste the printed hooks yourself.") from None
    try:
        cfg = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SetupError("The updated config.toml would not be valid TOML (%s); nothing was changed. "
                         "Your config may define `hooks` in a form this tool can't extend; "
                         "run `memo setup codex` and add the hooks by hand." % e) from None
    found = sum(is_ours(h.get("command", ""))
                for ev in HOOK_EVENTS for group in cfg.get("hooks", {}).get(ev, []) for h in group.get("hooks", []))
    if expect_ours and found != len(HOOK_EVENTS):
        raise SetupError("Validation failed: expected %d agent-memo hooks after the edit, found %d; nothing was changed."
                         % (len(HOOK_EVENTS), found))


def install_codex(messages: list) -> None:
    path = config.codex_home() / "config.toml"
    old = path.read_text() if path.exists() else ""
    base = _strip_codex_block(old)
    if is_ours(base):
        raise SetupError("%s already has agent-memo hooks that were added by hand. Remove those first "
                         "(or keep them and skip --write)." % path)
    new = (base.rstrip("\n") + "\n\n" if base.strip() else "") + BLOCK_BEGIN + "\n" + codex_block() + BLOCK_END + "\n"
    _validate_toml(new, expect_ours=True)
    _write(path, old, new, messages)
    messages.append("Codex asks you to review new hooks: approve the 4 agent-memo hooks the next time you start it.")


def remove_codex(messages: list) -> None:
    path = config.codex_home() / "config.toml"
    if not path.exists():
        messages.append("%s does not exist; nothing to remove." % _show(path))
        return
    old = path.read_text()
    new = _strip_codex_block(old)
    if is_ours(new):
        messages.append("Note: %s still has agent-memo hooks outside the managed block; remove them by hand." % path)
    _validate_toml(new, expect_ours=False)
    _write(path, old, new, messages)


# ------------------------------------------------------------------------------ claude


def _load_claude_settings(path: Path):
    if not path.exists():
        return "", {}
    old = path.read_text()
    try:
        data = json.loads(old) if old.strip() else {}
    except ValueError as e:
        raise SetupError("%s is not valid JSON (%s); nothing was changed." % (path, e)) from None
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise SetupError("%s has an unexpected shape; add the hooks by hand (`memo setup claude`)." % path)
    return old, data


def _without_ours(groups):
    return [g for g in groups if not any(is_ours(h.get("command", "")) for h in g.get("hooks", []))]


def install_claude(messages: list) -> None:
    path = claude_dir() / "settings.json"
    old, data = _load_claude_settings(path)
    hooks = data.setdefault("hooks", {})
    for ev in HOOK_EVENTS:
        groups = _without_ours(hooks.get(ev, []))
        groups.append({"hooks": [{"type": "command", "command": hook_command(ev, CLAUDE), "timeout": 10}]})
        hooks[ev] = groups
    _write(path, old, json.dumps(data, indent=2, ensure_ascii=False) + "\n", messages)


def remove_claude(messages: list) -> None:
    path = claude_dir() / "settings.json"
    old, data = _load_claude_settings(path)
    hooks = data.get("hooks", {})
    for ev in list(hooks):
        kept = _without_ours(hooks[ev])
        if kept:
            hooks[ev] = kept
        else:
            del hooks[ev]
    if "hooks" in data and not hooks:
        del data["hooks"]
    if not old:
        messages.append("%s does not exist; nothing to remove." % _show(path))
        return
    _write(path, old, json.dumps(data, indent=2, ensure_ascii=False) + "\n", messages)


# ------------------------------------------------------------------------------ skills


def _skills_root(agent: str) -> Path:
    return (config.codex_home() if agent == CODEX else claude_dir()) / "skills"


def install_skills(agent: str, messages: list) -> None:
    for src in sorted(SKILLS_DIR.iterdir()):
        dest = _skills_root(agent) / src.name / "SKILL.md"
        body = (src / "SKILL.md").read_text()
        if dest.exists():
            current = dest.read_text()
            if current == body:
                continue
            if SKILL_OWNER_MARK not in current:  # someone else's skill with the same name
                messages.append("Skipped skill %s: %s exists and is not agent-memo's." % (src.name, _show(dest)))
                continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(dest, body)
        messages.append("Installed skill %s -> %s" % (src.name, _show(dest.parent)))


def remove_skills(agent: str, messages: list) -> None:
    for src in sorted(SKILLS_DIR.iterdir()):
        dest = _skills_root(agent) / src.name
        skill = dest / "SKILL.md"
        if skill.exists() and SKILL_OWNER_MARK in skill.read_text():
            shutil.rmtree(dest)
            messages.append("Removed skill %s" % _show(dest))


# -------------------------------------------------------------------------------- entry


def installed_agents() -> list:
    """Agents whose config has agent-memo hooks."""
    found = []
    codex = config.codex_home() / "config.toml"
    if codex.exists() and is_ours(codex.read_text(errors="ignore")):
        found.append(CODEX)
    claude = claude_dir() / "settings.json"
    if claude.exists() and is_ours(claude.read_text(errors="ignore")):
        found.append(CLAUDE)
    return found


def missing_events(agent: str) -> list:
    """Hook events agent-memo should have in this agent's config but doesn't (an install from an
    older version: re-running setup adds them)."""
    path = config.codex_home() / "config.toml" if agent == CODEX else claude_dir() / "settings.json"
    text = path.read_text(errors="ignore") if path.exists() else ""
    have = {m.groups()[-1] for m in OURS.finditer(text)}
    return [ev for ev in HOOK_EVENTS if ev not in have]


def setup(agent: str, remove: bool = False) -> list:
    """Install (or remove) hooks and skills for one agent. Returns human-readable messages."""
    messages: list = []
    if remove:
        (remove_codex if agent == CODEX else remove_claude)(messages)
        remove_skills(agent, messages)
        return messages
    check_interpreter()
    if not works(launcher()):
        raise SetupError("memo could not be started the way hooks would start it (%s). Install it with "
                         "`pipx install agent-memo-cli` and run setup again." % " ".join(launcher()))
    (install_codex if agent == CODEX else install_claude)(messages)
    install_skills(agent, messages)
    return messages
