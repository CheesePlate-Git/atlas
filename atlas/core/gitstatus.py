"""Git status for folders inside a repository (branch, ahead/behind, per-file state)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field

_roots: dict[str, str | None] = {}


def available() -> bool:
    return bool(shutil.which("git"))


def repo_root(path: str) -> str | None:
    """The repository containing `path` (walks up looking for .git), cached. None on network drives, where
    every check can wait for the server."""
    from .devices import on_network
    path = os.path.abspath(path)
    if on_network(path):
        return None
    probe = []
    cur = path
    while True:
        if cur in _roots:
            res = _roots[cur]
            break
        probe.append(cur)
        if os.path.exists(os.path.join(cur, ".git")):
            res = cur
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            res = None
            break
        cur = parent
    for p in probe:
        _roots[p] = res
    return res


def forget_roots():
    _roots.clear()


@dataclass
class Status:
    root: str
    branch: str = ""
    ahead: int = 0
    behind: int = 0
    files: dict = field(default_factory=dict)      # absolute path -> code (M A D R U C)
    dirs: set = field(default_factory=set)         # folders that contain changes
    at: float = 0.0

    @property
    def changed(self) -> int:
        return len(self.files)


def _code(xy: str) -> str:
    if xy == "??":
        return "U"
    if "U" in xy or xy in ("AA", "DD"):
        return "C"
    for c in (xy[0], xy[1]):
        if c in "RC":
            return "R"
    if "D" in xy:
        return "D"
    if "A" in xy:
        return "A"
    return "M"


def status(root: str, progress=None, cancel=None, untracked=True) -> Status:
    r = subprocess.run(["git", "-C", root, "status", "--porcelain=v1", "-z", "-b",
                        f"--untracked-files={'normal' if untracked else 'no'}"],
                       capture_output=True, timeout=20, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    st = Status(root, at=time.time())
    if r.returncode != 0:
        return st
    parts = r.stdout.decode("utf-8", "surrogateescape").split("\0")
    i = 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if not e:
            continue
        if e.startswith("## "):
            head = e[3:]
            br = head.split("...")[0].split(" [")[0]
            st.branch = br.replace("No commits yet on ", "")
            if "[" in head:
                info = head[head.index("[") + 1:head.rindex("]")] if "]" in head else ""
                for part in info.split(","):
                    part = part.strip()
                    if part.startswith("ahead "):
                        st.ahead = int(part[6:] or 0)
                    elif part.startswith("behind "):
                        st.behind = int(part[7:] or 0)
            continue
        xy, rel = e[:2], e[3:]
        if xy[0] in "RC":
            i += 1          # the original name follows a rename
        full = os.path.normpath(os.path.join(root, rel.rstrip("/")))
        code = _code(xy)
        st.files[full] = code
        d = os.path.dirname(full)
        while len(d) >= len(root):
            st.dirs.add(d)
            if d == root:
                break
            d = os.path.dirname(d)
        if rel.endswith("/"):           # untracked folder: everything inside is new
            st.dirs.add(full)
    return st
