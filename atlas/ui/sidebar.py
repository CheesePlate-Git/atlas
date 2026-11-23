"""Left sidebar: places, recent folders, devices, the tools popup and the discard pile."""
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
from .widgets import ClickRow, label, vbox

TOOLS = [
    (0, "Overview", "treemap", "1"),
    (1, "Clean Up", "sparkles", "2"),
    (2, "Duplicates", "copy", "3"),
    (3, "Large & Unused", "clock", "4"),
    (4, "Sort Downloads", "sort", "5"),
    (5, "Virus Scan", "shield", "6"),
]
RECENT_SHOWN = 5

ROLE_PATH = Qt.UserRole
ROLE_SUB = Qt.UserRole + 1
ROLE_ICON = Qt.UserRole + 2
ROLE_HINT = Qt.UserRole + 3
ROLE_ACTIVE = Qt.UserRole + 4
ROLE_DEV = Qt.UserRole + 5
ROLE_EJECT = Qt.UserRole + 6


def places():
    h = os.path.expanduser("~")
    x = xdg_dirs()
    out = [("Computer", "/", "drive", "g s"), ("Home", h, "home", "g h")]
    for key, title, ic, hint in [("XDG_DESKTOP_DIR", "Desktop", "desktop", ""),
                                 ("XDG_DOCUMENTS_DIR", "Documents", "doc", "g o"),
                                 ("XDG_DOWNLOAD_DIR", "Downloads", "download", "g d"),
                                 ("XDG_PICTURES_DIR", "Pictures", "image", "g b"),
                                 ("XDG_MUSIC_DIR", "Music", "music", "g m"),
                                 ("XDG_VIDEOS_DIR", "Videos", "video", "g v")]:
        p = x.get(key)
        if p and os.path.isdir(p) and p != h:
            out.append((title, p, ic, hint))
    for extra in ("Projects", "Projekte", "code", "dev"):
        p = os.path.join(h, extra)
        if os.path.isdir(p):
            out.append((extra, p, "code", "g p"))
            break
    return out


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
        ic_col = "#ffffff" if selected else (theme.ACCENT if active else theme.TEXT2)
        pm = icons.pixmap(index.data(ROLE_ICON), ic_col, 16)
        p.drawPixmap(int(r.left() + 10), int(r.center().y() - 8), pm)
        f = QFont(theme.FONT)
        f.setPixelSize(13)
        f.setWeight(QFont.Medium)
        p.setFont(f)
        p.setPen(QColor("#ffffff" if selected else theme.TEXT))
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


class Sidebar(QFrame):
    placeActivated = Signal(str)
    recentMenu = Signal(str, object)            # path, global position
    deviceActivated = Signal(str, str)          # device path, mount point ("" if not mounted)
    deviceAction = Signal(str, str)             # action ("unmount" | "eject"), device path
    viewActivated = Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("Sidebar")
        self.setFixedWidth(250)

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

        self.places = SideList()
        for title, path, ic, hint in places():
            it = QListWidgetItem(title)
            it.setData(ROLE_PATH, path)
            it.setData(ROLE_ICON, ic)
            it.setData(ROLE_HINT, hint)
            it.setData(ROLE_SUB, self._sub_for(path))
            self.places.addItem(it)
        self.places.fit()
        self.places.itemClicked.connect(lambda it: self.placeActivated.emit(it.data(ROLE_PATH)))

        # recent folders (the most important ones, see state.History)
        self.recent = SideList()
        self.recent.itemClicked.connect(lambda it: self.placeActivated.emit(it.data(ROLE_PATH)))
        self.recent.setContextMenuPolicy(Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self._recent_menu)
        self.recent_section = self._section("RECENT")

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

        hint = label("Ctrl K  Commands & search   ·   ?  Shortcuts", "Faint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet(f"color: {theme.TEXT3}; font-size: 11px;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 14, 4, 10)
        lay.setSpacing(4)
        lay.addLayout(self._pad(head))
        lay.addSpacing(8)

        # devices + network
        self.devices = SideList()
        self.devices.itemClicked.connect(lambda it: self.deviceActivated.emit(it.data(ROLE_DEV), it.data(ROLE_PATH) or ""))
        self.devices.setContextMenuPolicy(Qt.CustomContextMenu)
        self.devices.customContextMenuRequested.connect(self._device_menu)
        self.dev_section = self._section("DEVICES")
        self.network = SideList()
        it = QListWidgetItem("Network")
        it.setData(ROLE_PATH, 7)
        it.setData(ROLE_ICON, "globe")
        it.setData(ROLE_HINT, "8")
        it.setData(ROLE_SUB, "Shares & servers")
        self.network.addItem(it)
        self.network.fit()
        self.network.itemClicked.connect(lambda it: self.viewActivated.emit(7))

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)
        bl.addWidget(self._section("LOCATIONS"))
        bl.addWidget(self.places)
        bl.addSpacing(6)
        bl.addWidget(self.recent_section)
        bl.addWidget(self.recent)
        bl.addSpacing(6)
        bl.addWidget(self.dev_section)
        bl.addWidget(self.devices)
        bl.addSpacing(6)
        bl.addWidget(self._section("NETWORK"))
        bl.addWidget(self.network)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        self.set_drives([])
        self.set_recent([])
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BORDER};")
        lay.addWidget(line)
        lay.addWidget(self.tools_btn)
        lay.addWidget(self.pile_btn)
        lay.addWidget(hint)

    def _pad(self, layout):
        layout.setContentsMargins(14, 0, 12, 0)
        return layout

    def _section(self, text):
        l = label(text, "SectionLabel")
        l.setContentsMargins(18, 0, 0, 2)
        return l

    @staticmethod
    def _sub_for(path):
        if path == "/":
            try:
                du = shutil.disk_usage("/")
                return f"{fmt.size(du.free)} free of {fmt.size(du.total)}"
            except OSError:
                return "/"
        return fmt.home_short(path)

    def refresh_disk(self):
        for i in range(self.places.count()):
            it = self.places.item(i)
            if it.data(ROLE_PATH) == "/":
                it.setData(ROLE_SUB, self._sub_for("/"))

    def _set_active_place(self, root_path: str | None):
        for i in range(self.places.count()):
            it = self.places.item(i)
            it.setData(ROLE_ACTIVE, it.data(ROLE_PATH) == root_path)
        self.places.clearSelection()
        self.places.viewport().update()

    def set_active_view(self, idx: int):
        self._active_view = idx
        self.network.item(0).setData(ROLE_ACTIVE, idx == 7)
        self.network.viewport().update()
        tool = next((t for t in TOOLS if t[0] == idx and idx != 0), None)
        self.tools_sub.setText(tool[1] if tool else "Clean up, duplicates …")
        self.tools_title.setStyleSheet("font-weight: 600;" + (f" color: {theme.ACCENT};" if tool else ""))
        self.tools_icon.setPixmap(icons.pixmap(tool[2] if tool else "grid", theme.ACCENT if tool else theme.TEXT2, 18))
        if self.tools_popup is not None:
            self.tools_popup.set_active(idx)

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

    # ------------------------------------------------------------ recent folders
    def set_recent(self, paths):
        self.recent.clear()
        for p in paths[:RECENT_SHOWN]:
            it = QListWidgetItem(os.path.basename(p.rstrip("/")) or p)
            it.setData(ROLE_PATH, p)
            it.setData(ROLE_ICON, "clock")
            it.setData(ROLE_SUB, fmt.home_short(os.path.dirname(p.rstrip("/"))))
            it.setToolTip(p)
            self.recent.addItem(it)
        self.recent.fit()
        self.recent.setVisible(bool(paths))
        self.recent_section.setVisible(bool(paths))

    def _recent_menu(self, pos):
        it = self.recent.itemAt(pos)
        if it is not None:
            self.recentMenu.emit(it.data(ROLE_PATH), self.recent.viewport().mapToGlobal(pos))

    def set_active_recent(self, path):
        for i in range(self.recent.count()):
            it = self.recent.item(i)
            it.setData(ROLE_ACTIVE, it.data(ROLE_PATH) == path)
        self.recent.viewport().update()

    def set_pile(self, count: int, total: int):
        self.pile_sub.setText("No items marked" if not count else f"{count} items · {fmt.size(total)}")
        self.pile_title.setStyleSheet("font-weight: 600;" + (f" color: #ff8a82;" if count else ""))

    def set_drives(self, drives):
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
        self.devices.setVisible(bool(drives))
        self.dev_section.setVisible(bool(drives))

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
