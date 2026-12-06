"""Left sidebar: places, devices, the tools popup and the discard pile."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTransform
from PySide6.QtWidgets import (QScrollArea, QWidget, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QStyledItemDelegate, QStyle, QVBoxLayout)

from ..core import fmt
from ..core.organizer import xdg_dirs
from . import icons, theme
from .state import CODE_DIRS, places_store, server_key, settings
from .widgets import ClickRow, label, vbox

TOOLS = [
    (0, "Overview", "treemap", "1"),
    (1, "Clean Up", "sparkles", "2"),
    (2, "Duplicates", "copy", "3"),
    (3, "Large & Unused", "clock", "4"),
    (4, "Sort Downloads", "sort", "5"),
    (5, "Virus Scan", "shield", "6"),
]

ROLE_PATH = Qt.UserRole
ROLE_SUB = Qt.UserRole + 1
ROLE_ICON = Qt.UserRole + 2
ROLE_HINT = Qt.UserRole + 3
ROLE_ACTIVE = Qt.UserRole + 4
ROLE_DEV = Qt.UserRole + 5
ROLE_EJECT = Qt.UserRole + 6
ROLE_NET = Qt.UserRole + 7        # network rows: ("mount", path, fstype, url) | ("server", url) | ("cloud", remote)
                                  # | ("browse",)
ROLE_FADED = Qt.UserRole + 8      # a place that isn't there right now, a server that isn't connected


def chord_for(path: str) -> str:
    """The `g …` key that jumps to a place, shown on its row."""
    h = os.path.expanduser("~")
    x = xdg_dirs()
    keys = {"/": "g s", h: "g h", x.get("XDG_DOCUMENTS_DIR"): "g o", x.get("XDG_DOWNLOAD_DIR"): "g d",
            x.get("XDG_PICTURES_DIR"): "g b", x.get("XDG_MUSIC_DIR"): "g m", x.get("XDG_VIDEOS_DIR"): "g v"}
    for extra in CODE_DIRS:
        p = os.path.join(h, extra)
        if os.path.isdir(p):
            keys[p] = "g p"
            break
    return keys.get(path, "")


def places():
    """(title, path, icon, key) of the places in the sidebar, in your order."""
    return [(d["title"], d["path"], d["icon"], chord_for(d["path"])) for d in places_store().items]


class SideDelegate(QStyledItemDelegate):
    def sizeHint(self, opt, index):
        if not index.data(ROLE_ICON):
            return QSize(200, 12)
        return QSize(200, 42 if index.data(ROLE_SUB) else 32)

    def paint(self, p: QPainter, opt, index):
        if not index.data(ROLE_ICON):
            return              # a spacer row
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(8, 1, -8, -1)
        selected = bool(opt.state & QStyle.State_Selected)
        hover = bool(opt.state & QStyle.State_MouseOver)
        active = bool(index.data(ROLE_ACTIVE))
        if selected or active:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT if selected else "#2c2c32"))
            p.drawRoundedRect(r, 7, 7)
        elif hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 12))
            p.drawRoundedRect(r, 7, 7)
        sub = index.data(ROLE_SUB)
        faded = bool(index.data(ROLE_FADED)) and not selected
        ic_col = "#ffffff" if selected else (theme.ACCENT if active else (theme.TEXT3 if faded else theme.TEXT2))
        pm = icons.pixmap(index.data(ROLE_ICON), ic_col, 16)
        p.drawPixmap(int(r.left() + 10), int(r.center().y() - 8), pm)
        f = QFont(theme.FONT)
        f.setPixelSize(13)
        f.setWeight(QFont.Medium)
        p.setFont(f)
        p.setPen(QColor("#ffffff" if selected else (theme.TEXT3 if faded else theme.TEXT)))
        hint = index.data(ROLE_HINT) or ""
        hint_w = 0
        if index.data(ROLE_EJECT):
            er = QRectF(r.right() - 30, r.center().y() - 11, 24, 22)
            if hover or selected:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 30))
                p.drawRoundedRect(er, 5, 5)
            p.drawPixmap(int(er.center().x() - 7), int(er.center().y() - 7),
                         icons.pixmap("eject", "#ffffff" if selected else theme.TEXT2, 14))
            hint_w = 26
            hint = ""
        if hint:
            fh = QFont(theme.FONT)
            fh.setPixelSize(10)
            fh.setWeight(QFont.DemiBold)
            fmh = QFontMetrics(fh)
            hint_w = fmh.horizontalAdvance(hint) + 10
            hr = QRectF(r.right() - hint_w - 8, r.center().y() - 8, hint_w, 16)
            p.setBrush(QColor(255, 255, 255, 40 if selected else 14))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(hr, 4, 4)
            p.setFont(fh)
            p.setPen(QColor("#ffffff" if selected else theme.TEXT3))
            p.drawText(hr, Qt.AlignCenter, hint)
            p.setFont(f)
            p.setPen(QColor("#ffffff" if selected else theme.TEXT))
        text_r = QRectF(r.left() + 36, r.top(), r.width() - 44 - hint_w - 6, r.height())
        fm = QFontMetrics(f)
        title = fm.elidedText(index.data(Qt.DisplayRole), Qt.ElideRight, int(text_r.width()))
        if sub:
            p.drawText(QRectF(text_r.left(), r.top() + 4, text_r.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, title)
            fs = QFont(theme.FONT)
            fs.setPixelSize(11)
            p.setFont(fs)
            p.setPen(QColor(230, 240, 255, 200) if selected else QColor(theme.TEXT3))
            p.drawText(QRectF(text_r.left(), r.top() + 21, text_r.width(), 15), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(fs).elidedText(sub, Qt.ElideMiddle, int(text_r.width())))
        else:
            p.drawText(text_r, Qt.AlignLeft | Qt.AlignVCenter, title)
        p.restore()

    # inline rename (F2 / "Rename"): an edit field over the title
    def createEditor(self, parent, opt, index):
        from PySide6.QtWidgets import QLineEdit
        e = QLineEdit(parent)
        e.setStyleSheet(f"QLineEdit {{ background: {theme.CARD2}; border: 1px solid {theme.ACCENT}; border-radius: 5px;"
                        f" padding: 0 4px; font-size: 13px; }}")
        return e

    def updateEditorGeometry(self, editor, opt, index):
        r = opt.rect
        editor.setGeometry(r.left() + 40, r.top() + 4, r.width() - 52, min(r.height() - 8, 24))


class SideList(QListWidget):
    ejectClicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setItemDelegate(SideDelegate(self))
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QListWidget { background: transparent; border: none; } "
                           "QListWidget::item { background: transparent; }")

    def mousePressEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        if it is not None and it.data(ROLE_EJECT):
            r = self.visualItemRect(it)
            if e.position().x() > r.right() - 40:
                self.ejectClicked.emit(it)
                return
        super().mousePressEvent(e)

    def fit(self):
        h = sum(self.sizeHintForRow(i) for i in range(self.count())) + 4
        self.setFixedHeight(h)


class ToolsPopup(QFrame):
    """The tools (Overview, Clean Up, Duplicates …) in a small panel that unfolds upwards from the Tools row."""

    picked = Signal(int)

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("ToolsPopup")
        self.setStyleSheet(f"QFrame#ToolsPopup {{ background: {theme.CARD2}; border: 1px solid {theme.BORDER2}; "
                           f"border-radius: 11px; }}")
        self.list = SideList()
        self.list.setFocusPolicy(Qt.StrongFocus)
        for idx, title, ic, hint in TOOLS:
            it = QListWidgetItem(title)
            it.setData(ROLE_PATH, idx)
            it.setData(ROLE_ICON, ic)
            it.setData(ROLE_HINT, hint)
            self.list.addItem(it)
        self.list.fit()
        self.list.itemClicked.connect(self._pick)
        self.list.itemActivated.connect(self._pick)
        head = label("TOOLS", "SectionLabel")
        head.setContentsMargins(14, 0, 0, 0)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 9, 0, 6)
        lay.setSpacing(4)
        lay.addWidget(head)
        lay.addWidget(self.list)
        self.anim = QPropertyAnimation(self, b"geometry", self)
        self.anim.setDuration(150)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.hide()

    def set_active(self, idx):
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setData(ROLE_ACTIVE, it.data(ROLE_PATH) == idx)
            if it.data(ROLE_PATH) == idx:
                self.list.setCurrentRow(i)
        self.list.viewport().update()

    def open_above(self, anchor: QWidget):
        win = self.parentWidget()
        top_left = anchor.mapTo(win, anchor.rect().topLeft())
        w = anchor.width()
        h = self.sizeHint().height()
        bottom = top_left.y() - 4
        end = QRect(top_left.x(), bottom - h, w, h)
        self.anim.stop()
        self.anim.setStartValue(QRect(end.x(), bottom - 1, w, 1))
        self.anim.setEndValue(end)
        self.setGeometry(QRect(end.x(), bottom - 1, w, 1))
        self.show()
        self.raise_()
        self.anim.start()
        self.list.setFocus()
        if self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        from PySide6.QtWidgets import QApplication
        QApplication.instance().installEventFilter(self)

    def close_popup(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance().removeEventFilter(self)
        self.anim.stop()
        self.hide()
        self.closed()

    def closed(self):   # replaced by the sidebar
        pass

    def _pick(self, it):
        idx = it.data(ROLE_PATH)
        self.close_popup()
        self.picked.emit(idx)

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.MouseButtonPress and self.isVisible():
            gp = e.globalPosition().toPoint()
            if not self.rect().contains(self.mapFromGlobal(gp)) and not self._on_anchor(gp):
                self.close_popup()
        elif t == QEvent.KeyPress and self.isVisible() and e.key() == Qt.Key_Escape:
            self.close_popup()
            return True
        elif t == QEvent.KeyPress and self.isVisible() and e.text() in tuple("123456") and not e.modifiers():
            it = self.list.item(int(e.text()) - 1)
            if it is not None:
                self._pick(it)
            return True
        return False

    def _on_anchor(self, gp):
        a = getattr(self, "anchor", None)
        return a is not None and a.rect().contains(a.mapFromGlobal(gp))


class PlacesList(SideList):
    """The places: drag a row to reorder it, drop a folder between rows to add it, drop files onto a row to
    copy or move them there."""

    MIME = "application/x-atlas-place"
    placeMoved = Signal(str, int)           # path, new index
    foldersAdded = Signal(list, int)        # paths, index
    filesDropped = Signal(list, str, bool)  # paths, destination, move

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self._press = None
        self._line: int | None = None       # insertion index while dragging
        self._into: int | None = None       # row that would receive dropped files

    # --- reordering by drag
    def mousePressEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        self._press = (e.position().toPoint(), it) if e.button() == Qt.LeftButton and it is not None \
            and isinstance(it.data(ROLE_PATH), str) else None
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        from PySide6.QtWidgets import QApplication
        if self._press is not None and e.buttons() & Qt.LeftButton and \
                (e.position().toPoint() - self._press[0]).manhattanLength() >= QApplication.startDragDistance():
            it = self._press[1]
            self._press = None
            from PySide6.QtCore import QMimeData, QPoint
            from PySide6.QtGui import QDrag
            md = QMimeData()
            md.setData(self.MIME, it.data(ROLE_PATH).encode())
            drag = QDrag(self)
            drag.setMimeData(md)
            drag.setPixmap(icons.pixmap(it.data(ROLE_ICON) or "folder", theme.ACCENT, 24))
            drag.setHotSpot(QPoint(-8, -8))
            drag.exec(Qt.MoveAction, Qt.MoveAction)
            self._clear_drop()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)

    # --- drops
    def _rows(self):
        return [i for i in range(self.count()) if isinstance(self.item(i).data(ROLE_PATH), str)]

    def _slot(self, y: int, files: bool):
        """(insert index, row to drop into) for a drag at height y."""
        rows = self._rows()
        for i in rows:
            r = self.visualItemRect(self.item(i))
            if r.top() <= y <= r.bottom():
                band = r.height() * 0.25
                if files and r.top() + band < y < r.bottom() - band and os.path.isdir(self.item(i).data(ROLE_PATH)):
                    return None, i
                return (i if y < r.center().y() else i + 1), None
        return (rows[-1] + 1 if rows else 0), None

    def _judge(self, e):
        md = e.mimeData()
        y = e.position().toPoint().y()
        if md.hasFormat(self.MIME):
            return "move", self._slot(y, False)[0], None
        from .dnd import local_paths
        paths = local_paths(md)
        if not paths:
            return None, None, None
        idx, into = self._slot(y, True)
        if into is not None:
            return "into", None, into
        store = places_store()
        if any(os.path.isdir(p) and not store.contains(p) for p in paths):
            return "add", idx, None
        return None, None, None

    def dragEnterEvent(self, e):
        self.dragMoveEvent(e)

    def dragMoveEvent(self, e):
        kind, idx, into = self._judge(e)
        self._line, self._into = idx, into
        self.viewport().update()
        if kind is None:
            e.ignore()
            return
        if kind == "into":
            e.setDropAction(Qt.MoveAction if e.modifiers() & Qt.ShiftModifier else Qt.CopyAction)
        else:
            e.setDropAction(Qt.MoveAction if kind == "move" else Qt.LinkAction)
        e.accept()

    def dragLeaveEvent(self, e):
        self._clear_drop()

    def _clear_drop(self):
        self._line = self._into = None
        self.viewport().update()

    def dropEvent(self, e):
        kind, idx, into = self._judge(e)
        self._clear_drop()
        if kind is None:
            e.ignore()
            return
        e.accept()
        if kind == "move":
            self.placeMoved.emit(bytes(e.mimeData().data(self.MIME)).decode(), idx)
        elif kind == "add":
            from .dnd import local_paths
            self.foldersAdded.emit([p for p in local_paths(e.mimeData()) if os.path.isdir(p)], idx)
        else:
            from .dnd import ask_copy_move, local_paths
            dest = self.item(into).data(ROLE_PATH)
            real = os.path.realpath(dest)
            srcs = [p for p in local_paths(e.mimeData()) if os.path.realpath(p) != real
                    and os.path.dirname(os.path.realpath(p)) != real]
            if not srcs:
                return
            move = ask_copy_move(self, self.viewport().mapToGlobal(e.position().toPoint()), dest, e.modifiers())
            if move is not None:
                self.filesDropped.emit(srcs, dest, move)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._line is None and self._into is None:
            return
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        if self._into is not None:
            r = QRectF(self.visualItemRect(self.item(self._into))).adjusted(8.5, 1.5, -8.5, -1.5)
            p.setPen(QColor(theme.ACCENT))
            p.setBrush(QColor(10, 132, 255, 40))
            p.drawRoundedRect(r, 7, 7)
        else:
            rows = self._rows()
            if self._line < self.count() and self._line in rows:
                y = self.visualItemRect(self.item(self._line)).top()
            elif rows:
                y = self.visualItemRect(self.item(rows[-1])).bottom() + 1
            else:
                y = 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(QRectF(14, y - 1, self.viewport().width() - 28, 2), 1, 1)
            p.drawEllipse(QRectF(10, y - 3, 6, 6))
        p.end()

    def fit(self):
        h = sum(self.sizeHintForRow(i) for i in range(self.count())) + 10   # a little room to drop below
        self.setFixedHeight(h)


class Section(QWidget):
    """A sidebar section: a header you click to fold it (remembered), an optional + button, and its list."""

    def __init__(self, key: str, title: str, body: QWidget, action=None):
        super().__init__()
        self.key = key
        self.body = body
        self.head = QFrame()
        self.head.setObjectName("SectionHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setToolTip("Click to fold or unfold")
        self.head.mouseReleaseEvent = lambda e: self.toggle() if e.button() == Qt.LeftButton else None
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(18, 0, 10, 0)
        hl.setSpacing(4)
        self.title = label(title, "SectionLabel")
        self.chev = QLabel()
        hl.addWidget(self.title, 0, Qt.AlignVCenter)
        hl.addWidget(self.chev, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        self.action = None
        if action is not None:
            ic, tip, fn = action
            b = QPushButton()
            b.setIcon(icons.icon(ic, theme.TEXT3, 13))
            b.setFixedSize(22, 18)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)   # a click must not take the keyboard away from the list
            b.setToolTip(tip)
            b.setIconSize(QSize(13, 13))
            b.setStyleSheet(f"QPushButton {{ border: none; border-radius: 5px; background: transparent; padding: 0;"
                            f" min-height: 18px; max-height: 18px; min-width: 22px; }} "
                            f"QPushButton:hover {{ background: {theme.CARD2}; }}")
            b.clicked.connect(fn)
            hl.addWidget(b, 0, Qt.AlignVCenter)
            self.action = b
        self.head.setFixedHeight(22)
        self.title.setContentsMargins(0, 0, 0, 0)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self.head)
        lay.addWidget(body)
        self.set_collapsed(key in self._folded(), save=False)

    @staticmethod
    def _folded() -> set[str]:
        v = settings().value("sidebar/folded", "")
        return set(v.split(",")) - {""} if isinstance(v, str) else set()

    def collapsed(self) -> bool:
        return self.body.isHidden()

    def set_collapsed(self, on: bool, save=True):
        self.body.setVisible(not on)
        self.chev.setPixmap(icons.pixmap("right" if on else "down", theme.TEXT3, 11))
        if save:
            f = self._folded()
            (f.add if on else f.discard)(self.key)
            settings().setValue("sidebar/folded", ",".join(sorted(f)))

    def toggle(self):
        self.set_collapsed(not self.collapsed())


class Sidebar(QFrame):
    placeActivated = Signal(str)
    placeOpen = Signal(str, str)                # path, "tab" | "window"
    deviceActivated = Signal(str, str)          # device path, mount point ("" if not mounted)
    deviceAction = Signal(str, str)             # action ("unmount" | "eject"), device path
    viewActivated = Signal(int)
    filesDropped = Signal(list, str, bool)      # paths, destination, move
    addCurrentRequested = Signal()
    connectRequested = Signal()                 # "+" on Network: the connect field
    serverConnect = Signal(str)                 # url
    networkDisconnect = Signal(str, str)        # mount point, fstype
    cloudConnect = Signal(str)                  # a Google Drive that isn't mounted: its rclone remote
    addCloudRequested = Signal()                # "Add Google Drive …"

    def __init__(self):
        super().__init__()
        self.setObjectName("Sidebar")
        self.setFixedWidth(250)
        self.store = places_store()
        self._active_root: str | None = None
        self._mounts: list = []

        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(26))
        name = QLabel("Atlas")
        name.setStyleSheet("font-size: 16px; font-weight: 700;")
        sub = label("Your files at a glance", "Faint")
        head = QHBoxLayout()
        head.setSpacing(9)
        head.addWidget(logo)
        head.addLayout(vbox(name, sub, spacing=0))
        head.addStretch(1)

        # places: yours to arrange
        self.places = PlacesList()
        self.places.setEditTriggers(QListWidget.NoEditTriggers)
        self.places.itemClicked.connect(self._place_clicked)
        self.places.itemChanged.connect(self._place_renamed)
        self.places.setContextMenuPolicy(Qt.CustomContextMenu)
        self.places.customContextMenuRequested.connect(self._place_menu)
        self.places.placeMoved.connect(self.store.move)
        self.places.foldersAdded.connect(self._add_folders)
        self.places.filesDropped.connect(self.filesDropped.emit)
        self.places_sec = Section("places", "LOCATIONS", self.places,
                                  ("plus", "Add the current folder  (Ctrl+D)\nor drag a folder here",
                                   self.addCurrentRequested.emit))

        # tools: a row that unfolds a popup upwards
        self.tools_popup: ToolsPopup | None = None
        self._active_view = 0
        self.tools_btn = ClickRow()
        self.tools_btn.setToolTip("Clean Up, Duplicates, Large & Unused, Sort Downloads, Virus Scan  (keys 1–6)")
        tl = QHBoxLayout(self.tools_btn)
        tl.setContentsMargins(10, 4, 10, 4)
        self.tools_icon = QLabel()
        self.tools_icon.setPixmap(icons.pixmap("grid", theme.TEXT2, 18))
        self.tools_title = QLabel("Tools")
        self.tools_title.setStyleSheet("font-weight: 600;")
        self.tools_sub = label("Clean up, duplicates …", "Faint")
        self.tools_arrow = QLabel()
        self._set_arrow(False)
        for w in (self.tools_icon, self.tools_title, self.tools_sub, self.tools_arrow):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        tl.addWidget(self.tools_icon)
        tl.addLayout(vbox(self.tools_title, self.tools_sub, spacing=0), 1)
        tl.addWidget(self.tools_arrow)
        self.tools_btn.clicked.connect(self.toggle_tools)

        self.pile_btn = ClickRow()
        pl = QHBoxLayout(self.pile_btn)
        pl.setContentsMargins(10, 4, 10, 4)
        pic = QLabel()
        pic.setPixmap(icons.pixmap("pile", theme.TEXT2, 18))
        self.pile_title = QLabel("Discard Pile")
        self.pile_title.setStyleSheet("font-weight: 600;")
        self.pile_sub = label("No items marked", "Faint")
        for w in (pic, self.pile_title, self.pile_sub):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        pl.addWidget(pic)
        pl.addLayout(vbox(self.pile_title, self.pile_sub, spacing=0), 1)
        self.pile_btn.clicked.connect(lambda: self.viewActivated.emit(6))

        self.shelf_btn = ClickRow()
        sl = QHBoxLayout(self.shelf_btn)
        sl.setContentsMargins(10, 4, 10, 4)
        sic = QLabel()
        sic.setPixmap(icons.pixmap("shelf", theme.TEXT2, 18))
        self.shelf_title = QLabel("Shelf")
        self.shelf_title.setStyleSheet("font-weight: 600;")
        self.shelf_sub = label("Collect files with S", "Faint")
        for w in (sic, self.shelf_title, self.shelf_sub):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        sl.addWidget(sic)
        sl.addLayout(vbox(self.shelf_title, self.shelf_sub, spacing=0), 1)
        self.shelf_btn.setToolTip("Files you collected to copy or move together  (9)")
        self.shelf_btn.clicked.connect(lambda: self.viewActivated.emit(8))

        hint = label("Ctrl K  Commands & search   ·   ?  Shortcuts", "Faint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet(f"color: {theme.TEXT3}; font-size: 11px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 14, 4, 10)
        lay.setSpacing(4)
        lay.addLayout(self._pad(head))
        lay.addSpacing(8)

        # devices
        self.devices = SideList()
        self.devices.itemClicked.connect(lambda it: self.deviceActivated.emit(it.data(ROLE_DEV), it.data(ROLE_PATH) or ""))
        self.devices.setContextMenuPolicy(Qt.CustomContextMenu)
        self.devices.customContextMenuRequested.connect(self._device_menu)
        self.dev_sec = Section("devices", "DEVICES", self.devices)
        self.dev_section = self.dev_sec

        # network: connected shares, servers you used before, and the network browser
        self.network = SideList()
        self.network.setEditTriggers(QListWidget.NoEditTriggers)
        self.network.itemClicked.connect(self._net_clicked)
        self.network.itemChanged.connect(self._server_renamed)
        self.network.ejectClicked.connect(self._net_eject)
        self.network.setContextMenuPolicy(Qt.CustomContextMenu)
        self.network.customContextMenuRequested.connect(self._net_menu)
        self.net_sec = Section("network", "NETWORK", self.network,
                               ("plus", "Connect to a server or add a Google Drive", self._net_add_menu))

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        bl.addWidget(self.places_sec)
        bl.addWidget(self.dev_sec)
        bl.addWidget(self.net_sec)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        self.set_drives([])
        self._fill_places()
        self._fill_network()
        self.store.changed.connect(self._store_changed)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BORDER};")
        lay.addWidget(line)
        lay.addWidget(self.tools_btn)
        lay.addWidget(self.shelf_btn)
        lay.addWidget(self.pile_btn)
        lay.addWidget(hint)

    def _pad(self, layout):
        layout.setContentsMargins(14, 0, 12, 0)
        return layout

    @staticmethod
    def _sub_for(path):
        try:
            du = shutil.disk_usage(path)
            return f"{fmt.size(du.free)} free of {fmt.size(du.total)}"
        except OSError:
            return "/"

    def _toast(self, msg, kind="info"):
        t = getattr(self.window(), "toast", None)
        if t is not None:
            t(msg, kind, ms=3000)

    def _store_changed(self):
        self._fill_places()
        self._fill_network()

    # ------------------------------------------------------------ places
    def _fill_places(self):
        self.places.blockSignals(True)
        self.places.clear()
        for d in self.store.items:
            path = d["path"]
            it = QListWidgetItem(d["title"])
            it.setData(ROLE_PATH, path)
            it.setData(ROLE_ICON, d["icon"])
            it.setData(ROLE_HINT, chord_for(path))
            if not os.path.isdir(path):
                it.setData(ROLE_FADED, True)
                it.setData(ROLE_SUB, "Not found")
            elif path == "/":
                it.setData(ROLE_SUB, self._sub_for("/"))
            it.setData(ROLE_ACTIVE, path == self._active_root)
            it.setToolTip(fmt.home_short(path))
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.places.addItem(it)
        if not self.store.items:
            it = QListWidgetItem("Drop folders here")
            it.setData(ROLE_ICON, "plus")
            it.setData(ROLE_FADED, True)
            it.setFlags(Qt.ItemIsEnabled)
            self.places.addItem(it)
        self.places.fit()
        self.places.blockSignals(False)

    def _place_clicked(self, it):
        path = it.data(ROLE_PATH)
        if not isinstance(path, str):
            return
        if not os.path.isdir(path):
            self._toast(f"{fmt.home_short(path)} isn't there right now – right-click to remove it", "warn")
            return
        self.placeActivated.emit(path)

    def _place_renamed(self, it):
        path = it.data(ROLE_PATH)
        i = self.store.index(path) if isinstance(path, str) else -1
        if i < 0 or it.text() == self.store.items[i]["title"]:
            return
        if it.text().strip():
            self.store.rename(path, it.text())
        else:
            self._fill_places()

    def rename_place(self, path):
        for i in range(self.places.count()):
            it = self.places.item(i)
            if it.data(ROLE_PATH) == path:
                self.places_sec.set_collapsed(False)
                self.places.editItem(it)
                return

    def _add_folders(self, paths, idx):
        added = 0
        for p in paths:
            if self.store.add(p, idx + added):
                added += 1
        if added:
            self._toast(f"Added {os.path.basename(paths[0].rstrip('/')) or paths[0]} to the sidebar" if added == 1
                        else f"Added {added} folders to the sidebar", "ok")

    def _place_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        it = self.places.itemAt(pos)
        path = it.data(ROLE_PATH) if it is not None else None
        m = QMenu(self)
        if isinstance(path, str):
            there = os.path.isdir(path)
            for ic, text, how in (("folder", "Open", "here"), ("plus", "Open in New Tab", "tab"),
                                  ("sidebar", "Open in New Window", "window")):
                a = m.addAction(icons.icon(ic), text,
                                (lambda p=path: self.placeActivated.emit(p)) if how == "here"
                                else (lambda p=path, h=how: self.placeOpen.emit(p, h)))
                a.setEnabled(there)
            m.addSeparator()
            m.addAction(icons.icon("doc"), "Rename …", lambda: self.places.editItem(it))
            i = self.store.index(path)
            up = m.addAction(icons.icon("up"), "Move Up", lambda: self.store.move(path, i - 1))
            up.setEnabled(i > 0)
            dn = m.addAction(icons.icon("down"), "Move Down", lambda: self.store.move(path, i + 2))
            dn.setEnabled(i < len(self.store.items) - 1)
            m.addAction(icons.icon("x"), "Remove from Sidebar", lambda: self.store.remove(path))
            m.addSeparator()
        rs = m.addAction(icons.icon("undo"), "Restore Default Places", self.store.reset)
        rs.setEnabled(self.store.custom)
        m.exec(self.places.viewport().mapToGlobal(pos))

    def refresh_disk(self):
        for i in range(self.places.count()):
            it = self.places.item(i)
            if it.data(ROLE_PATH) == "/":
                it.setData(ROLE_SUB, self._sub_for("/"))

    def _set_active_place(self, root_path: str | None):
        for lst in (self.places, self.network):
            lst.blockSignals(True)
            for i in range(lst.count()):
                it = lst.item(i)
                p = it.data(ROLE_PATH)
                it.setData(ROLE_ACTIVE, isinstance(p, str) and p == root_path)
            lst.blockSignals(False)
            lst.clearSelection()
            lst.viewport().update()

    def set_active_view(self, idx: int):
        self._active_view = idx
        if getattr(self, "_browse", None) is not None:
            self.network.blockSignals(True)
            self._browse.setData(ROLE_ACTIVE, idx == 7)
            self.network.blockSignals(False)
            self.network.viewport().update()
        tool = next((t for t in TOOLS if t[0] == idx and idx != 0), None)
        self.tools_sub.setText(tool[1] if tool else "Clean up, duplicates …")
        self.tools_title.setStyleSheet("font-weight: 600;" + (f" color: {theme.ACCENT};" if tool else ""))
        self.tools_icon.setPixmap(icons.pixmap(tool[2] if tool else "grid", theme.ACCENT if tool else theme.TEXT2, 18))
        if self.tools_popup is not None:
            self.tools_popup.set_active(idx)

    # ------------------------------------------------------------ network
    def set_network(self, mounts):
        self._mounts = list(mounts)
        self._fill_network()

    def _fill_network(self):
        from ..core import devices
        self.network.blockSignals(True)
        self.network.clear()
        saved = {server_key(s["url"]): s for s in self.store.servers}
        used = set()
        clouds = {c["path"]: c for c in self.store.clouds}
        for mp, fs, src in self._mounts:
            title, kind, url = devices.describe_mount(mp, fs, src)
            if fs == "fuse.rclone" and mp in clouds:
                title, kind = clouds.pop(mp)["remote"], "Google Drive"
            key = server_key(url) if url else None
            srv = saved.get(key) if key else None
            if srv is not None:
                used.add(key)
                title = srv["title"] or title
            it = QListWidgetItem(title)
            it.setData(ROLE_PATH, mp)
            it.setData(ROLE_ICON, {"Phone": "usb", "Google Drive": "cloud"}.get(kind, "server"))
            it.setData(ROLE_SUB, f"{kind} · connected")
            it.setData(ROLE_EJECT, True)
            it.setData(ROLE_NET, ("mount", mp, fs, url))
            it.setData(ROLE_ACTIVE, mp == self._active_root)
            it.setToolTip(f"{url or src}\n{mp}  (⏏ disconnect)")
            if srv is not None:
                it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.network.addItem(it)
        for key, srv in saved.items():
            if key in used:
                continue
            it = QListWidgetItem(srv["title"] or server_title(srv["url"]))
            it.setData(ROLE_ICON, "server")
            it.setData(ROLE_SUB, f"{server_kind(srv['url'])} · click to connect")
            it.setData(ROLE_FADED, True)
            it.setData(ROLE_NET, ("server", srv["url"]))
            it.setToolTip(srv["url"])
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.network.addItem(it)
        for c in clouds.values():       # Google Drives that aren't mounted
            it = QListWidgetItem(c["remote"])
            it.setData(ROLE_ICON, "cloud")
            it.setData(ROLE_SUB, "Google Drive · click to connect")
            it.setData(ROLE_FADED, True)
            it.setData(ROLE_NET, ("cloud", c["remote"]))
            it.setToolTip(c["path"])
            self.network.addItem(it)
        it = QListWidgetItem("Browse Network")
        it.setData(ROLE_PATH, 7)
        it.setData(ROLE_ICON, "globe")
        it.setData(ROLE_HINT, "8")
        it.setData(ROLE_SUB, "Find servers on your network")
        it.setData(ROLE_NET, ("browse",))
        it.setData(ROLE_ACTIVE, self._active_view == 7)
        self.network.addItem(it)
        self._browse = it
        self.network.fit()
        self.network.blockSignals(False)

    def _net_clicked(self, it):
        net = it.data(ROLE_NET) or ()
        if not net:
            return
        if net[0] == "mount":
            self.placeActivated.emit(net[1])
        elif net[0] == "server":
            self.serverConnect.emit(net[1])
        elif net[0] == "cloud":
            self.cloudConnect.emit(net[1])
        else:
            self.viewActivated.emit(7)

    def _net_add_menu(self):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction(icons.icon("link"), "Connect to Server …", self.connectRequested.emit)
        m.addAction(icons.icon("cloud"), "Add Google Drive …", self.addCloudRequested.emit)
        m.exec(QCursor.pos())

    def _net_eject(self, it):
        net = it.data(ROLE_NET) or ()
        if net and net[0] == "mount":
            self.networkDisconnect.emit(net[1], net[2])

    def _net_url(self, it) -> str:
        net = it.data(ROLE_NET) or ()
        return net[3] if net and net[0] == "mount" else (net[1] if net and net[0] == "server" else "")

    def _server_renamed(self, it):
        url = self._net_url(it)
        srv = next((s for s in self.store.servers if server_key(s["url"]) == server_key(url)), None) if url else None
        if srv is not None and it.text().strip() and it.text() != (srv["title"] or server_title(srv["url"])):
            self.store.rename_server(srv["url"], it.text())

    def _net_menu(self, pos):
        from PySide6.QtWidgets import QApplication, QMenu
        it = self.network.itemAt(pos)
        net = (it.data(ROLE_NET) if it is not None else None) or ()
        m = QMenu(self)
        if net and net[0] == "browse":
            m.addAction(icons.icon("globe"), "Browse Network", lambda: self.viewActivated.emit(7))
            m.addAction(icons.icon("link"), "Connect to Server …", self.connectRequested.emit)
            m.addAction(icons.icon("cloud"), "Add Google Drive …", self.addCloudRequested.emit)
        elif net and net[0] == "cloud":
            m.addAction(icons.icon("link"), "Connect", lambda: self.cloudConnect.emit(net[1]))
            m.addAction(icons.icon("globe"), "Manage in Network", lambda: self.viewActivated.emit(7))
        elif net:
            url = self._net_url(it)
            saved = bool(url) and any(server_key(s["url"]) == server_key(url) for s in self.store.servers)
            if net[0] == "mount":
                mp = net[1]
                m.addAction(icons.icon("folder"), "Open", lambda: self.placeActivated.emit(mp))
                m.addAction(icons.icon("plus"), "Open in New Tab", lambda: self.placeOpen.emit(mp, "tab"))
                m.addAction(icons.icon("sidebar"), "Open in New Window", lambda: self.placeOpen.emit(mp, "window"))
                m.addAction(icons.icon("eject"), "Disconnect", lambda: self.networkDisconnect.emit(mp, net[2]))
            else:
                m.addAction(icons.icon("link"), "Connect", lambda: self.serverConnect.emit(url))
            m.addSeparator()
            if url:
                m.addAction(icons.icon("copy"), "Copy Address", lambda: QApplication.clipboard().setText(url))
            if saved:
                m.addAction(icons.icon("doc"), "Rename …", lambda: self.network.editItem(it))
                m.addAction(icons.icon("x"), "Remove from Sidebar", lambda: self.store.remove_server(url))
            elif url:
                m.addAction(icons.icon("plus"), "Keep in Sidebar", lambda: self.store.add_server(url))
        else:
            return
        m.exec(self.network.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ tools popup
    def _set_arrow(self, open_: bool):
        pm = icons.pixmap("up", theme.TEXT2, 14)
        if open_:
            pm = pm.transformed(QTransform().rotate(180))
        self.tools_arrow.setPixmap(pm)

    def toggle_tools(self):
        if self.tools_popup is not None and self.tools_popup.isVisible():
            self.tools_popup.close_popup()
            return
        if self.tools_popup is None:
            self.tools_popup = ToolsPopup(self.window())
            self.tools_popup.anchor = self.tools_btn
            self.tools_popup.picked.connect(self.viewActivated.emit)
            self.tools_popup.closed = lambda: self._set_arrow(False)
        self.tools_popup.set_active(self._active_view)
        self._set_arrow(True)
        self.tools_popup.open_above(self.tools_btn)

    def tools_open(self) -> bool:
        return self.tools_popup is not None and self.tools_popup.isVisible()

    def set_shelf(self, count: int):
        self.shelf_sub.setText(f"{count} item{'s' if count != 1 else ''} collected" if count else "Collect files with S")
        self.shelf_title.setStyleSheet("font-weight: 600;" + (f" color: {theme.ACCENT};" if count else ""))

    def set_pile(self, count: int, total: int):
        self.pile_sub.setText("No items marked" if not count else f"{count} items · {fmt.size(total)}")
        self.pile_title.setStyleSheet("font-weight: 600;" + (f" color: #ff8a82;" if count else ""))

    def set_drives(self, drives):
        if not hasattr(self, "dev_sec"):
            return
        self._drives = drives
        self.devices.clear()
        for d in drives:
            it = QListWidgetItem(d.title)
            it.setData(ROLE_DEV, d.path)
            it.setData(ROLE_PATH, d.mountpoint or "")
            it.setData(ROLE_ICON, "usb" if d.removable else "drive")
            it.setData(ROLE_EJECT, bool(d.mountpoint))
            it.setToolTip(f"{d.path} · {d.fstype}" + (f" · mounted at {d.mountpoint}  (⏏ unmount)" if d.mountpoint else ""))
            if d.mountpoint:
                try:
                    du = shutil.disk_usage(d.mountpoint)
                    sub = f"{fmt.size(du.free)} free of {fmt.size(du.total)}"
                except OSError:
                    sub = d.mountpoint
            else:
                sub = f"{fmt.size(d.size)} · click to mount"
            it.setData(ROLE_SUB, sub)
            self.devices.addItem(it)
        self.devices.fit()
        self.dev_sec.setVisible(bool(drives))

    def drive_label(self, path: str) -> str | None:
        for d in getattr(self, "_drives", []):
            if d.mountpoint and d.mountpoint == path:
                return d.title
        return None

    def _device_menu(self, pos):
        it = self.devices.itemAt(pos)
        if it is None:
            return
        from PySide6.QtWidgets import QMenu
        from . import icons as _ic
        dev = it.data(ROLE_DEV)
        m = QMenu(self)
        if it.data(ROLE_PATH):
            m.addAction(_ic.icon("folder"), "Open", lambda: self.deviceActivated.emit(dev, it.data(ROLE_PATH)))
            m.addAction(_ic.icon("x"), "Unmount", lambda: self.deviceAction.emit("unmount", dev))
        else:
            m.addAction(_ic.icon("drive"), "Mount && open", lambda: self.deviceActivated.emit(dev, ""))
        m.addAction(_ic.icon("up"), "Safely remove (eject)", lambda: self.deviceAction.emit("eject", dev))
        m.exec(self.devices.viewport().mapToGlobal(pos))

    def set_active_place(self, root_path: str | None):
        self._active_root = root_path
        for i in range(self.devices.count()):
            it = self.devices.item(i)
            it.setData(ROLE_ACTIVE, bool(it.data(ROLE_PATH)) and it.data(ROLE_PATH) == root_path)
        self.devices.viewport().update()
        self._set_active_place(root_path)

    def place_label(self, path: str) -> str | None:
        lbl = self.drive_label(path)
        if lbl:
            return lbl
        for i in range(self.places.count()):
            it = self.places.item(i)
            if it.data(ROLE_PATH) == path:
                return it.text()
        return None


def server_title(url: str) -> str:
    """"media on nas" for smb://nas/media, "pi.local" for sftp://bob@pi.local/."""
    import re
    m = re.match(r"^\w+://(?:[^@/]+@)?([^/:]+)(?::\d+)?/*([^/]*)", url)
    if not m:
        return url
    host, share = m.group(1), m.group(2)
    return f"{share} on {host}" if share and url.lower().startswith(("smb", "nfs", "afp")) else host


def server_kind(url: str) -> str:
    scheme = url.split("://", 1)[0].lower()
    return {"smb": "Windows share", "sftp": "SSH", "ssh": "SSH", "nfs": "NFS", "dav": "WebDAV", "davs": "WebDAV",
            "ftp": "FTP", "afp": "AFP"}.get(scheme, scheme.upper())
