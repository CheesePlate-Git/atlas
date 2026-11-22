"""Duplicate file detection: size -> partial hash -> full hash."""
from __future__ import annotations

import hashlib
import os
import time
from collections import defaultdict
from dataclasses import dataclass

from .model import Cancelled, Node

IGNORED_PARTS = (
    "/.cache/", "/.local/share/Trash/", "/node_modules/", "/.git/", "/.venv/", "/venv/",
    "/site-packages/", "/__pycache__/", "/.cargo/registry/", "/.rustup/", "/.npm/",
    "/.local/share/Steam/", "/.var/app/", "/.mozilla/", "/.config/google-chrome/",
    "/.config/chromium/", "/.local/share/flatpak/", "/.gradle/", "/.m2/",
)

CHUNK = 64 * 1024


@dataclass
class DupGroup:
    nodes: list          # list[Node]
    size: int            # logical size of one copy

    @property
    def wasted(self) -> int:
        return self.size * (len(self.nodes) - 1)


def _partial(path: str, size: int) -> bytes | None:
    try:
        h = hashlib.blake2b(digest_size=16)
        with open(path, "rb") as fh:
            h.update(fh.read(CHUNK))
            if size > 2 * CHUNK:
                fh.seek(-CHUNK, os.SEEK_END)
                h.update(fh.read(CHUNK))
        return h.digest()
    except OSError:
        return None


def _full(path: str, cancel) -> bytes | None:
    try:
        h = hashlib.blake2b(digest_size=20)
        with open(path, "rb") as fh:
            while True:
                b = fh.read(1024 * 1024)
                if not b:
                    break
                h.update(b)
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
        return h.digest()
    except OSError:
        return None


def find_duplicates(root: Node, min_size: int = 1_000_000, ignore_system: bool = True,
                    progress=None, cancel=None) -> list[DupGroup]:
    def report(phase, done, total):
        if progress:
            progress((phase, done, total))

    # 1) group by size
    by_size: dict[int, list] = defaultdict(list)
    count = 0
    for n in root.iter_files():
        if n.flags or n.lsize < min_size:
            continue
        by_size[n.lsize].append(n)
        count += 1
        if count % 50000 == 0:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            report("Collecting files", count, 0)

    candidates = []
    for sz, nodes in by_size.items():
        if len(nodes) < 2:
            continue
        paths = [(n, n.path()) for n in nodes]
        if ignore_system:
            paths = [(n, p) for n, p in paths if "/." not in p and not any(x in p + "/" for x in IGNORED_PARTS)]
        if len(paths) < 2:
            continue
        # collapse hardlinks (same inode = same file, not a duplicate)
        seen = {}
        for n, p in paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            seen.setdefault((st.st_dev, st.st_ino), (n, p))
        uniq = list(seen.values())
        if len(uniq) >= 2:
            candidates.append((sz, uniq))

    total_files = sum(len(u) for _, u in candidates)
    done = 0
    last = 0.0
    groups: list[DupGroup] = []
    for sz, items in candidates:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        # 2) partial hash
        part = defaultdict(list)
        for n, p in items:
            d = _partial(p, sz)
            done += 1
            if d is not None:
                part[d].append((n, p))
        now = time.monotonic()
        if now - last > 0.1:
            last = now
            report("Comparing contents", done, total_files)
        for plist in part.values():
            if len(plist) < 2:
                continue
            if sz <= 2 * CHUNK:
                groups.append(DupGroup([n for n, _ in plist], sz))
                continue
            # 3) full hash
            full = defaultdict(list)
            for n, p in plist:
                d = _full(p, cancel)
                if d is not None:
                    full[d].append(n)
            for nodes in full.values():
                if len(nodes) >= 2:
                    groups.append(DupGroup(nodes, sz))
    report("Done", total_files, total_files)
    groups.sort(key=lambda g: g.wasted, reverse=True)
    return groups


def auto_select(group: DupGroup, keep: str = "oldest") -> list[Node]:
    """Return the nodes to remove, keeping exactly one copy."""
    nodes = list(group.nodes)
    if keep == "newest":
        keeper = max(nodes, key=lambda n: n.mtime)
    elif keep == "shortest":
        keeper = min(nodes, key=lambda n: (len(n.path()), n.mtime))
    else:  # oldest, but prefer copies outside Downloads/Trash
        def score(n):
            p = n.path()
            return ("/Downloads/" in p, n.mtime)
        keeper = min(nodes, key=score)
    return [n for n in nodes if n is not keeper]
