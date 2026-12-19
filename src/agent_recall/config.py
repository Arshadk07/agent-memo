"""Paths and tunables. Everything is read lazily so tests and users can override
locations with environment variables at any time."""
import os
import shutil
from pathlib import Path

TYPES = ("decision", "preference", "gotcha", "fact", "progress", "todo")

CONFIG = {
    "stop_min_bytes": 20_000,   # Stop: capture only if the transcript grew by >= this
    "stop_min_secs": 480,       # ...and >= this many seconds since the last capture
    "force_min_bytes": 1_500,   # PreCompact/SessionEnd: capture if it grew by >= this
    "max_chars": 90_000,        # condensed transcript cap sent to the extractor
    "msg_cap": 1_500,           # per user/assistant message cap
    "tool_cap": 220,            # per tool call / tool result cap
    "inject_project": 12,       # project observations injected at SessionStart
    "inject_global": 6,         # cross-project preferences injected
    "inject_days": 90,
    "extract_timeout": 300,
    "max_read_bytes": 40_000_000,  # never load more than this of a transcript per capture
    "lock_stale_secs": 900,
}


def home() -> Path:
    """Where the database, logs and optional prompt override live."""
    return Path(os.environ.get("RECALL_HOME") or Path.home() / ".agent-recall")


def db_path() -> Path:
    return home() / "recall.db"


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
    return Path.home() / ".claude" / "projects"


def agent_bin(agent: str) -> str:
    """Resolve the CLI used for extraction: env override, then PATH, then a common install path."""
    env_key = "RECALL_%s_BIN" % agent.upper()
    if os.environ.get(env_key):
        return os.environ[env_key]
    found = shutil.which(agent)
    if found:
        return found
    return str(Path.home() / ".local" / "bin" / agent)


def extractor_model(agent: str):
    """Model passed to the extractor CLI. `None` means the CLI's own default."""
    env = os.environ.get("RECALL_%s_MODEL" % agent.upper())
    if env:
        return env
    return "haiku" if agent == "claude" else None
