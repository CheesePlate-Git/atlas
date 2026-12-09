"""Code graph beside the treemap: every file of the graph as a dot in a force-directed layout, coloured by
community and ringed by specks for its classes and functions, with the selected file and its links (or the
folder shown) picked out. Drawn with QPainter from
graphify's graph.json; the unchanging part is cached in a pixmap, so hovering stays cheap."""
from __future__ import annotations

import math
import os
import random

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QToolTip, QWidget

from ..core import fmt
from ..core.codegraph import CodeGraph
from . import icons, theme
from .widgets import icon_button

RING = 16       # linked files named around a file (and walked with the arrow keys)
FOLDER = 12     # best-connected files named for a folder
MARGIN = 28


class CodeGraphWidget(QWidget):
    fileActivated = Signal(str)
    fillToggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(160, 140)
        self.setFocusPolicy(Qt.ClickFocus)
        self.g: CodeGraph | None = None
        self.center: str | None = None          # selected file (file mode)
        self.folder: str | None = None          # folder shown (folder mode)
        self.files: list[str] = []              # named files, walked with the arrow keys
        self.lit: set[str] = set()              # files drawn at full strength
        self.pts: dict[str, QPointF] = {}
        self.radius: dict[str, float] = {}
        self.focus_i = -1
        self.hover: str | None = None
        self.bg: QPixmap | None = None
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
        if (self.g, self.center) == (g, path) and self.pts:
            return
        self.g, self.center, self.folder = g, path, None
        self.files = [p for p, _ in g.connected(path, RING)]
        self.lit = {path, *(p for p, _ in g.connected(path))}
        self.focus_i = -1
        self._layout()

    def show_folder(self, g: CodeGraph, folder: str):
        if (self.g, self.folder, self.center) == (g, folder, None) and self.pts:
            return
        self.g, self.center, self.folder = g, None, folder
        under = g.files_under(folder)
        self.files = under[:FOLDER]
        self.lit = set(under)
        self.focus_i = -1
        self._layout()

    def set_filled(self, on: bool):
        self.btn_fill.setIcon(icons.icon("collapse" if on else "expand", theme.TEXT2, 16))
        self.btn_fill.setToolTip("Back to treemap and file list (Esc)" if on
                                 else "Fill the page with the code graph (Esc goes back)")

    def _layout(self):
        """Screen positions from the graph's 0..1 layout (none yet while it is being computed)."""
        self.pts, self.radius, self.bg = {}, {}, None
        g = self.g
        if g is not None and g.positions:
            w, h = self.width() - 2 * MARGIN, self.height() - 2 * MARGIN - 12
            for path, (x, y) in g.positions.items():
                self.pts[path] = QPointF(MARGIN + x * w, MARGIN + 12 + y * h)
                self.radius[path] = 2.5 + min(6.0, math.sqrt(g.size[path]) / 2)
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.btn_fill.move((self.width() - self.btn_fill.width()) // 2, 4)
        self._layout()

    # ------------------------------------------------------------ painting
    def _color(self, path: str) -> QColor:
        c = self.g.community.get(path) if self.g is not None else None
        return QColor(self.colors[(c or 0) % len(self.colors)])

    def _paint_bg(self):
        """All links and dots, the selection picked out: redrawn only when the selection or size changes."""
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(theme.BG))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        g, pts = self.g, self.pts
        lit = self.lit
        for a, others in g.links.items():
            pa = pts.get(a)
            if pa is None:
                continue
            for b, k in others.items():
                if a < b and b in pts:
                    on = a in lit and b in lit if self.folder else self.center in (a, b)
                    col = self._color(a)
                    col.setAlphaF(0.75 if on and self.center else 0.3 if on else 0.07)
                    p.setPen(QPen(col, (1.3 if on and self.center else 0.7) + min(1.5, 0.3 * math.log(k))))
                    p.drawLine(pa, pts[b])
        # each file's classes and functions as a little cloud of specks around it, for the look of the full graph
        scale = max(0.5, min(1.5, min(self.width(), self.height()) / 450))
        for path, pt in pts.items():
            n = g.size[path] - 1
            if n <= 0:
                continue
            rnd = random.Random(path)
            col = self._color(path)
            col.setAlphaF(0.55 if path in lit else 0.15)
            spoke = QColor(col)
            spoke.setAlphaF(0.12 if path in lit else 0.04)
            r0 = self.radius[path] + 2
            specks = []
            for i in range(n):
                a = i * 2.39996 + rnd.uniform(-0.4, 0.4)
                d = (r0 + 2.2 * math.sqrt(i + 1) * rnd.uniform(0.7, 1.4)) * scale
                specks.append(QPointF(pt.x() + d * math.cos(a), pt.y() + d * math.sin(a)))
            p.setPen(QPen(spoke, 0.6))
            for q in specks:
                p.drawLine(pt, q)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            for q in specks:
                p.drawEllipse(q, 1.1, 1.1)
        p.setPen(Qt.NoPen)
        for path, pt in pts.items():
            col = self._color(path)
            if path not in lit:
                col.setAlphaF(0.3)
            p.setBrush(col)
            r = self.radius[path]
            p.drawEllipse(pt, r, r)
        p.end()
        self.bg = pm

    def _label(self, p: QPainter, path: str, strong: bool, taken: list[QRectF]):
        """The file's name under its dot, unless it would cover a name already drawn (strong ones always)."""
        pt, r = self.pts[path], self.radius[path]
        fm = QFontMetrics(self.f_label)
        name = fm.elidedText(os.path.basename(path), Qt.ElideMiddle, 150)
        tw = fm.horizontalAdvance(name)
        rect = QRectF(pt.x() - tw / 2 - 3, pt.y() + r + 1, tw + 6, 15)
        if not strong and any(rect.intersects(t) for t in taken):
            return
        taken.append(rect)
        bg = QColor(theme.BG)
        bg.setAlphaF(0.7)
        p.fillRect(rect, bg)
        p.setPen(QColor(theme.TEXT if strong else theme.TEXT2))
        p.drawText(rect, Qt.AlignCenter, name)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG))
        g = self.g
        if g is None:
            return
        p.setFont(self.f_small)
        p.setPen(QColor(theme.TEXT3))
        if not self.pts:
            p.drawText(self.rect(), Qt.AlignCenter, "Laying out the code graph …")
            return
        if self.bg is None:
            self._paint_bg()
        p.drawPixmap(0, 0, self.bg)
        p.setRenderHint(QPainter.Antialiasing)
        linked = len(self.lit) - 1
        title = (f"{os.path.basename(self.center)} · {linked} linked file{'s' * (linked != 1)}" if self.center
                 else f"{fmt.home_short(self.folder)} · {len(self.lit)} of {len(self.pts)} code files")
        p.drawText(QRectF(10, 8, self.width() / 2 - 30, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(self.f_small).elidedText(title, Qt.ElideMiddle, int(self.width() / 2 - 30)))
        focused = self.files[self.focus_i] if 0 <= self.focus_i < len(self.files) else None
        # the hovered / focused file's links on top
        for hot in {self.hover, focused} - {None}:
            col = QColor(theme.ACCENT)
            for b in self.g.links.get(hot, {}):
                if b in self.pts:
                    p.setPen(QPen(col, 1.4))
                    p.drawLine(self.pts[hot], self.pts[b])
        for path in {self.center, self.hover, focused} - {None}:
            if path in self.pts:
                r = self.radius[path] + 2.5
                p.setPen(QPen(QColor(theme.ACCENT if path != self.center else theme.TEXT), 2))
                p.setBrush(self._color(path))
                p.drawEllipse(self.pts[path], r, r)
        p.setFont(self.f_label)
        taken: list[QRectF] = []
        strong = [q for q in (self.hover, focused, self.center) if q in self.pts]
        for path in strong:
            self._label(p, path, True, taken)
        for path in self.files:
            if path in self.pts and path not in strong:
                self._label(p, path, False, taken)

    # ------------------------------------------------------------ mouse and keys
    def _at(self, pt: QPointF) -> str | None:
        best, best_d = None, math.inf
        for path, c in self.pts.items():
            d = (c.x() - pt.x()) ** 2 + (c.y() - pt.y()) ** 2
            if d < best_d and d <= (self.radius[path] + 5) ** 2:
                best, best_d = path, d
        return best

    def mouseMoveEvent(self, e):
        hit = self._at(e.position())
        if hit != self.hover:
            self.hover = hit
            self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
            self.update()
            if hit and self.g is not None:
                ref = self.center
                rel = (f"\n{self.g.links[ref][hit]} links: {self.g.relation_text(ref, hit)}"
                       if ref and hit != ref and hit in self.g.links.get(ref, {}) else "")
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
        """While the graph has focus: arrows walk the named files, Enter goes to that file."""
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
