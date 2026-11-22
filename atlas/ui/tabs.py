"""Tabs: several locations open side by side (like Dolphin). One explorer view is shared; each tab
remembers its scan, folder, selection and back/forward history."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QTabBar, QToolButton, QWidget

from . import icons, theme
from .widgets import icon_button


class Tab:
    def __init__(self, path: str, ws_path: str | None = None, select: str | None = None):
        self.path = path            # folder shown
        self.ws_path = ws_path      # scanned location the folder belongs to
        self.select = select        # selected item
        self.back: list = []        # explorer history (nodes of that scan)
        self.fwd: list = []

    def to_dict(self):
        return {"path": self.path, "ws": self.ws_path, "select": self.select}

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("path") or "~", d.get("ws"), d.get("select"))


class TabBar(QTabBar):
    middleClicked = Signal(int)
    closeClicked = Signal(int)
    emptyDoubleClicked = Signal()
    menuRequested = Signal(int, object)   # tab index (-1 = empty area), global pos

    def __init__(self):
        super().__init__()
        self.setMovable(True)
        self.setExpanding(False)
        self.setDocumentMode(True)
        self.setElideMode(Qt.ElideMiddle)
        self.setUsesScrollButtons(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setDrawBase(False)
        self.setStyleSheet(f"""
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {theme.TEXT2}; border: 1px solid transparent; border-radius: 7px;
    padding: 5px 0 5px 12px; margin: 0 2px; min-width: 60px; max-width: 220px; }}
QTabBar::tab:hover {{ background: {theme.HOVER}; color: {theme.TEXT}; }}
QTabBar::tab:selected {{ background: {theme.CARD}; color: {theme.TEXT}; border-color: {theme.BORDER2}; }}
QTabBar QToolButton#TabClose {{ background: transparent; border: none; border-radius: 4px; padding: 0; }}
QTabBar QToolButton#TabClose:hover {{ background: {theme.BORDER2}; }}
QTabBar QToolButton {{ background: {theme.PANEL}; border: none; }}
""")

    def add(self, text: str, index: int) -> int:
        i = self.insertTab(index, text)
        b = QToolButton()
        b.setObjectName("TabClose")
        b.setIcon(icons.icon("x", theme.TEXT3, 12))
        b.setIconSize(QSize(12, 12))
        b.setFixedSize(18, 18)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip("Close tab (Ctrl+W)")
        holder = QWidget(self)
        holder.setFixedSize(26, 18)
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 8, 0)
        hl.addWidget(b)
        b.clicked.connect(lambda: self.closeClicked.emit(self._index_of(holder)))
        self.setTabButton(i, QTabBar.RightSide, holder)
        return i

    def _index_of(self, button) -> int:
        for i in range(self.count()):
            if self.tabButton(i, QTabBar.RightSide) is button:
                return i
        return -1

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MiddleButton:
            i = self.tabAt(e.position().toPoint())
            if i >= 0:
                self.middleClicked.emit(i)
                return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self.tabAt(e.position().toPoint()) < 0:
            self.emptyDoubleClicked.emit()
            return
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        self.menuRequested.emit(self.tabAt(e.pos()), e.globalPos())


class TabStrip(QFrame):
    """The tab bar row: tabs + a "+" button. Hidden while only one tab is open."""

    def __init__(self, on_new):
        super().__init__()
        self.setObjectName("TabStrip")
        self.setStyleSheet(f"QFrame#TabStrip {{ background: {theme.BG}; border-bottom: 1px solid {theme.BORDER}; }}")
        self.bar = TabBar()
        self.btn_new = icon_button("plus", "New tab (Ctrl+T)", on_new)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(4)
        lay.addWidget(self.bar, 0)
        lay.addWidget(self.btn_new)
        lay.addStretch(1)


class MiddleClick(QObject):
    """Middle-click on a widget: `path_at(pos)` gives a folder, `on_path(path)` opens it (in a new tab)."""

    def __init__(self, widget, path_at, on_path):
        super().__init__(widget)
        self.path_at = path_at
        self.on_path = on_path
        widget.installEventFilter(self)

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick) \
                and e.button() == Qt.MiddleButton:
            if t == QEvent.MouseButtonRelease:
                p = self.path_at(e.position().toPoint())
                if p:
                    self.on_path(p)
            return True
        return False
