"""Small helpers shared across modules."""
import datetime as dt
from pathlib import Path

from . import config


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    config.logs_dir().mkdir(parents=True, exist_ok=True)
    with open(config.logs_dir() / "memo.log", "a") as f:
        f.write("%s %s\n" % (now_iso(), msg))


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
