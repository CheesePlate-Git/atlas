"""Mini code graph beside the treemap: the selected file and the files linked to it, or the best-connected
files of the folder shown. Drawn with QPainter from Atlas's cached graphify graph."""
from __future__ import annotations

import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from ..core import fmt
from ..core.codegraph import CodeGraph
from . import icons, theme
from .widgets import icon_button

RING = 16       # linked files shown around a file
FOLDER = 24     # files shown for a folder


class CodeGraphWidget(QWidget):
    fileActivated = Signal(str)
    fillToggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(160, 140)
        self.setFocusPolicy(Qt.ClickFocus)
        self.g: CodeGraph | None = None
        self.center: str | None = None          # file in the middle (file mode)
        self.folder: str | None = None          # folder shown (folder mode)
        self.files: list[str] = []              # around the ring
        self.pos: dict[str, QPointF] = {}
        self.radius: dict[str, float] = {}
        self.focus_i = -1
        self.hover: str | None = None
        self.more = 0
        self.f_label = QFont(theme.FONT)
        self.f_label.setPixelSize(11)
        self.f_label.setWeight(QFont.DemiBold)
        self.f_small = QFont(theme.FONT)
        self.f_small.setPixelSize(10)
        self.colors = [QColor(c) for c in theme.TREEMAP_BASES]
        self.btn_fill = icon_button("expand", "Fill the page with the code graph (Esc goes back)",
                                    lambda: self.fillToggled.emit())
        self.btn_fill.setParent(self)

    # ------------------------------------------------------------ content
    def show_file(self, g: CodeGraph, path: str):
        if (self.g, self.center) == (g, path):
            return
        self.g, self.center, self.folder = g, path, None
        linked = g.connected(path)
        self.files = [p for p, _ in linked[:RING]]
        self.more = max(0, len(linked) - RING)
        self.focus_i = -1
        self._layout()

    def show_folder(self, g: CodeGraph, folder: str):
        if (self.g, self.folder, self.center) == (g, folder, None):
            return
        self.g, self.center, self.folder = g, None, folder
        all_files = g.files_under(folder)
        self.files = all_files[:FOLDER]
        self.more = len(all_files) - len(self.files)
        self.focus_i = -1
        self._layout()

    def set_filled(self, on: bool):
        self.btn_fill.setIcon(icons.icon("collapse" if on else "expand", theme.TEXT2, 16))
        self.btn_fill.setToolTip("Back to treemap and file list (Esc)" if on
                                 else "Fill the page with the code graph (Esc goes back)")

    def _layout(self):
        self.pos, self.radius = {}, {}
        w, h = self.width(), self.height()
        c = QPointF(w / 2, h / 2 + 10)
        ring = max(40.0, min(w, h) / 2 - 46)
        n = len(self.files)
        g = self.g
        if g is None:
            return
        if self.center is not None:
            self.pos[self.center] = c
            self.radius[self.center] = 14
        for i, p in enumerate(self.files):
            a = -math.pi / 2 + 2 * math.pi * i / max(1, n)
            self.pos[p] = QPointF(c.x() + ring * 1.25 * math.cos(a), c.y() + ring * math.sin(a))
            weight = (g.links[self.center][p] if self.center is not None
                      else sum(g.links.get(p, {}).values()))
            self.radius[p] = 5 + min(9.0, 2.2 * math.log1p(weight))
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.btn_fill.move((self.width() - self.btn_fill.width()) // 2, 4)
        self._layout()

    # ------------------------------------------------------------ painting
    def _color(self, path: str) -> QColor:
        c = self.g.community.get(path) if self.g is not None else None
        return self.colors[(c or 0) % len(self.colors)]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.BG))
        g = self.g
        if g is None:
            return
        p.setFont(self.f_small)
        p.setPen(QColor(theme.TEXT3))
        title = (f"{os.path.basename(self.center)} · {len(self.files) + self.more} linked files" if self.center
                 else f"{fmt.home_short(self.folder)} · best-connected code files")
        p.drawText(QRectF(10, 8, self.width() / 2 - 30, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_small).elidedText(title, Qt.ElideMiddle, int(self.width() / 2 - 30)))
        if not self.files and self.center is None:
            p.drawText(self.rect(), Qt.AlignCenter, "No code files here")
            return
        # links
        top = max([g.links[a][b] for a in self.pos for b in self.pos if a < b and b in g.links.get(a, {})] or [1])
        for a in self.pos:
            for b in self.pos:
                if a < b and b in g.links.get(a, {}):
                    k = g.links[a][b]
                    hot = self.hover in (a, b) or (self.focus_i >= 0 and self.files[self.focus_i] in (a, b))
                    col = QColor(theme.ACCENT if hot else theme.TEXT3)
                    col.setAlphaF(0.9 if hot else 0.18 + 0.5 * k / top)
                    p.setPen(QPen(col, 0.8 + 3.2 * k / top))
                    p.drawLine(self.pos[a], self.pos[b])
        # nodes and names
        fm = QFontMetrics(self.f_label)
        focused = self.files[self.focus_i] if 0 <= self.focus_i < len(self.files) else None
        for path, pt in self.pos.items():
            r = self.radius[path]
            p.setPen(QPen(QColor(theme.ACCENT if path in (self.hover, focused) else theme.BG), 2.2))
            p.setBrush(self._color(path))
            p.drawEllipse(pt, r, r)
            name = os.path.basename(path)
            p.setFont(self.f_label)
            p.setPen(QColor(theme.TEXT if path in (self.center, self.hover, focused) else theme.TEXT2))
            tw = min(fm.horizontalAdvance(name), 150)
            p.drawText(QRectF(pt.x() - tw / 2 - 2, pt.y() + r + 2, tw + 4, 16), Qt.AlignCenter,
                       fm.elidedText(name, Qt.ElideMiddle, 150))
        if self.more:
            p.setFont(self.f_small)
            p.setPen(QColor(theme.TEXT3))
            p.drawText(QRectF(0, self.height() - 22, self.width() - 10, 16), Qt.AlignRight | Qt.AlignVCenter,
                       f"+{self.more} more")

    # ------------------------------------------------------------ mouse and keys
    def _at(self, pt: QPointF) -> str | None:
        for path, c in self.pos.items():
            r = self.radius[path] + 4
            if (c.x() - pt.x()) ** 2 + (c.y() - pt.y()) ** 2 <= r * r:
                return path
        return None

    def mouseMoveEvent(self, e):
        hit = self._at(e.position())
        if hit != self.hover:
            self.hover = hit
            self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
            self.update()
            if hit and self.g is not None:
                ref = self.center
                rel = (f"\n{self.g.links[ref][hit]} links: {self.g.relation_text(ref, hit)}"
                       if ref and hit != ref else "")
                QToolTip.showText(e.globalPosition().toPoint(), fmt.home_short(hit) + rel, self)
            else:
                QToolTip.hideText()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        hit = self._at(e.position())
        if hit and e.button() == Qt.LeftButton:
            self.fileActivated.emit(hit)

    def handle_key(self, k) -> bool:
        """While the graph has focus: arrows walk around the ring, Enter goes to that file."""
        if k in (Qt.Key_Right, Qt.Key_Down, Qt.Key_Left, Qt.Key_Up) and self.files:
            step = 1 if k in (Qt.Key_Right, Qt.Key_Down) else -1
            self.focus_i = (self.focus_i + step) % len(self.files) if self.focus_i >= 0 \
                else (0 if step > 0 else len(self.files) - 1)
            self.update()
            return True
        if k in (Qt.Key_Return, Qt.Key_Enter) and 0 <= self.focus_i < len(self.files):
            self.fileActivated.emit(self.files[self.focus_i])
            return True
        return False
