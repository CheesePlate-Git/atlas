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


def trash_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "Trash")


def trash_files_dir() -> str:
    return os.path.join(trash_dir(), "files")


def in_trash(path: str) -> bool:
    """Directly inside the trash (an item that can be restored)."""
    return os.path.dirname(os.path.abspath(path)) == trash_files_dir()


def trash_origin(path: str) -> str | None:
    """Where a trashed item came from (from its .trashinfo)."""
    from urllib.parse import unquote
    info = os.path.join(trash_dir(), "info", os.path.basename(path) + ".trashinfo")
    try:
        with open(info, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("Path="):
                    return unquote(line[5:].strip())
    except OSError:
        return None
    return None


def restore_from_trash(path: str) -> str:
    """Put a trashed item back where it was. Returns the restored path; raises OSError with the reason."""
    orig = trash_origin(path)
    if not orig:
        raise OSError(f"No record of where {os.path.basename(path)} came from")
    if os.path.lexists(orig):
        raise OSError(f"{orig} already exists")
    os.makedirs(os.path.dirname(orig), exist_ok=True)
    shutil.move(path, orig)
    try:
        os.remove(os.path.join(trash_dir(), "info", os.path.basename(path) + ".trashinfo"))
    except OSError:
        pass
    return orig


def empty_trash() -> bool:
    base = trash_dir()
    ok = True
    for sub in ("files", "info", "expunged"):
        p = os.path.join(base, sub)
        if os.path.isdir(p):
            ok = empty_dir_contents(p) == 0 and ok
    return ok


def conflicts(sources: list[str], dest_dir: str) -> list[str]:
    """Sources whose name already exists in dest_dir (and that aren't the same file)."""
    out = []
    for src in sources:
        dst = os.path.join(dest_dir, os.path.basename(src.rstrip(os.sep)))
        if os.path.lexists(dst) and os.path.abspath(dst) != os.path.abspath(src):
            out.append(src)
    return out


def _tree_size(path: str) -> int:
    if os.path.islink(path) or not os.path.isdir(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0
    total = 0
    for dp, _dns, fns in os.walk(path):
        for f in fns:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


class _Progress:
    """Byte counter shared by a whole transfer; reports (done, total, current name)."""

    def __init__(self, total, progress, cancel):
        self.total = max(1, total)
        self.done = 0
        self.progress = progress
        self.cancel = cancel
        self.current = ""

    def add(self, n):
        self.done += n
        if self.progress:
            self.progress((self.done, self.total, self.current))

    def check(self):
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()


def _copy_file(src, dst, pr: _Progress):
    pr.current = os.path.basename(src)
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
        return
    try:
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            while True:
                pr.check()
                buf = fi.read(4 << 20)
                if not buf:
                    break
                fo.write(buf)
                pr.add(len(buf))
        shutil.copystat(src, dst, follow_symlinks=False)
    except BaseException:
        try:
            os.remove(dst)          # never leave a half-copied file behind
        except OSError:
            pass
        raise


def _copy_tree(src, dst, pr: _Progress):
    os.makedirs(dst, exist_ok=True)
    for e in os.scandir(src):
        pr.check()
        s, d = e.path, os.path.join(dst, e.name)
        if e.is_dir(follow_symlinks=False):
            _copy_tree(s, d, pr)
        else:
            _copy_file(s, d, pr)
    try:
        shutil.copystat(src, dst, follow_symlinks=False)
    except OSError:
        pass


def transfer(sources: list[str], dest_dir: str, move: bool, progress=None, cancel=None,
             policy: str = "keep_both") -> list[str]:
    """Copy or move sources into dest_dir. Returns the created destination paths.

    policy for names that already exist: "keep_both" (add " (1)"), "replace" (the old one goes to the trash
    first), "skip". progress gets (bytes done, bytes total, current file name)."""
    created = []
    plan = []
    for src in sources:
        name = os.path.basename(src.rstrip(os.sep))
        dst = os.path.join(dest_dir, name)
        if os.path.abspath(src) == os.path.abspath(dst):
            if move:
                continue
            dst = unique_path(dst)          # copy into the same folder: always a duplicate
        elif os.path.isdir(src) and os.path.abspath(dest_dir).startswith(os.path.abspath(src) + os.sep):
            continue  # can't copy a folder into itself
        elif os.path.lexists(dst):
            if policy == "skip":
                continue
            if policy == "replace":
                if trash(dst) is None and not delete(dst):
                    raise OSError(f"cannot replace {name}")
            else:
                dst = unique_path(dst)
        plan.append((src, dst))
    same_fs = {}
    total = 0
    for src, dst in plan:
        if move:
            try:
                same_fs[src] = os.stat(src, follow_symlinks=False).st_dev == os.stat(dest_dir).st_dev
            except OSError:
                same_fs[src] = False
            if same_fs[src]:
                continue
        total += _tree_size(src)
    pr = _Progress(total, progress, cancel)
    for src, dst in plan:
        pr.check()
        if move and same_fs.get(src):
            os.rename(src, dst)              # instant on the same file system
        elif os.path.isdir(src) and not os.path.islink(src):
            try:
                _copy_tree(src, dst, pr)
            except Cancelled:
                shutil.rmtree(dst, ignore_errors=True)
                raise
            if move:
                delete(src)
        else:
            _copy_file(src, dst, pr)
            if move:
                os.remove(src)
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
