"""Filter queries: words that must appear in the name, plus operators.

    ext:lua,py      extension            >100M  <4K        size
    type:image      kind (image, video, audio, doc, code, archive, font, program)
    today  yesterday  7d  2w  3mo  1y  12h      modified within that time
    >30d  <2w       modified longer ago than / within
    dir:  file:     only folders / only files
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from . import fmt

SIZE_UNITS = {"": 1, "b": 1, "k": 1024, "kb": 1024, "m": 1024 ** 2, "mb": 1024 ** 2,
              "g": 1024 ** 3, "gb": 1024 ** 3, "t": 1024 ** 4, "tb": 1024 ** 4}
TIME_UNITS = {"h": 3600, "d": 86400, "w": 7 * 86400, "mo": 30 * 86400, "y": 365 * 86400}
TYPES = {"image": "Images", "images": "Images", "img": "Images", "photo": "Images", "video": "Videos",
         "videos": "Videos", "audio": "Music", "music": "Music", "doc": "Documents", "docs": "Documents",
         "document": "Documents", "archive": "Archives", "archives": "Archives", "code": "Code", "font": "Fonts",
         "fonts": "Fonts", "program": "Programs", "programs": "Programs"}
_NUM = re.compile(r"^([<>]?)(\d+(?:\.\d+)?)([a-z]*)$")


@dataclass
class Query:
    words: list[str] = field(default_factory=list)
    exts: set[str] = field(default_factory=set)
    cats: set[str] = field(default_factory=set)
    min_size: int | None = None
    max_size: int | None = None
    newer: float | None = None      # modified at or after this time
    older: float | None = None      # modified before this time
    kind: str | None = None         # "dir" or "file"

    @property
    def has_ops(self) -> bool:
        return bool(self.exts or self.cats or self.kind or self.min_size is not None or self.max_size is not None
                    or self.newer is not None or self.older is not None)

    @property
    def empty(self) -> bool:
        return not self.words and not self.has_ops

    def match(self, n, low: str) -> bool:
        """n: a Node; low: its lower-case display name."""
        for w in self.words:
            if w not in low:
                return False
        if self.kind is not None and (self.kind == "dir") != n.is_dir:
            return False
        if self.exts or self.cats:
            if n.is_dir:
                return False
            if self.exts and fmt.ext(low) not in self.exts:
                return False
            if self.cats and fmt.category(low) not in self.cats:
                return False
        if self.min_size is not None and n.size < self.min_size:
            return False
        if self.max_size is not None and n.size > self.max_size:
            return False
        if self.newer is not None and n.mtime < self.newer:
            return False
        if self.older is not None and n.mtime >= self.older:
            return False
        return True


def _midnight(days_back: int = 0) -> float:
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday - days_back, 0, 0, 0, 0, 0, -1))


def parse(text: str, now: float | None = None) -> Query:
    now = time.time() if now is None else now
    q = Query()
    for tok in (text or "").lower().split():
        if tok.startswith("ext:") and len(tok) > 4:
            q.exts |= {e.lstrip("*.") for e in tok[4:].split(",") if e.lstrip("*.")}
            continue
        if tok.startswith("type:") and tok[5:] in TYPES:
            q.cats.add(TYPES[tok[5:]])
            continue
        if tok in ("dir:", "folder:", "dirs:", "folders:"):
            q.kind = "dir"
            continue
        if tok in ("file:", "files:"):
            q.kind = "file"
            continue
        if tok == "today":
            q.newer = _midnight(0)
            continue
        if tok == "yesterday":
            q.newer, q.older = _midnight(1), _midnight(0)
            continue
        m = _NUM.match(tok)
        if m:
            op, num, unit = m.group(1), float(m.group(2)), m.group(3)
            if unit in TIME_UNITS:
                t = now - num * TIME_UNITS[unit]
                if op == ">":
                    q.older = t
                else:
                    q.newer = t
                continue
            if op and unit in SIZE_UNITS:
                if op == ">":
                    q.min_size = int(num * SIZE_UNITS[unit])
                else:
                    q.max_size = int(num * SIZE_UNITS[unit])
                continue
        q.words.append(tok)
    return q


def deep_matches(index, node, q: Query, show_hidden: bool = True, limit: int = 300, cancel=None) -> list:
    """Matches anywhere below `node` except its direct children (those the list already filters).

    Words are matched against the path relative to `node`, so "hypr binds" finds hypr/config/binds.lua.
    With words or extensions the search index narrows things down; with only operators (">1G", "7d") the
    subtree is walked."""
    import os
    base = node.path().rstrip(os.sep) + os.sep
    cut = len(base)

    def rel_ok(n):
        if n.parent is node:
            return None
        p = n.path()
        if not p.startswith(base):
            return None
        rel = p[cut:].lower()
        if not show_hidden and (rel.startswith(".") or "/." in rel):
            return None
        return rel if q.match(n, rel) else None

    if q.words or q.exts:
        if q.words:
            cand = index.search(" ".join(q.words), limit=4000, scan_cap=20000)
        else:
            cand = []
            for e in sorted(q.exts):
                cand += index.search("." + e, limit=4000, scan_cap=20000)
        hits = [n for n in cand if rel_ok(n) is not None]
        return hits[:limit]
    hits = []
    stack = [c for c in (node.children or []) if c.is_dir and (show_hidden or not c.name.startswith("."))]
    seen = 0
    while stack:
        d = stack.pop()
        for c in d.children or []:
            seen += 1
            if cancel is not None and (seen & 0x3FFF) == 0 and cancel.is_set():
                return []
            if c.is_dir and c.children and (show_hidden or not c.name.startswith(".")):
                stack.append(c)
            if q.match(c, c.name.lower()) and (show_hidden or not c.name.startswith(".")):
                hits.append(c)
    hits.sort(key=lambda n: -n.size)
    return hits[:limit]
