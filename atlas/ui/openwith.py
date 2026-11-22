"""Ctrl+Enter: choose an application to open the selected file(s) with, optionally as the default."""
from __future__ import annotations

import os

from PySide6.QtCore import QMimeDatabase, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ..core import apps as A
from ..core import fmt
from . import icons, theme
from .dialogs import PaletteDelegate, R_COLOR, R_HEADER, R_HINT, R_ICON, R_PAYLOAD, R_QICON, R_SUB, fuzzy_score
from .widgets import hbox, label

SELF_ID = "atlas-files.desktop"
_icon_cache: dict = {}


def app_icon(name: str) -> QIcon | None:
    if not name:
        return None
    ic = _icon_cache.get(name)
    if ic is None:
        if os.path.isabs(name) and os.path.exists(name):
            ic = QIcon(name)
        else:
            ic = QIcon.fromTheme(name)
        _icon_cache[name] = ic
    return None if ic.isNull() else ic


class OpenWithDialog(QWidget):
    """Overlay inside the main window, fully keyboard driven."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.hide()
        self.paths: list[str] = []
        self.mimes: list[str] = []
        self.mime_comment = ""
        self.default_id = None
        self._prev_focus = None

        self.frame = QFrame(self)
        self.frame.setObjectName("ow")
        self.frame.setStyleSheet(f"QFrame#ow {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER2}; "
                                 f"border-radius: 12px; }}")
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.sub = label("", "Faint")
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Search applications …")
        self.edit.addAction(icons.icon("search", theme.TEXT3, 16), QLineEdit.LeadingPosition)
        self.list = QListWidget()
        self.list.setItemDelegate(PaletteDelegate(self.list))
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; }")
        self.list.itemClicked.connect(lambda _: None)
        self.list.itemDoubleClicked.connect(lambda _: self.accept_current())
        self.always = QCheckBox()
        self.always.setFocusPolicy(Qt.NoFocus)
        foot = label("↑↓ select   ↵ open   Alt+A always use this app   Esc close", "Faint")
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(8)
        lay.addWidget(self.title)
        lay.addWidget(self.sub)
        lay.addWidget(self.edit)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.always)
        lay.addWidget(foot)
        self.timer = QTimer(self, singleShot=True, interval=60, timeout=self.fill)
        self.edit.textChanged.connect(lambda _: self.timer.start())
        self.edit.installEventFilter(self)

    # ------------------------------------------------------------ open
    def open_for(self, paths: list[str]):
        from PySide6.QtWidgets import QApplication
        if not paths:
            return
        self.paths = paths
        db = QMimeDatabase()
        mt = db.mimeTypeForFile(paths[0])
        if os.path.isdir(paths[0]):
            mt = db.mimeTypeForName("inode/directory")
        self.mimes = [mt.name()] + [m for m in mt.allAncestors() if m != "application/octet-stream"]
        self.mime_comment = mt.comment() or mt.name()
        self.default_id = A.default_app(mt.name())
        name = os.path.basename(paths[0].rstrip("/"))
        more = f" (+{len(paths) - 1} more)" if len(paths) > 1 else ""
        self.title.setText(f"Open “{name}”{more} with …")
        self.sub.setText(f"{self.mime_comment} · {mt.name()}")
        self.always.setText(f"Always open {self.mime_comment} files with this app   (Alt+A)")
        self.always.setChecked(False)
        self._prev_focus = QApplication.focusWidget()
        self.setGeometry(self.main.rect())
        w = min(620, self.width() - 80)
        h = min(560, self.height() - 120)
        self.frame.setGeometry((self.width() - w) // 2, 70, w, h)
        self.edit.clear()
        self.fill()
        self.show()
        self.raise_()
        self.edit.setFocus()

    def close(self):
        self.hide()
        if self._prev_focus is not None:
            try:
                self._prev_focus.setFocus()
            except RuntimeError:
                pass
        return True

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 120))

    def mousePressEvent(self, e):
        if not self.frame.geometry().contains(e.position().toPoint()):
            self.close()

    # ------------------------------------------------------------ list
    def _header(self, text):
        it = QListWidgetItem(text)
        it.setData(R_HEADER, True)
        it.setFlags(Qt.NoItemFlags)
        self.list.addItem(it)

    def _add(self, app: A.App, hint=""):
        it = QListWidgetItem(app.name)
        sub = app.id[:-8] if app.id.endswith(".desktop") else app.id
        it.setData(R_SUB, sub)
        it.setData(R_ICON, "app")
        it.setData(R_HINT, hint)
        it.setData(R_PAYLOAD, app)
        it.setData(R_COLOR, theme.TEXT2)
        it.setData(R_QICON, app_icon(app.icon))
        self.list.addItem(it)

    def fill(self):
        q = self.edit.text().strip()
        self.list.clear()
        allapps = A.all_apps()
        rec = [a for a in A.apps_for(self.mimes) if a.id != SELF_ID]
        if self.default_id in allapps and all(a.id != self.default_id for a in rec):
            rec.insert(0, allapps[self.default_id])
        rec.sort(key=lambda a: (a.id != self.default_id, a.name.lower()))
        rec_ids = {a.id for a in rec}
        others = sorted((a for a in allapps.values() if a.id not in rec_ids and A.visible(a) and a.id != SELF_ID),
                        key=lambda a: a.name.lower())
        if q:
            def match(lst):
                scored = [(fuzzy_score(q, a.name + " " + a.id), a) for a in lst]
                return [a for s, a in sorted((x for x in scored if x[0] is not None), key=lambda x: -x[0])]
            rec, others = match(rec), match(others)[:40]
        if rec:
            self._header("Recommended")
            for a in rec:
                self._add(a, "Default" if a.id == self.default_id else "")
        if others:
            self._header("All applications")
            for a in others:
                self._add(a)
        for i in range(self.list.count()):
            if not self.list.item(i).data(R_HEADER):
                self.list.setCurrentRow(i)
                break

    def _move(self, d):
        n = self.list.count()
        i = self.list.currentRow()
        for _ in range(n):
            i = (i + d) % n if n else 0
            if not self.list.item(i).data(R_HEADER):
                self.list.setCurrentRow(i)
                return

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == e.Type.KeyPress:
            k = e.key()
            ctrl = bool(e.modifiers() & Qt.ControlModifier)
            alt = bool(e.modifiers() & Qt.AltModifier)
            if k == Qt.Key_Down or (ctrl and k in (Qt.Key_J, Qt.Key_N)):
                self._move(1)
                return True
            if k == Qt.Key_Up or (ctrl and k in (Qt.Key_K, Qt.Key_P)):
                self._move(-1)
                return True
            if k == Qt.Key_PageDown:
                for _ in range(8):
                    self._move(1)
                return True
            if k == Qt.Key_PageUp:
                for _ in range(8):
                    self._move(-1)
                return True
            if alt and k == Qt.Key_A:
                self.always.toggle()
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self.accept_current()
                return True
            if k == Qt.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, e)

    def accept_current(self):
        it = self.list.currentItem()
        if it is None or it.data(R_HEADER):
            return
        app: A.App = it.data(R_PAYLOAD)
        always = self.always.isChecked()
        paths = list(self.paths)
        self.close()
        if always:
            if A.set_default(app.id, self.mimes[:1]):
                self.main.toast(f"{app.name} is now the default for {self.mime_comment} files", "ok")
            else:
                self.main.toast("Could not change the default app (xdg-mime failed)", "error")
        if A.launch(app, paths):
            if not always:
                self.main.toast(f"Opening with {app.name}", "info", ms=1800)
        else:
            self.main.toast(f"Could not start {app.name}", "error")
