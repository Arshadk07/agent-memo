"""Paths and tunables. Everything is read lazily so tests and users can override
locations with environment variables at any time."""
import os
import shutil
from pathlib import Path
from typing import Any

TYPES = ("decision", "preference", "gotcha", "fact", "progress", "todo")


def normalize_type(value) -> str:
    """The one place a note's type is decided. The guard and the store must both use it, so a
    type the guard checked is exactly the type that gets stored (" Preference" is a preference)."""
    typ = str(value if value is not None else "fact").strip().lower()
    return typ if typ in TYPES else "fact"

CONFIG: dict[str, Any] = {
    "stop_min_bytes": 20_000,   # Stop: capture only if the transcript grew by >= this
    "stop_min_secs": 480,       # ...and >= this many seconds since the last capture
    "force_min_bytes": 1_500,   # PreCompact/SessionEnd: capture if it grew by >= this
    "max_chars": 90_000,        # condensed transcript cap sent to the extractor
    "msg_cap": 1_500,           # per user/assistant message cap
    "tool_cap": 220,            # per tool call / tool result cap
    "inject_project": 12,       # project observations injected at SessionStart
    "inject_global": 6,         # cross-project preferences injected
    "inject_days": 90,
    "context_style": "index",   # session start: "index" (titles + the user's words) or "full"
    "index_sessions": True,     # keep what the user and agent said, for `memo search --sessions`
    "session_days": 365,        # and drop it after this many days
    "recall_per_prompt": 3,     # related notes added to each prompt (0 turns it off)
    "context_tokens": 1500,     # most memory a session starts with (approximate tokens)
    "prompt_tokens": 300,       # most memory added to one prompt
    "extract_timeout": 300,
    "max_read_bytes": 40_000_000,  # never load more than this of a transcript per capture
    "lock_stale_secs": 900,
}


def home() -> Path:
    """Where the database, logs and optional prompt override live."""
    return Path(os.environ.get("MEMO_HOME") or Path.home() / ".agent-memo")


def db_path() -> Path:
    return home() / "memo.db"


def state_dir() -> Path:
    return home() / "state"


def logs_dir() -> Path:
    return home() / "logs"


def prompt_override() -> Path:
    """Drop an `extract.md` here to change what gets remembered."""
    return home() / "extract.md"


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_projects_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def agent_bin(agent: str) -> str:
    """Resolve the CLI used for extraction: env override, then PATH, then a common install path."""
    env_key = "MEMO_%s_BIN" % agent.upper()
    if os.environ.get(env_key):
        return os.environ[env_key]
    found = shutil.which(agent)
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / agent)


def extractor_model(agent: str):
    """Model passed to the extractor CLI. `None` means the CLI's own default."""
    env = os.environ.get("MEMO_%s_MODEL" % agent.upper())
    if env:
        return env
    return "haiku" if agent == "claude" else None
