"""Small helpers shared across modules."""
import datetime as dt
import os
from pathlib import Path

from . import config


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    """Append to memo.log (owner-only file). Messages can quote model output, so they are masked."""
    from .redaction import redact
    config.logs_dir().mkdir(parents=True, exist_ok=True)
    path = config.logs_dir() / "memo.log"
    fd = os.open(str(path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write("%s %s\n" % (now_iso(), redact(str(msg)).replace("\n", " ")))


def short_project(p: str) -> str:
    """Show paths under the home directory as `~/...`."""
    home = Path.home()
    for base in (home, home.resolve()):  # macOS: /var is a symlink to /private/var
        try:
            rel = Path(p).relative_to(base)
        except ValueError:
            continue
        return "~" if str(rel) == "." else "~/" + str(rel)
    return p


def trunc(s, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"
