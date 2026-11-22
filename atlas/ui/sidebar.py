"""Left sidebar: places, tools and the discard pile."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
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
    (6, "Discard Pile", "pile", "7"),
]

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
        return QSize(200, 42 if index.data(ROLE_SUB) else 32)

    def paint(self, p: QPainter, opt, index):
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


class Sidebar(QFrame):
    placeActivated = Signal(str)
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

        self.tools = SideList()
        for idx, title, ic, hint in TOOLS:
            it = QListWidgetItem(title)
            it.setData(ROLE_PATH, idx)
            it.setData(ROLE_ICON, ic)
            it.setData(ROLE_HINT, hint)
            self.tools.addItem(it)
        self.tools.fit()
        self.tools.itemClicked.connect(lambda it: self.viewActivated.emit(it.data(ROLE_PATH)))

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
        bl.addWidget(self.dev_section)
        bl.addWidget(self.devices)
        bl.addSpacing(6)
        bl.addWidget(self._section("NETWORK"))
        bl.addWidget(self.network)
        bl.addSpacing(6)
        bl.addWidget(self._section("TOOLS"))
        bl.addWidget(self.tools)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        self.set_drives([])
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BORDER};")
        lay.addWidget(line)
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
        self.network.item(0).setData(ROLE_ACTIVE, idx == 7)
        self.network.viewport().update()
        for i in range(self.tools.count()):
            it = self.tools.item(i)
            it.setData(ROLE_ACTIVE, it.data(ROLE_PATH) == idx)
        self.tools.clearSelection()
        self.tools.viewport().update()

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
