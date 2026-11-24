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
        if t in (QEvent.DragEnter, QEvent.DragMove):
            dest, srcs = self._dest(e)
            if dest:
                e.setDropAction(Qt.MoveAction if e.modifiers() & Qt.ShiftModifier else Qt.CopyAction)
                e.accept()
            else:
                e.ignore()
            return True
        if t == QEvent.Drop:
            dest, srcs = self._dest(e)
            if not dest:
                e.ignore()
                return True
            move = ask_copy_move(self.w, self.w.mapToGlobal(e.position().toPoint()), dest, e.modifiers())
            if move is None:
                e.ignore()
                return True
            e.setDropAction(Qt.MoveAction if move else Qt.CopyAction)
            e.accept()
            self.on_drop(srcs, dest, move)
            return True
        return False
