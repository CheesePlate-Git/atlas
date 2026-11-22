"""File operations: trash (with undo), delete, copy/move, open, reveal."""
from __future__ import annotations

import os
import shutil
import subprocess
from urllib.parse import quote

from .model import Cancelled
from .organizer import unique_path


def trash(path: str) -> str | None:
    """Move to the freedesktop trash. Returns the path inside the trash (for undo) or None."""
    from PySide6.QtCore import QFile
    f = QFile(path)
    if f.moveToTrash():
        where = f.fileName()
        return where if where != path else ""
    # fallback: gio
    try:
        r = subprocess.run(["gio", "trash", "--", path], capture_output=True, timeout=30)
        if r.returncode == 0:
            return ""
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def untrash(trashed: str, original: str) -> bool:
    if not trashed or not os.path.lexists(trashed) or os.path.lexists(original):
        return False
    try:
        os.makedirs(os.path.dirname(original), exist_ok=True)
        shutil.move(trashed, original)
        files_dir = os.path.dirname(trashed)
        info = os.path.join(os.path.dirname(files_dir), "info", os.path.basename(trashed) + ".trashinfo")
        if os.path.exists(info):
            os.remove(info)
        return True
    except OSError:
        return False


def delete(path: str) -> bool:
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.remove(path)
        else:
            shutil.rmtree(path)
        return True
    except OSError:
        # try making things writable and retry once
        try:
            for dp, dns, fns in os.walk(path):
                for d in dns:
                    os.chmod(os.path.join(dp, d), 0o700)
            shutil.rmtree(path, ignore_errors=True)
            return not os.path.lexists(path)
        except OSError:
            return False


def empty_dir_contents(path: str) -> int:
    freed_errors = 0
    try:
        for e in os.scandir(path):
            if not delete(e.path):
                freed_errors += 1
    except OSError:
        freed_errors += 1
    return freed_errors


def empty_trash() -> bool:
    base = os.path.expanduser("~/.local/share/Trash")
    ok = True
    for sub in ("files", "info", "expunged"):
        p = os.path.join(base, sub)
        if os.path.isdir(p):
            ok = empty_dir_contents(p) == 0 and ok
    return ok


def transfer(sources: list[str], dest_dir: str, move: bool, progress=None, cancel=None) -> list[str]:
    """Copy or move sources into dest_dir. Returns list of created destination paths."""
    created = []
    for i, src in enumerate(sources):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if progress:
            progress((i, len(sources), src))
        name = os.path.basename(src.rstrip(os.sep))
        dst = os.path.join(dest_dir, name)
        if os.path.abspath(src) == os.path.abspath(dst):
            if move:
                continue
        if os.path.isdir(src) and os.path.abspath(dest_dir).startswith(os.path.abspath(src) + os.sep):
            continue  # can't copy a folder into itself
        dst = unique_path(dst)
        if move:
            shutil.move(src, dst)
        elif os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
        created.append(dst)
    return created


def mime_chain(path: str) -> list[str]:
    """MIME type of a file followed by its parent types (most specific first)."""
    from PySide6.QtCore import QMimeDatabase
    if os.path.isdir(path):
        return ["inode/directory"]
    mt = QMimeDatabase().mimeTypeForFile(path)
    return [mt.name()] + [m for m in mt.allAncestors() if m != "application/octet-stream"]


def default_app_for(path: str):
    """The app that opens this file by default (mimeapps.list), else the first app that handles it."""
    from . import apps
    chain = mime_chain(path)
    known = apps.all_apps()
    for m in chain:
        aid = apps.default_app(m)
        if aid and aid in known:
            return known[aid]
    cands = apps.apps_for(chain)
    return cands[0] if cands else None


def open_default(path: str):
    """Open with the default app directly – never through the portal's "choose an app" dialog."""
    from . import apps
    app = default_app_for(path)
    if app is not None and apps.launch(app, [path]):
        return
    if shutil.which("xdg-open"):
        try:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return
        except OSError:
            pass
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def reveal(path: str):
    uri = "file://" + quote(path)
    try:
        r = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
             "--object-path", "/org/freedesktop/FileManager1",
             "--method", "org.freedesktop.FileManager1.ShowItems", f"['{uri}']", ""],
            capture_output=True, timeout=3)
        if r.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    open_default(os.path.dirname(path) if not os.path.isdir(path) else path)
