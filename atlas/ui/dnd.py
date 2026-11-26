"""Drag & drop: drag files out of Atlas into other apps, drop files onto Atlas to copy or move them."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, Qt, QUrl
from PySide6.QtGui import QDrag, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QApplication, QMenu

from . import icons, theme


def file_mime(paths: list[str]) -> QMimeData:
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(p) for p in paths])
    md.setText("\n".join(paths))
    return md


def local_paths(md: QMimeData | None) -> list[str]:
    if md is None or not md.hasUrls():
        return []
    return [u.toLocalFile() for u in md.urls() if u.isLocalFile() and u.toLocalFile()]


def drag_pixmap(paths: list[str]) -> QPixmap:
    name = "folder" if len(paths) == 1 and os.path.isdir(paths[0]) else "file"
    if len(paths) > 1:
        name = "copy"
    return icons.pixmap(name, theme.ACCENT, 32, 1.6)


def ask_copy_move(parent, gpos, dest: str, mods) -> bool | None:
    """Copy or move a drop into `dest`? Ctrl copies, Shift moves, otherwise a small menu asks.
    Returns True for move, False for copy, None when cancelled."""
    if mods & Qt.ControlModifier:
        return False
    if mods & Qt.ShiftModifier:
        return True
    m = QMenu(parent)
    name = os.path.basename(dest.rstrip("/")) or dest
    a_copy = m.addAction(icons.icon("copy"), f"Copy Here  ({name})\tCtrl")
    a_move = m.addAction(icons.icon("sort"), "Move Here\tShift")
    m.addSeparator()
    m.addAction("Cancel\tEsc")
    pick = m.exec(gpos)
    if pick not in (a_copy, a_move):
        return None
    return pick is a_move


class FileDragSource(QObject):
    """Turns a press + move on a view into a file drag of the current selection (like Dolphin).

    `can_start(pos)` says whether a press at that viewport position is on an item; the paths come
    from `get_paths()` (the selection the press just made)."""

    def __init__(self, widget, get_paths, can_start=None):
        super().__init__(widget)
        self.w = widget
        self.get_paths = get_paths
        self.can_start = can_start
        self.press: QPoint | None = None
        widget.installEventFilter(self)

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
            pos = e.position().toPoint()
            ok = self.can_start(pos) if self.can_start else True
            self.press = pos if ok else None
        elif t == QEvent.MouseMove and self.press is not None and e.buttons() & Qt.LeftButton:
            if (e.position().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance():
                self.press = None
                paths = [p for p in self.get_paths() if os.path.exists(p)]
                if paths:
                    self.start(paths)
                    return True
        elif t == QEvent.MouseButtonRelease:
            self.press = None
        return False

    def start(self, paths):
        drag = QDrag(self.w)
        drag.setMimeData(file_mime(paths))
        drag.setPixmap(drag_pixmap(paths))
        drag.setHotSpot(QPoint(-8, -8))
        drag.exec(Qt.CopyAction | Qt.MoveAction | Qt.LinkAction, Qt.CopyAction)


def for_item_view(view: QAbstractItemView, get_paths):
    """Drag support for a table/tree: only starts when the press is on a row."""
    def can_start(pos):
        return view.indexAt(pos).isValid()
    return FileDragSource(view.viewport(), get_paths, can_start)


def same_device(paths, dest) -> bool:
    try:
        dev = os.stat(dest).st_dev
        return all(os.lstat(p).st_dev == dev for p in paths)
    except OSError:
        return False


class FileDropTarget(QObject):
    """Accepts dropped files on a widget. `target_dir(pos)` gives the folder to drop into (or None);
    `on_drop(paths, dest, move)` does the work. Asks Copy/Move like other file managers;
    Ctrl forces copy, Shift forces move."""

    def __init__(self, widget, target_dir, on_drop):
        super().__init__(widget)
        self.w = widget
        self.target_dir = target_dir
        self.on_drop = on_drop
        widget.setAcceptDrops(True)
        widget.installEventFilter(self)

    @staticmethod
    def _internal_move(e, dest, srcs) -> bool:
        mods = e.modifiers()
        return e.source() is not None and not mods & (Qt.ControlModifier | Qt.ShiftModifier) and \
            same_device(srcs, dest)

    def _action(self, e, dest):
        if e.modifiers() & Qt.ShiftModifier:
            return Qt.MoveAction
        if e.modifiers() & Qt.ControlModifier:
            return Qt.CopyAction
        return Qt.MoveAction if self._internal_move(e, dest, local_paths(e.mimeData())) else Qt.CopyAction

    def _dest(self, e):
        paths = local_paths(e.mimeData())
        if not paths:
            return None, []
        dest = self.target_dir(e.position().toPoint())
        if not dest or not os.path.isdir(dest):
            return None, []
        real = os.path.realpath(dest)
        srcs = [p for p in paths if os.path.realpath(p) != real]
        # nothing to do when dropping items into the folder they already live in, or a folder into itself
        if all(os.path.dirname(os.path.realpath(p)) == real for p in srcs) or \
                any(real.startswith(os.path.realpath(p) + os.sep) for p in srcs if os.path.isdir(p)):
            return None, []
        return dest, srcs

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.DragEnter and local_paths(e.mimeData()):
            # always take the drag on entering – a widget that ignores DragEnter gets no DragMove after it,
            # so starting over the files' own folder would make every folder row unreachable
            e.setDropAction(Qt.CopyAction)
            e.accept()
            dest, _ = self._dest(e)
            if dest:
                e.setDropAction(self._action(e, dest))
            return True
        if t in (QEvent.DragEnter, QEvent.DragMove):
            dest, srcs = self._dest(e)
            if dest:
                e.setDropAction(self._action(e, dest))
                e.accept()
            else:
                e.ignore()
            return True
        if t == QEvent.Drop:
            dest, srcs = self._dest(e)
            if not dest:
                e.ignore()
                return True
            if self._internal_move(e, dest, srcs):
                move = True        # dragged within Atlas on the same disk: move, like every file manager
            else:
                move = ask_copy_move(self.w, self.w.mapToGlobal(e.position().toPoint()), dest, e.modifiers())
            if move is None:
                e.ignore()
                return True
            e.setDropAction(Qt.MoveAction if move else Qt.CopyAction)
            e.accept()
            self.on_drop(srcs, dest, move)
            return True
        return False


class SpringLoad(QObject):
    """While files are dragged over a list: highlight the folder row under the cursor, and open that
    folder after hovering a moment – so you can drag into a sub-sub-folder without letting go."""

    DELAY = 750

    def __init__(self, view, folder_at, open_folder):
        """folder_at(pos) -> (index, path) of a folder row or None; open_folder(path) shows it."""
        super().__init__(view)
        from PySide6.QtCore import QTimer
        self.view = view
        self.folder_at = folder_at
        self.open_folder = open_folder
        self.cur: tuple | None = None
        self.timer = QTimer(self, singleShot=True, interval=self.DELAY, timeout=self._fire)
        view.viewport().installEventFilter(self)

    def _set(self, hit):
        self.cur = hit
        if hasattr(self.view, "set_drop_row"):
            self.view.set_drop_row(hit[0] if hit else None)

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.DragEnter, QEvent.DragMove):
            paths = local_paths(e.mimeData())
            hit = self.folder_at(e.position().toPoint()) if paths else None
            if hit is not None and any(os.path.realpath(p) == os.path.realpath(hit[1]) for p in paths):
                hit = None          # never into the folder that is being dragged
            if (hit and hit[1]) != (self.cur and self.cur[1]):
                self._set(hit)
                if hit:
                    self.timer.start()
                else:
                    self.timer.stop()
        elif t in (QEvent.DragLeave, QEvent.Drop):
            self.timer.stop()
            self._set(None)
        return False

    def _fire(self):
        hit = self.cur
        self._set(None)
        if hit:
            self.open_folder(hit[1])
