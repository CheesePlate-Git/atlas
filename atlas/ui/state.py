"""Shared app state: the discard pile and settings."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QObject, QSettings, Signal


def settings() -> QSettings:
    return QSettings("atlas-files", "atlas")


class Pile(QObject):
    """The 'Löschstapel': paths marked for removal, reviewed and removed together."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.items: dict[str, int] = {}
        try:
            raw = settings().value("pile", "{}")
            data = json.loads(raw) if isinstance(raw, str) else {}
            self.items = {p: int(s) for p, s in data.items() if os.path.lexists(p)}
        except (ValueError, TypeError):
            self.items = {}

    def _save(self):
        settings().setValue("pile", json.dumps(self.items))
        self.changed.emit()

    def contains(self, path: str) -> bool:
        return path in self.items

    def add(self, entries):
        for p, s in entries:
            self.items[p] = int(s)
        self._save()

    def remove(self, paths):
        for p in paths:
            self.items.pop(p, None)
        self._save()

    def toggle(self, entries) -> bool:
        """Toggle a group: if all are in the pile remove them, otherwise add all. Returns True if added."""
        entries = list(entries)
        if entries and all(p in self.items for p, _ in entries):
            self.remove([p for p, _ in entries])
            return False
        self.add(entries)
        return True

    def clear(self):
        self.items.clear()
        self._save()

    def prune(self):
        gone = [p for p in self.items if not os.path.lexists(p)]
        if gone:
            self.remove(gone)

    @property
    def total(self) -> int:
        # don't double count nested entries
        paths = sorted(self.items)
        total = 0
        last = None
        for p in paths:
            if last is not None and p.startswith(last + os.sep):
                continue
            total += self.items[p]
            last = p
        return total

    def __len__(self):
        return len(self.items)


# ---------------------------------------------------------------------------- shared between windows
_pile: Pile | None = None


def shared_pile() -> Pile:
    """One discard pile for every Atlas window."""
    global _pile
    if _pile is None:
        _pile = Pile()
    return _pile


class Hub(QObject):
    """Signals that reach every window: operations started anywhere, the history changed."""
    op_added = Signal(dict)          # {title, task, icon, determinate, unit}
    history_changed = Signal()


_hub: Hub | None = None


def hub() -> Hub:
    global _hub
    if _hub is None:
        _hub = Hub()
    return _hub


class History:
    """Folders you've been to, ranked by "frecency": every visit adds to a score that halves every week, so a
    folder you use a lot stays on top and one you went to once fades out. Passing through (leaving again within
    a couple of seconds) doesn't count; opening a file in a folder counts double."""

    HALF_LIFE = 7 * 24 * 3600
    KEEP = 300

    def __init__(self):
        self.items: dict[str, list[float]] = {}     # path -> [score, last visit]
        try:
            raw = settings().value("history", "{}")
            data = json.loads(raw) if isinstance(raw, str) else {}
            self.items = {p: [float(v[0]), float(v[1])] for p, v in data.items()}
        except (ValueError, TypeError, IndexError, KeyError):
            self.items = {}

    def _now_score(self, entry, now):
        score, last = entry
        return score * 0.5 ** (max(0.0, now - last) / self.HALF_LIFE)

    def record(self, path: str, weight: float = 1.0):
        import time
        now = time.time()
        e = self.items.get(path)
        score = self._now_score(e, now) if e else 0.0
        self.items[path] = [score + weight, now]
        if len(self.items) > self.KEEP:
            ranked = sorted(self.items, key=lambda p: self._now_score(self.items[p], now), reverse=True)
            for p in ranked[self.KEEP:]:
                self.items.pop(p, None)
        self._save()

    def remove(self, path: str):
        if self.items.pop(path, None) is not None:
            self._save()

    def clear(self):
        self.items.clear()
        self._save()

    def _save(self):
        settings().setValue("history", json.dumps(self.items))
        hub().history_changed.emit()

    def top(self, n: int | None = None, exclude=()) -> list[str]:
        """The most important folders first (only ones that still exist)."""
        import time
        now = time.time()
        skip = set(exclude)
        ranked = sorted(self.items, key=lambda p: self._now_score(self.items[p], now), reverse=True)
        out = []
        for p in ranked:
            if p in skip or not os.path.isdir(p):
                continue
            out.append(p)
            if n is not None and len(out) >= n:
                break
        return out

    def recent(self, n: int | None = None) -> list[str]:
        """Most recently visited first."""
        ranked = sorted(self.items, key=lambda p: self.items[p][1], reverse=True)
        return [p for p in ranked if os.path.isdir(p)][:n]


_history: History | None = None


def history() -> History:
    global _history
    if _history is None:
        _history = History()
    return _history
