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
class Shelf(QObject):
    """Files collected from anywhere, to copy, move or pack together later (kept in order, across restarts)."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        try:
            raw = settings().value("shelf", "[]")
            data = json.loads(raw) if isinstance(raw, str) else []
            self.items: list[str] = [p for p in data if isinstance(p, str) and os.path.lexists(p)]
        except (ValueError, TypeError):
            self.items = []

    def _save(self):
        settings().setValue("shelf", json.dumps(self.items))
        self.changed.emit()

    def contains(self, path: str) -> bool:
        return path in self.items

    def add(self, paths):
        new = [p for p in paths if p not in self.items]
        if new:
            self.items += new
            self._save()

    def remove(self, paths):
        drop = set(paths)
        if drop & set(self.items):
            self.items = [p for p in self.items if p not in drop]
            self._save()

    def toggle(self, paths) -> bool:
        """All already on the shelf → take them off; otherwise add all. Returns True if added."""
        paths = list(paths)
        if paths and all(p in self.items for p in paths):
            self.remove(paths)
            return False
        self.add(paths)
        return True

    def replace(self, old: str, new: str):
        if old in self.items:
            self.items[self.items.index(old)] = new
            self._save()

    def clear(self):
        if self.items:
            self.items = []
            self._save()

    def prune(self):
        keep = [p for p in self.items if os.path.lexists(p)]
        if len(keep) != len(self.items):
            self.items = keep
            self._save()

    def __len__(self):
        return len(self.items)


_shelf: Shelf | None = None


def shared_shelf() -> Shelf:
    """One shelf for every Atlas window."""
    global _shelf
    if _shelf is None:
        _shelf = Shelf()
    return _shelf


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


class Places(QObject):
    """What the sidebar lists: your places (folders, in your order, renamable) and the network servers you
    connected to. Until you change anything the places follow the XDG folders, so a new Music folder or a
    renamed Downloads shows up by itself."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.items: list[dict] = []      # {"path", "title", "icon"}
        self.custom = False
        self.servers: list[dict] = []    # {"url", "title"}
        self.clouds: list[dict] = []     # Google Drives (rclone remotes): {"remote", "path", "auto"}
        s = settings()
        try:
            raw = s.value("sidebar/places", "")
            data = json.loads(raw) if isinstance(raw, str) and raw else None
            if isinstance(data, list):
                self.items = [{"path": d["path"], "title": d.get("title") or _title_for(d["path"]),
                               "icon": d.get("icon") or icon_for(d["path"])} for d in data if d.get("path")]
                self.custom = True
        except (ValueError, TypeError, KeyError):
            self.items = []
        if not self.custom:
            self.items = default_places()
        else:
            # Atlas has no trash any more (the discard pile replaces it): drop a Trash entry saved earlier
            tp = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Trash", "files")
            if self.contains(tp):
                self.items = [d for d in self.items if d["path"] != tp]
                s.setValue("sidebar/places", json.dumps(self.items))
        s.remove("sidebar/trash_added")
        try:
            raw = s.value("sidebar/servers", "[]")
            data = json.loads(raw) if isinstance(raw, str) else []
            self.servers = [{"url": d["url"], "title": d.get("title") or ""} for d in data if d.get("url")]
        except (ValueError, TypeError, KeyError):
            self.servers = []
        try:
            raw = s.value("sidebar/clouds", "[]")
            data = json.loads(raw) if isinstance(raw, str) else []
            self.clouds = [{"remote": d["remote"], "path": d["path"], "auto": bool(d.get("auto"))} for d in data]
        except (ValueError, TypeError, KeyError):
            self.clouds = []

    # ------------------------------------------------------------ places
    def _save(self):
        self.custom = True
        settings().setValue("sidebar/places", json.dumps(self.items))
        self.changed.emit()

    def index(self, path: str) -> int:
        return next((i for i, d in enumerate(self.items) if d["path"] == path), -1)

    def contains(self, path: str) -> bool:
        return self.index(path) >= 0

    def add(self, path: str, at: int | None = None, title: str | None = None) -> bool:
        path = os.path.abspath(path)
        if self.contains(path) or not os.path.isdir(path):
            return False
        d = {"path": path, "title": title or _title_for(path), "icon": icon_for(path)}
        self.items.insert(len(self.items) if at is None else max(0, min(at, len(self.items))), d)
        self._save()
        return True

    def remove(self, path: str):
        i = self.index(path)
        if i >= 0:
            self.items.pop(i)
            self._save()

    def rename(self, path: str, title: str):
        i = self.index(path)
        if i >= 0 and title.strip():
            self.items[i]["title"] = title.strip()
            self._save()

    def move(self, path: str, to: int):
        """Move a place so it ends up in front of the item now at `to` (len = at the end)."""
        i = self.index(path)
        if i < 0:
            return
        d = self.items.pop(i)
        if to > i:
            to -= 1
        self.items.insert(max(0, min(to, len(self.items))), d)
        self._save()

    def reset(self):
        self.items = default_places()
        self.custom = False
        settings().remove("sidebar/places")
        self.changed.emit()

    # ------------------------------------------------------------ servers
    def _save_servers(self):
        settings().setValue("sidebar/servers", json.dumps(self.servers))
        self.changed.emit()

    def add_server(self, url: str, title: str = ""):
        key = server_key(url)
        if any(server_key(s["url"]) == key for s in self.servers):
            return
        self.servers.append({"url": url, "title": title})
        self._save_servers()

    def remove_server(self, url: str):
        key = server_key(url)
        self.servers = [s for s in self.servers if server_key(s["url"]) != key]
        self._save_servers()

    def rename_server(self, url: str, title: str):
        key = server_key(url)
        for s in self.servers:
            if server_key(s["url"]) == key:
                s["title"] = title.strip()
        self._save_servers()

    # ------------------------------------------------------------ Google Drives
    def cloud(self, remote: str) -> dict | None:
        return next((c for c in self.clouds if c["remote"] == remote), None)

    def _save_clouds(self):
        settings().setValue("sidebar/clouds", json.dumps(self.clouds))
        self.changed.emit()

    def add_cloud(self, remote: str, path: str, auto: bool):
        self.clouds = [c for c in self.clouds if c["remote"] != remote] + [
            {"remote": remote, "path": path, "auto": auto}]
        self._save_clouds()

    def remove_cloud(self, remote: str):
        self.clouds = [c for c in self.clouds if c["remote"] != remote]
        self._save_clouds()

    def set_cloud_auto(self, remote: str, auto: bool):
        c = self.cloud(remote)
        if c is not None:
            c["auto"] = auto
            self._save_clouds()


def server_key(url: str) -> str:
    """scheme://host(/share), lower case – what decides that two server addresses are the same."""
    import re
    m = re.match(r"^(\w+)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/*([^/]*)", url.strip())
    if not m:
        return url.strip().lower().rstrip("/")
    scheme = {"ssh": "sftp", "smb3": "smb", "cifs": "smb"}.get(m.group(1).lower(), m.group(1).lower())
    share = m.group(3).lower() if scheme in ("smb", "nfs", "afp") else ""   # a share is its own location
    return f"{scheme}://{m.group(2).lower()}/{share}".rstrip("/")


def _xdg():
    from ..core.organizer import xdg_dirs
    return xdg_dirs()


XDG_ICONS = [("XDG_DESKTOP_DIR", "Desktop", "desktop"), ("XDG_DOCUMENTS_DIR", "Documents", "doc"),
             ("XDG_DOWNLOAD_DIR", "Downloads", "download"), ("XDG_PICTURES_DIR", "Pictures", "image"),
             ("XDG_MUSIC_DIR", "Music", "music"), ("XDG_VIDEOS_DIR", "Videos", "video")]
CODE_DIRS = ("Projects", "Projekte", "code", "dev", "src")


def icon_for(path: str) -> str:
    h = os.path.expanduser("~")
    if path == "/":
        return "drive"
    if path == h:
        return "home"
    x = _xdg()
    for key, _t, ic in XDG_ICONS:
        if x.get(key) == path:
            return ic
    if os.path.dirname(path) == h and os.path.basename(path) in CODE_DIRS:
        return "code"
    return "folder"


def _title_for(path: str) -> str:
    if path == "/":
        return "Computer"
    if path == os.path.expanduser("~"):
        return "Home"
    return os.path.basename(path.rstrip("/")) or path


def default_places() -> list[dict]:
    h = os.path.expanduser("~")
    x = _xdg()
    out = [{"path": "/", "title": "Computer", "icon": "drive"}, {"path": h, "title": "Home", "icon": "home"}]
    for key, title, ic in XDG_ICONS:
        p = x.get(key)
        if p and os.path.isdir(p) and p != h:
            out.append({"path": p, "title": title, "icon": ic})
    for extra in CODE_DIRS:
        p = os.path.join(h, extra)
        if os.path.isdir(p):
            out.append({"path": p, "title": extra, "icon": "code"})
            break
    return out


_places: Places | None = None


def places_store() -> Places:
    global _places
    if _places is None:
        _places = Places()
    return _places
