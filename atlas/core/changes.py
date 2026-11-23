"""What changed since the baseline scan: per-node previous sizes, totals and the biggest culprits."""
from __future__ import annotations

import heapq
import os
from dataclasses import dataclass, field

from . import scancache
from .model import Node, ScanResult

NEW = -1
UNKNOWN = -2


@dataclass
class Changes:
    since: float                        # when the baseline scan finished
    before: int                         # total size then
    after: int                          # total size now
    new_files: int = 0
    new_size: int = 0
    removed_files: int = 0
    removed_size: int = 0
    removed: list = field(default_factory=list)    # [(size, path, is_dir)] biggest removed items
    culprits: list = field(default_factory=list)   # [Node] where the growth actually happened

    @property
    def delta(self) -> int:
        return self.after - self.before


def delta(n) -> int | None:
    """Growth of a node since the baseline (None when there is no baseline for it)."""
    prev = getattr(n, "prev", UNKNOWN)
    if prev == UNKNOWN:
        return None
    if prev == NEW:
        return n.size
    return n.size - prev


def is_new(n) -> bool:
    return getattr(n, "prev", UNKNOWN) == NEW


def _mark_new(n: Node) -> tuple[int, int]:
    files = 0
    stack = [n]
    while stack:
        x = stack.pop()
        x.prev = NEW
        if x.children:
            stack.extend(x.children)
        elif not x.is_dir:
            files += 1
    return files, n.size


def diff(new: Node, old: Node, cancel=None) -> Changes:
    """Annotate `new` with sizes from `old` (same location, earlier scan) and summarize."""
    ch = Changes(0.0, old.size, new.size)
    removed_heap: list = []
    pairs = [(new, old)]
    new.prev = old.size
    while pairs:
        if cancel is not None and cancel.is_set():
            break
        n, o = pairs.pop()
        if not n.children and not o.children:
            continue
        olds = {c.name: c for c in (o.children or [])}
        for c in list(n.children or []):
            oc = olds.pop(c.name, None)
            if oc is None or oc.is_dir != c.is_dir:
                f, s = _mark_new(c)
                ch.new_files += f if c.is_dir else 1
                ch.new_size += s
                continue
            c.prev = oc.size
            if c.is_dir and (c.size != oc.size or c.nfiles != oc.nfiles or c.mtime != oc.mtime):
                pairs.append((c, oc))
            elif c.is_dir:
                # identical folder: everything inside is unchanged
                _mark_same(c)
        if olds:
            base = n.path()
            for oc in olds.values():
                ch.removed_files += oc.nfiles if oc.is_dir else 1
                ch.removed_size += oc.size
                item = (oc.size, os.path.join(base, oc.name), oc.is_dir)
                if len(removed_heap) < 40:
                    heapq.heappush(removed_heap, item)
                elif item[0] > removed_heap[0][0]:
                    heapq.heapreplace(removed_heap, item)
    ch.removed = sorted(removed_heap, reverse=True)
    ch.culprits = culprits(new)
    return ch


def _mark_same(n: Node):
    stack = list(n.children or [])
    while stack:
        x = stack.pop()
        x.prev = x.size
        if x.children:
            stack.extend(x.children)


def culprits(root: Node, limit: int = 6, min_bytes: int = 1_000_000) -> list[Node]:
    """Where did the growth happen? Follow growth down while one child explains most of it; other
    big contributors met on the way are followed too."""
    grow = lambda c: delta(c) or 0  # noqa: E731
    total = max(grow(root), 0)
    floor = max(min_bytes, total * 0.05)
    queue = sorted((c for c in (root.children or []) if grow(c) >= floor), key=lambda c: -grow(c))
    out: list[Node] = []
    seen = 0
    while queue and seen < 80:
        seen += 1
        queue.sort(key=lambda c: -grow(c))
        n = queue.pop(0)
        while n is not None and n.is_dir and n.children and not is_new(n):
            d = grow(n)
            kids = sorted((c for c in n.children if grow(c) > 0), key=lambda c: -grow(c))
            big = [k for k in kids[:4] if grow(k) >= floor]
            if not big:
                break                      # nothing significant below: this folder is the place
            if grow(big[0]) >= d * 0.6:
                queue.extend(big[1:])      # one child explains most of it: go down, remember the rest
                n = big[0]
            else:
                queue.extend(big)          # spread out: follow each big branch separately
                n = None
        if n is not None and n not in out:
            out.append(n)
        if len(out) >= limit:
            break
    out.sort(key=lambda c: -grow(c))
    return out[:limit]


def compare_with_baseline(res: ScanResult, cancel=None) -> Changes | None:
    """Load the baseline snapshot of the same location and annotate `res.root`."""
    base = scancache.load(res.root.name, baseline=True)
    if base is None or base.root.name != res.root.name:
        return None
    if base.finished_at and res.finished_at and base.finished_at >= res.finished_at:
        return None
    ch = diff(res.root, base.root, cancel=cancel)
    ch.since = base.finished_at
    return ch


def save_and_compare(res: ScanResult, progress=None, cancel=None) -> Changes | None:
    """After a scan: store it (rotating the baseline when due), then compare with the baseline."""
    scancache.save(res)
    return compare_with_baseline(res)


def load_and_compare(path: str, progress=None, cancel=None):
    """Open a saved scan and compare it with its baseline. Returns (ScanResult|None, Changes|None)."""
    res = scancache.load(path)
    if res is None:
        return None, None
    return res, compare_with_baseline(res)
