"""Shared widgets: background tasks, buttons with key hints, headers, toast."""
from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget, QAbstractItemView)

from ..core.model import Cancelled
from . import icons, theme

_RUNNING: set = set()


def shutdown(timeout_ms: int = 4000) -> bool:
    """On exit: cancel background work and let it finish (e.g. a scan being saved). True if all stopped."""
    import time
    end = time.monotonic() + timeout_ms / 1000
    for t in list(_RUNNING):
        t.cancel()
    for t in list(_RUNNING):
        left = max(0, int((end - time.monotonic()) * 1000))
        if t.isRunning() and not t.wait(left):
            return False
    return True


class Task(QThread):
    progress = Signal(object)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.cancel_event = threading.Event()
        _RUNNING.add(self)
        self.finished.connect(lambda: _RUNNING.discard(self))

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            r = self.fn(*self.args, progress=self.progress.emit, cancel=self.cancel_event, **self.kwargs)
            if self.cancel_event.is_set():
                self.failed.emit("cancelled")
            else:
                self.done.emit(r)
        except Cancelled:
            self.failed.emit("cancelled")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.failed.emit(str(e))


def run_task(fn, *args, on_done=None, on_progress=None, on_fail=None, **kwargs) -> Task:
    t = Task(fn, *args, **kwargs)
    if on_done:
        t.done.connect(on_done)
    if on_progress:
        t.progress.connect(on_progress)
    if on_fail:
        t.failed.connect(on_fail)
    t.start()
    return t


def hbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def vbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def _add(lay, it):
    if it is None:
        lay.addStretch(1)
    elif isinstance(it, int):
        lay.addSpacing(it)
    elif isinstance(it, QWidget):
        lay.addWidget(it)
    else:
        lay.addLayout(it)


def label(text="", obj=None, wrap=False, sel=False):
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    if wrap:
        l.setWordWrap(True)
    if sel:
        l.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return l


def kbd(text):
    l = QLabel(text)
    l.setObjectName("Kbd")
    l.setAttribute(Qt.WA_TransparentForMouseEvents)
    return l


def button(text, icon_name=None, variant=None, shortcut=None, tip=None, on_click=None, icon_color=None):
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if icon_name:
        col = icon_color or ("#ffffff" if variant == "primary" else theme.TEXT2)
        b.setIcon(icons.icon(icon_name, col, 16))
        b.setIconSize(QSize(15, 15))
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if tip or shortcut:
        b.setToolTip(f"{tip or text}" + (f"  ({shortcut})" if shortcut else ""))
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    return b


def icon_button(icon_name, tip, on_click=None, checkable=False, size=16):
    b = QPushButton()
    b.setProperty("variant", "ghost")
    b.setIcon(icons.icon(icon_name, theme.TEXT2, size))
    b.setIconSize(QSize(size, size))
    b.setFixedSize(30, 28)
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    return b


class ActionButton(QPushButton):
    """Full-width button: icon + text left, keyboard hint right."""

    def __init__(self, text, icon_name, hint="", variant="action", on_click=None):
        super().__init__()
        self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        primary = variant == "actionPrimary"
        danger = variant == "actionDanger"
        col = "#ffffff" if primary else ("#ff8a82" if danger else theme.TEXT2)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 8, 0)
        lay.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, col, 15))
        ic.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text_label = QLabel(text)
        self.text_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        if primary:
            self.text_label.setStyleSheet("color: white; font-weight: 600;")
        elif danger:
            self.text_label.setStyleSheet("color: #ff8a82;")
        lay.addWidget(ic)
        lay.addWidget(self.text_label, 1)
        if hint:
            k = kbd(hint)
            if primary:
                k.setStyleSheet("background: rgba(255,255,255,0.22); color: white;")
            lay.addWidget(k)
        self.setMinimumHeight(32)
        if on_click:
            self.clicked.connect(lambda *_: on_click())


class ClickRow(QFrame):
    """A clickable row with hover highlight (a QPushButton ignores child layouts for sizing)."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ClickRow")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"QFrame#ClickRow {{ border-radius: 7px; background: transparent; }} "
                           f"QFrame#ClickRow:hover {{ background: {theme.CARD2}; }}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class PageHeader(QWidget):
    def __init__(self, title, subtitle="", icon_name=None, parent=None):
        super().__init__(parent)
        self.title = label(title, "Title")
        self.subtitle = label(subtitle, "Subtitle", wrap=True)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        left = QVBoxLayout()
        left.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(10)
        if icon_name:
            ic = QLabel()
            ic.setPixmap(icons.pixmap(icon_name, theme.ACCENT, 22, 2))
            row.addWidget(ic)
        row.addWidget(self.title)
        row.addStretch(1)
        left.addLayout(row)
        left.addWidget(self.subtitle)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 14)
        lay.addLayout(left, 1)
        lay.addLayout(self.actions)


class Divider(QFrame):
    def __init__(self, vertical=False):
        super().__init__()
        if vertical:
            self.setFixedWidth(1)
        else:
            self.setFixedHeight(1)
        self.setStyleSheet(f"background: {theme.BORDER};")


class FilterEdit(QLineEdit):
    """Line edit for filtering a list. Esc clears + returns focus, Down moves into the list."""

    def __init__(self, placeholder="Filter …", target: QAbstractItemView | None = None):
        super().__init__()
        self.setObjectName("Filter")
        self.setPlaceholderText(placeholder)
        self.target = target
        self.addAction(icons.icon("search", theme.TEXT3, 14), QLineEdit.LeadingPosition)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.text():
                self.clear()
            elif self.target:
                self.target.setFocus()
            return
        if e.key() in (Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter) and self.target is not None:
            self.target.setFocus()
            if self.target.model() and self.target.model().rowCount() and not self.target.currentIndex().isValid():
                self.target.setCurrentIndex(self.target.model().index(0, 0))
            return
        super().keyPressEvent(e)


class StatBlock(QWidget):
    def __init__(self, caption, value="—"):
        super().__init__()
        self.cap = label(caption, "StatLabel")
        self.val = label(value, "StatValue")
        lay = vbox(self.cap, self.val, spacing=1)
        self.setLayout(lay)

    def set(self, v):
        self.val.setText(v)


class Tile(QFrame):
    def __init__(self, caption, value="—"):
        super().__init__()
        self.setObjectName("Tile")
        self.cap = label(caption, "StatLabel")
        self.val = label(value, "StatValue")
        self.val.setStyleSheet("font-size: 15px;")
        self.setLayout(vbox(self.cap, self.val, spacing=2, margins=(10, 8, 10, 9)))

    def set(self, v):
        self.val.setText(v)


class Toast(QWidget):
    """Small notification at the bottom of the window, optionally with an action."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"Toast {{ background: {theme.CARD2}; border: 1px solid {theme.BORDER2}; border-radius: 10px; }}")
        self.icon = QLabel()
        self.text = QLabel()
        self.text.setStyleSheet("font-weight: 500;")
        self.action_btn = QPushButton()
        self.action_btn.setProperty("variant", "ghost")
        self.action_btn.setStyleSheet(f"color: {theme.ACCENT}; font-weight: 600;")
        self.action_btn.setFocusPolicy(Qt.NoFocus)
        self.action_btn.setCursor(Qt.PointingHandCursor)
        self.action_btn.clicked.connect(self._do_action)
        lay = hbox(self.icon, self.text, self.action_btn, spacing=10, margins=(14, 9, 10, 9))
        self.setLayout(lay)
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)
        self._action = None
        self.hide()

    def show_message(self, text, kind="info", action_text=None, action=None, ms=4500):
        name, col = {"info": ("info", theme.ACCENT), "ok": ("check_circle", theme.OK),
                     "warn": ("warning", theme.WARN), "error": ("warning", theme.DANGER)}.get(kind, ("info", theme.ACCENT))
        self.icon.setPixmap(icons.pixmap(name, col, 16, 2))
        self.text.setText(text)
        self._action = action
        self.action_btn.setVisible(bool(action))
        if action_text:
            self.action_btn.setText(action_text)
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self.timer.start(ms)

    def _place(self):
        p = self.parentWidget()
        if p:
            self.adjustSize()
            self.move((p.width() - self.width()) // 2, p.height() - self.height() - 46)

    def _do_action(self):
        a = self._action
        self.hide()
        if a:
            a()


class Spinner(QWidget):
    """Tiny indeterminate spinner (optionally clickable)."""

    clicked = Signal()

    def __init__(self, size=16, clickable=False):
        super().__init__()
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(size, size)
        self.angle = 0
        self.timer = QTimer(self, interval=40, timeout=self._tick)

    def mousePressEvent(self, e):
        self.clicked.emit()

    def start(self):
        self.timer.start()
        self.show()

    def stop(self):
        self.timer.stop()
        self.hide()

    def _tick(self):
        self.angle = (self.angle + 30) % 360
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(2, 2, -2, -2)
        pen = p.pen()
        pen.setWidthF(2)
        pen.setColor(QColor(theme.BORDER2))
        p.setPen(pen)
        p.drawEllipse(r)
        pen.setColor(QColor(theme.ACCENT))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self.angle * 16, 100 * 16)
