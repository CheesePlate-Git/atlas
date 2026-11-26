"""Operations panel: running copies, moves, extractions and compressions with progress and Cancel."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ..core import fmt
from . import icons, theme
from .widgets import hbox, label, vbox


class OpRow(QFrame):
    def __init__(self, panel, title, task, icon="copy", determinate=True, unit="bytes"):
        super().__init__()
        self.unit = unit
        self.panel = panel
        self.task = task
        self.started = time.monotonic()
        self.setObjectName("OpRow")
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon, theme.ACCENT, 15, 1.8))
        ic.setFixedSize(16, 16)
        self.title = label(title, None)
        self.title.setStyleSheet("font-weight: 600;")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.sub = label("Starting …", "Faint")
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setRange(0, 0 if not determinate else 1000)
        self.bar.setStyleSheet(f"QProgressBar {{ background: {theme.BORDER2}; border: none; border-radius: 2px; }}"
                               f"QProgressBar::chunk {{ background: {theme.ACCENT}; border-radius: 2px; }}")
        self.cancel = QPushButton()
        self.cancel.setProperty("variant", "ghost")
        self.cancel.setIcon(icons.icon("x", theme.TEXT2, 13))
        self.cancel.setToolTip("Cancel")
        self.cancel.setFocusPolicy(Qt.NoFocus)
        self.cancel.setFixedSize(24, 22)
        self.cancel.setFocusPolicy(Qt.NoFocus)
        self.cancel.setCursor(Qt.PointingHandCursor)
        self.cancel.clicked.connect(self._cancel)
        top = hbox(ic, self.title, self.cancel, spacing=8)
        top.setStretchFactor(self.title, 1)
        self.setLayout(vbox(top, self.sub, self.bar, spacing=4, margins=(12, 9, 8, 10)))
        task.progress.connect(self._progress)

    def _progress(self, p):
        if isinstance(p, tuple) and len(p) == 3 and isinstance(p[0], int) and isinstance(p[1], int):
            done, total, name = p
            if self.bar.maximum() == 0:
                self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / max(1, total)))
            el = max(0.3, time.monotonic() - self.started)
            speed = done / el
            eta = (total - done) / speed if speed > 0 else 0
            rest = f" · {int(eta // 60)}:{int(eta % 60):02d} left" if eta > 2 else ""
            if self.unit == "bytes":
                self.sub.setText(f"{fmt.size(done)} of {fmt.size(total)} · {fmt.size(speed)}/s{rest}  —  {name}")
            else:
                self.sub.setText(f"{fmt.num(done)} of {fmt.num(total)} files{rest}  —  {name}")
        elif isinstance(p, tuple) and len(p) == 2:
            self.sub.setText(f"{fmt.num(p[0])} files  —  {p[1]}")

    def _cancel(self):
        self.task.cancel()
        self.sub.setText("Cancelling …")
        self.cancel.setEnabled(False)


class OpsPanel(QWidget):
    """Stack of running operations in the bottom right corner of the window (every window shows all of them)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setObjectName("OpsPanel")
        self.setStyleSheet(f"QWidget#OpsPanel {{ background: {theme.CARD2}; border: 1px solid {theme.BORDER2}; "
                           f"border-radius: 10px; }} QFrame#OpRow {{ background: transparent; }}")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 2, 0, 2)
        self.lay.setSpacing(0)
        self.rows: list[OpRow] = []
        self.hide()
        from .state import hub
        hub().op_added.connect(self._show)

    def add(self, title, task, icon="copy", determinate=True, unit="bytes"):
        """Show an operation – in every open Atlas window, not just this one."""
        from .state import hub
        hub().op_added.emit(dict(title=title, task=task, icon=icon, determinate=determinate, unit=unit))

    def _show(self, op: dict) -> OpRow:
        task = op["task"]
        row = OpRow(self, op["title"], task, op["icon"], op["determinate"], op["unit"])
        self.rows.append(row)
        self.lay.addWidget(row)
        task.finished.connect(lambda r=row: self._remove(r))
        if task.isFinished():                      # it may already be done before we got here
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda r=row: self._remove(r))
        self.place()
        self.show()
        self.raise_()
        return row

    def _remove(self, row):
        if row in self.rows:
            self.rows.remove(row)
            row.hide()
            row.deleteLater()
        if not self.rows:
            self.hide()
        else:
            self.place()

    def running(self) -> int:
        return len(self.rows)

    def place(self):
        p = self.parentWidget()
        if p is None:
            return
        w = min(380, max(260, p.width() // 3))
        self.setFixedWidth(w)
        self.adjustSize()
        self.move(p.width() - w - 16, p.height() - self.height() - 16)
