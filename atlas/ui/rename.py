"""Batch rename (F2 with several items): pattern, find & replace, case, numbering – with a live preview."""
from __future__ import annotations

import os
import re
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHeaderView, QLineEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import fmt
from . import theme
from .widgets import hbox, label, vbox


def split_ext(name: str, is_dir: bool):
    if is_dir or name.startswith(".") and name.count(".") == 1:
        return name, ""
    for e in fmt.DOUBLE_EXT:
        if name.lower().endswith(e):
            return name[: -len(e)], name[-len(e):]
    stem, ext = os.path.splitext(name)
    return stem, ext


def compute(nodes, template, find, repl, regex, match_case, case, start, digits, change_ext=None):
    """New names for nodes (list of (node, new_name, problem))."""
    out = []
    flags = 0 if match_case else re.IGNORECASE
    pat = None
    if find:
        try:
            pat = re.compile(find if regex else re.escape(find), flags)
        except re.error as e:
            return [(n, n.name, f"Invalid pattern: {e}") for n in nodes]
    for i, n in enumerate(nodes):
        stem, ext = split_ext(n.name, n.is_dir)
        new = (template or "{name}")
        new = new.replace("{name}", stem)
        new = new.replace("{n}", str(start + i).zfill(max(1, digits)))
        new = new.replace("{date}", time.strftime("%Y-%m-%d", time.localtime(n.mtime or 0)))
        new = new.replace("{parent}", os.path.basename(os.path.dirname(n.path())) or "")
        if pat is not None:
            try:
                new = pat.sub(repl, new)
            except (re.error, IndexError) as e:
                return [(x, x.name, f"Invalid replacement: {e}") for x in nodes]
        if case == "lower":
            new = new.lower()
        elif case == "upper":
            new = new.upper()
        elif case == "title":
            new = new.title()
        if change_ext is not None and not n.is_dir:
            e = change_ext.strip()
            ext = ("." + e.lstrip(".")) if e else ""
        out.append([n, new.strip() + ext, ""])
    # problems: empty, slashes, duplicates, existing files outside the batch
    names = {}
    batch_paths = {os.path.join(os.path.dirname(n.path()), n.name) for n in nodes}
    for row in out:
        n, new, _ = row
        folder = os.path.dirname(n.path())
        if not new or new in (".", ".."):
            row[2] = "Empty name"
        elif "/" in new or "\0" in new:
            row[2] = "“/” is not allowed"
        else:
            key = (folder, new)
            if key in names:
                row[2] = "Same name twice"
                names[key][2] = "Same name twice"
            names[key] = row
            target = os.path.join(folder, new)
            if new != n.name and os.path.lexists(target) and target not in batch_paths:
                row[2] = "Exists already"
    return [tuple(r) for r in out]


def apply(rows):
    """Rename in two phases (via temporary names), so swaps like a→b, b→a work. Returns [(new, old)]."""
    todo = [(n, new) for n, new, problem in rows if not problem and new != n.name]
    temps = []
    for i, (n, new) in enumerate(todo):
        old = n.path()
        tmp = os.path.join(os.path.dirname(old), f".atlas-rename-{os.getpid()}-{i}")
        os.rename(old, tmp)
        temps.append((n, tmp, old, new))
    done = []
    for n, tmp, old, new in temps:
        target = os.path.join(os.path.dirname(old), new)
        os.rename(tmp, target)
        n.name = new
        done.append((target, old))
    return done


class BatchRename(QWidget):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.nodes = []
        self._prev_focus = None
        self.hide()
        self.frame = QFrame(self)
        self.frame.setObjectName("br")
        self.frame.setStyleSheet(f"QFrame#br {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER2}; "
                                 f"border-radius: 12px; }}")
        self.title = label("Rename", "Title")
        self.template = QLineEdit("{name}")
        self.template.setPlaceholderText("{name}")
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find")
        self.repl = QLineEdit()
        self.repl.setPlaceholderText("Replace with")
        self.regex = QCheckBox("Regex")
        self.match_case = QCheckBox("Match case")
        self.case = QComboBox()
        for t, v in (("Case unchanged", ""), ("lower case", "lower"), ("UPPER CASE", "upper"), ("Title Case", "title")):
            self.case.addItem(t, v)
        self.start = QSpinBox()
        self.start.setRange(0, 999999)
        self.start.setValue(1)
        self.start.setPrefix("start ")
        self.digits = QSpinBox()
        self.digits.setRange(1, 8)
        self.digits.setValue(2)
        self.digits.setSuffix(" digits")
        self.ext_cb = QCheckBox("New extension")
        self.ext = QLineEdit()
        self.ext.setPlaceholderText("e.g. jpg")
        self.ext.setEnabled(False)
        self.ext.setMaximumWidth(110)
        self.preview = QTableWidget(0, 3)
        self.preview.setHorizontalHeaderLabels(["Current name", "New name", ""])
        self.preview.verticalHeader().hide()
        self.preview.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview.setSelectionMode(QTableWidget.NoSelection)
        self.preview.setFocusPolicy(Qt.NoFocus)
        self.preview.setShowGrid(False)
        h = self.preview.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.status = label("", "Muted")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_ok = QPushButton("Rename")
        self.btn_ok.setProperty("variant", "primary")
        self.btn_cancel.clicked.connect(self.close)
        self.btn_ok.clicked.connect(self.accept)
        hint = label("Tokens: {name} original name · {n} number · {date} modified · {parent} folder   ·   "
                     "Enter rename · Esc cancel", "Faint", wrap=True)
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(8)
        lay.addWidget(self.title)
        lay.addLayout(hbox(label("Name", "Muted"), self.template, 1, spacing=10))
        lay.addLayout(hbox(label("Find", "Muted"), self.find, 1, self.repl, 1, self.regex, self.match_case, spacing=8))
        lay.addLayout(hbox(self.case, self.start, self.digits, 12, self.ext_cb, self.ext, None, spacing=8))
        lay.addWidget(hint)
        lay.addWidget(self.preview, 1)
        lay.addLayout(hbox(self.status, None, self.btn_cancel, self.btn_ok, spacing=8))
        for w in (self.template, self.find, self.repl, self.ext):
            w.textChanged.connect(self._schedule)
        for w in (self.regex, self.match_case, self.ext_cb):
            w.toggled.connect(self._schedule)
        self.ext_cb.toggled.connect(self.ext.setEnabled)
        self.case.currentIndexChanged.connect(self._schedule)
        self.start.valueChanged.connect(self._schedule)
        self.digits.valueChanged.connect(self._schedule)
        self.timer = QTimer(self, singleShot=True, interval=60, timeout=self.update_preview)
        self.rows = []

    # ------------------------------------------------------------ api
    def open_for(self, nodes):
        from PySide6.QtWidgets import QApplication
        self._prev_focus = QApplication.focusWidget()
        # numbering follows the natural name order (IMG_2 before IMG_10)
        self.nodes = sorted(nodes, key=lambda n: [int(t) if t.isdigit() else t.lower()
                                                   for t in re.split(r"(\d+)", n.name)])
        self.title.setText(f"Rename {len(self.nodes)} items")
        self.template.setText("{name}")
        self.find.clear()
        self.repl.clear()
        self.setGeometry(self.main.rect())
        w = min(820, self.width() - 60)
        h = min(640, self.height() - 80)
        self.frame.setGeometry((self.width() - w) // 2, 40, w, h)
        self.update_preview()
        self.show()
        self.raise_()
        self.template.setFocus()
        self.template.selectAll()

    def _schedule(self, *_):
        self.timer.start()

    def _params(self):
        return dict(template=self.template.text(), find=self.find.text(), repl=self.repl.text(),
                    regex=self.regex.isChecked(), match_case=self.match_case.isChecked(),
                    case=self.case.currentData(), start=self.start.value(), digits=self.digits.value(),
                    change_ext=self.ext.text() if self.ext_cb.isChecked() else None)

    def update_preview(self):
        self.rows = compute(self.nodes, **self._params())
        self.preview.setRowCount(len(self.rows))
        changes = problems = 0
        for r, (n, new, problem) in enumerate(self.rows):
            a = QTableWidgetItem(n.name)
            b = QTableWidgetItem(new)
            c = QTableWidgetItem(problem)
            a.setForeground(QColor(theme.TEXT2))
            if problem:
                problems += 1
                b.setForeground(QColor(theme.DANGER))
                c.setForeground(QColor(theme.DANGER))
            elif new != n.name:
                changes += 1
                b.setForeground(QColor(theme.TEXT))
            else:
                b.setForeground(QColor(theme.TEXT3))
            for col, it in enumerate((a, b, c)):
                self.preview.setItem(r, col, it)
        txt = f"{changes} of {len(self.rows)} will be renamed"
        if problems:
            txt += f" · {problems} problem{'s' if problems != 1 else ''} – fix them to continue"
        self.status.setText(txt)
        self.btn_ok.setEnabled(changes > 0 and problems == 0)

    def accept(self):
        self.timer.stop()
        self.update_preview()
        if not self.btn_ok.isEnabled():
            return
        try:
            done = apply(self.rows)
        except OSError as e:
            self.main.toast(f"Rename failed: {e}", "error")
            self.close()
            self.main.after_external_change([os.path.dirname(self.nodes[0].path())])
            return
        self.close()
        self.main.batch_renamed(done)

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

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.accept()
        else:
            super().keyPressEvent(e)
