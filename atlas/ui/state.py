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
