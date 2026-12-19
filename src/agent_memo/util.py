"""Small helpers shared across modules."""
import datetime as dt
import functools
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


REPO_MARKERS = (".git", ".hg", ".svn", ".jj")


@functools.lru_cache(maxsize=512)
def inside_repo(cwd: str) -> bool:
    """Is `cwd` inside a version-controlled working tree? Then its subfolders belong to the same
    project. A plain folder of projects (~/projects, ~/work) is not one: a session started there
    must not pull in every project below it."""
    if not cwd or not os.path.isabs(cwd):  # hooks always give an absolute path
        return False
    home = os.path.realpath(os.path.expanduser("~"))
    p = os.path.realpath(cwd)
    while True:
        if p == home:
            return False
        if any(os.path.exists(os.path.join(p, m)) for m in REPO_MARKERS):
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


def path_sep(p: str) -> str:
    """The separator a path uses: a backslash for Windows paths, "/" otherwise."""
    return "\\" if "\\" in p and "/" not in p else "/"


def approx_tokens(text: str) -> int:
    """Rough token count (about four characters per token for English and code)."""
    return (len(text) + 3) // 4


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
