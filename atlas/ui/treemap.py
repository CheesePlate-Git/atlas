"""Squarified, nested treemap of a directory node."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ..core import changes, fmt, preview
from ..core.model import Node
from . import icons, theme

MAX_DEPTH = 8
HEADER = 17

# Changes lens
C_NEW = QColor("#ff5e3a")
C_GREW = QColor("#ffb340")
C_SHRANK = QColor("#3fc8e4")
C_SAME = QColor("#3a3d44")


def squarify(values, rect: QRectF):
    total = sum(values)
    out = [QRectF() for _ in values]
    if total <= 0 or rect.width() <= 0 or rect.height() <= 0:
        return out
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    scale = w * h / total
    areas = [v * scale for v in values]
    n = len(areas)
    i = 0

    def worst(s, mn, mx, side):
        if s <= 0:
            return float("inf")
        s2 = s * s
        side2 = side * side
        return max(side2 * mx / s2, s2 / (side2 * mn))

    while i < n:
        side = min(w, h)
        if side <= 0:
            break
        s = areas[i]
        mn = mx = areas[i]
        j = i + 1
        cur = worst(s, mn, mx, side)
        while j < n:
            a = areas[j]
            nw = worst(s + a, min(mn, a), max(mx, a), side)
            if nw <= cur:
                s += a
                mn = min(mn, a)
                mx = max(mx, a)
                cur = nw
                j += 1
            else:
                break
        if w >= h:
            cw = s / h
            yy = y
            for k in range(i, j):
                hh = areas[k] / cw
                out[k] = QRectF(x, yy, cw, hh)
                yy += hh
            x += cw
            w -= cw
        else:
            rh = s / w
            xx = x
            for k in range(i, j):
                ww = areas[k] / rh
                out[k] = QRectF(xx, y, ww, rh)
                xx += ww
            y += rh
            h -= rh
        i = j
    return out


class Others:
    """Pseudo node for many small items lumped together."""

    def __init__(self, parent, size, count):
        self.parent = parent
        self.size = size
        self.count = count
        self.name = f"{count} more"
        self.is_dir = False
        self.flags = 0


class Item:
    __slots__ = ("rect", "node", "depth", "base", "header")

    def __init__(self, rect, node, depth, base, header=0):
        self.rect = rect
        self.node = node
        self.depth = depth
        self.base = base
        self.header = header


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(int(a.red() * (1 - t) + b.red() * t),
                  int(a.green() * (1 - t) + b.green() * t),
                  int(a.blue() * (1 - t) + b.blue() * t))


class TreemapWidget(QWidget):
    nodeClicked = Signal(object)
    nodeActivated = Signal(object)
    backRequested = Signal()
    contextRequested = Signal(object, object)  # node, global pos

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(140)
        self.setFocusPolicy(Qt.NoFocus)
        self.node: Node | None = None
        self.items: list[Item] = []
        self.hover: Item | None = None
        self.selected = None
        self.show_hidden = True
        self.message = None
        self.sub_message = ""
        self._pix: QPixmap | None = None
        self._dirty = True
        self._mouse = QPointF()
        self.f_label = QFont(theme.FONT)
        self.f_label.setPixelSize(11)
        self.f_label.setWeight(QFont.DemiBold)
        self.f_small = QFont(theme.FONT)
        self.f_small.setPixelSize(10)
        self.bases = [QColor(c) for c in theme.TREEMAP_BASES]
        self.content_preview = True
        self.live = False
        self._pcache: dict = {}
        self.f_mono = QFont(theme.MONO)
        self.f_mono.setPixelSize(9)
        self._budget = [0]
        self.lens = "size"          # "size" | "changes"
        self.since_text = ""

    def _preview_data(self, node):
        """Cached (kind, data) preview for a file node: ('img', QImage) / ('txt', str) / (None, None)."""
        path = node.path()
        key = (path, node.mtime)
        if key in self._pcache:
            return self._pcache[key]
        if self._budget[0] <= 0:
            return None, None
        self._budget[0] -= 1
        res = (None, None)
        cat = fmt.category(node.name)
        if cat == "Images" and node.lsize < 25_000_000:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            sz = reader.size()
            if sz.isValid() and sz.width() > 0:
                sz.scale(360, 360, Qt.KeepAspectRatio)
                reader.setScaledSize(sz)
                img = reader.read()
                if not img.isNull():
                    res = ("img", img)
        elif preview.is_text_candidate(node.name, node.lsize):
            t = preview.text_snippet(path)
            if t:
                res = ("txt", t)
        if len(self._pcache) > 4000:
            self._pcache.clear()
        self._pcache[key] = res
        return res

    def _draw_preview(self, p: QPainter, node, r: QRectF):
        kind, data = self._preview_data(node)
        if kind is None:
            return
        top = r.top() + (32 if r.height() > 38 else 18)
        area = QRectF(r.left() + 4, top, r.width() - 8, r.bottom() - top - 4)
        if area.height() < 12 or area.width() < 20:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(area, 3, 3)
        p.setClipPath(clip)
        if kind == "img":
            s = data.size().scaled(int(area.width()), int(area.height()), Qt.KeepAspectRatioByExpanding)
            target = QRectF(area.center().x() - s.width() / 2, area.center().y() - s.height() / 2, s.width(), s.height())
            p.setOpacity(0.92)
            p.drawImage(target, data)
        else:
            p.fillRect(area, QColor(0, 0, 0, 55))
            p.setFont(self.f_mono)
            p.setPen(QColor(255, 255, 255, 150))
            lh = 11
            y = area.top() + 3
            for line in data.splitlines():
                if y + lh > area.bottom():
                    break
                p.drawText(QRectF(area.left() + 4, y, area.width() - 8, lh), Qt.AlignLeft | Qt.AlignVCenter, line)
                y += lh
        p.restore()

    # ------------------------------------------------------------ api
    def set_node(self, node):
        self.node = node
        self.hover = None
        self.invalidate()

    def set_selected(self, node):
        self.selected = node
        self.update()

    def set_message(self, msg, sub=""):
        self.message = msg
        self.sub_message = sub
        self.update()

    def invalidate(self):
        self._dirty = True
        self.update()

    # ------------------------------------------------------------ layout
    def _kids(self, node):
        if not node.children:
            return []
        if self.show_hidden:
            kids = [c for c in node.children if c.size > 0]
        else:
            kids = [c for c in node.children if c.size > 0 and not c.name.startswith(".")]
        if self.live:  # still scanning: children aren't sorted yet
            kids.sort(key=lambda c: c.size, reverse=True)
        return kids

    def _layout(self):
        self.items = []
        if self.node is None:
            return
        r = QRectF(self.rect()).adjusted(10, 8, -10, -10)
        self._lay(self.node, r, 0, None)

    def _lay(self, node, rect, depth, base_idx):
        kids = self._kids(node)
        if not kids:
            return
        limit = 160 if depth == 0 else 80
        others = None
        if len(kids) > limit:
            rest = kids[limit:]
            kids = kids[:limit]
            others = Others(node, sum(c.size for c in rest), len(rest))
        entries = kids + ([others] if others else [])
        # drop items that would be invisibly small; lump them into "others"
        rects = squarify([c.size for c in entries], rect)
        for i, (c, rr) in enumerate(zip(entries, rects)):
            if rr.width() < 1.5 or rr.height() < 1.5:
                continue
            base = i if depth == 0 else base_idx
            it = Item(rr, c, depth, base)
            self.items.append(it)
            if (isinstance(c, Node) and c.is_dir and c.children and depth < MAX_DEPTH
                    and rr.width() > 34 and rr.height() > 30):
                header = HEADER if (rr.height() > 46 and rr.width() > 56) else 0
                it.header = header
                inner = rr.adjusted(3, header + (1 if header else 3), -3, -3)
                if inner.width() > 6 and inner.height() > 6:
                    self._lay(c, inner, depth + 1, base)

    # ------------------------------------------------------------ painting
    def _change_color(self, it: Item) -> QColor:
        n = it.node
        if isinstance(n, Others):
            return QColor("#2e3036")
        d = changes.delta(n)
        dim = (130 + it.depth * 14) if n.is_dir else 100
        if d is None or d == 0 or (abs(d) < 64_000 and abs(d) < n.size * 0.002):
            c = QColor(C_SAME)
            return c.darker(115 + it.depth * 10) if n.is_dir else c
        if changes.is_new(n):
            return QColor(C_NEW).darker(dim)
        rel = min(1.0, abs(d) / max(1, n.size if d > 0 else (n.size + abs(d))))
        t = min(1.0, (rel * 2.2) ** 0.5)            # small changes still show, big ones glow
        c = _mix(C_SAME, C_GREW if d > 0 else C_SHRANK, 0.25 + 0.75 * t)
        return c.darker(dim)

    def _color(self, it: Item) -> QColor:
        if self.lens == "changes":
            return self._change_color(it)
        base = self.bases[(it.base or 0) % len(self.bases)]
        n = it.node
        if isinstance(n, Others):
            return QColor("#3a3a40")
        if n.is_dir:
            return base.darker(150 + it.depth * 18)
        cat = fmt.category(n.name)
        cc = QColor(fmt.CAT_COLOR.get(cat, "#8e8e93"))
        c = _mix(base, cc, 0.22 if cat != "Other" else 0.0)
        return c.darker(108 + (it.depth % 3) * 8)

    def _render(self):
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(theme.BG))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        fm = QFontMetrics(self.f_label)
        fms = QFontMetrics(self.f_small)
        budget = [160]  # max new files read per render, keeps huge folders snappy
        self._budget = budget
        for it in self.items:
            r = it.rect.adjusted(1, 1, -1, -1)
            if r.width() < 1 or r.height() < 1:
                continue
            col = self._color(it)
            rad = 4 if r.width() > 12 and r.height() > 12 else 1.5
            path = QPainterPath()
            path.addRoundedRect(r, rad, rad)
            p.fillPath(path, col)
            if it.node.is_dir and not isinstance(it.node, Others):
                p.setPen(QPen(col.lighter(135), 1))
                p.drawPath(path)
            else:
                # subtle top highlight for files
                if r.height() > 6:
                    p.setPen(QPen(QColor(255, 255, 255, 22), 1))
                    p.drawLine(QPointF(r.left() + rad, r.top() + 0.5), QPointF(r.right() - rad, r.top() + 0.5))
            # labels
            name = it.node.name
            if it.header:
                p.setFont(self.f_label)
                p.setPen(QColor(255, 255, 255, 225))
                tag = ""
                if self.lens == "changes" and not isinstance(it.node, Others):
                    d = changes.delta(it.node)
                    tag = "new" if changes.is_new(it.node) else (fmt.signed_size(d) if d else "")
                tw = fms.horizontalAdvance(tag) + 8 if tag and r.width() > 110 else 0
                txt = fm.elidedText(name, Qt.ElideRight, int(r.width() - 10 - tw))
                p.drawText(QRectF(r.left() + 5, r.top() + 1, r.width() - 10 - tw, HEADER - 2), Qt.AlignVCenter | Qt.AlignLeft, txt)
                if tw:
                    p.setFont(self.f_small)
                    p.setPen(QColor(255, 255, 255, 200))
                    p.drawText(QRectF(r.right() - tw - 3, r.top() + 1, tw, HEADER - 2), Qt.AlignVCenter | Qt.AlignRight, tag)
            elif r.width() > 46 and r.height() > 22:
                p.setFont(self.f_label)
                p.setPen(QColor(255, 255, 255, 215))
                txt = fm.elidedText(name, Qt.ElideRight, int(r.width() - 10))
                p.drawText(QRectF(r.left() + 5, r.top() + 3, r.width() - 10, 14), Qt.AlignLeft | Qt.AlignVCenter, txt)
                if r.height() > 38:
                    p.setFont(self.f_small)
                    p.setPen(QColor(255, 255, 255, 140))
                    sub = fmt.size(it.node.size)
                    if self.lens == "changes" and not isinstance(it.node, Others):
                        d = changes.delta(it.node)
                        if changes.is_new(it.node):
                            sub = "new · " + sub
                            p.setPen(QColor(255, 255, 255, 220))
                        elif d:
                            sub = fmt.signed_size(d)
                            p.setPen(QColor(255, 255, 255, 220))
                    p.drawText(QRectF(r.left() + 5, r.top() + 17, r.width() - 10, 13), Qt.AlignLeft | Qt.AlignVCenter,
                               fms.elidedText(sub, Qt.ElideRight, int(r.width() - 10)))

            if (self.content_preview and self.lens == "size" and not isinstance(it.node, Others) and not it.node.is_dir
                    and r.width() > 64 and r.height() > 46):
                self._draw_preview(p, it.node, r)
        p.end()
        self._pix = pm
        if self.content_preview and budget[0] <= 0:
            QTimer.singleShot(40, self.invalidate)  # load remaining previews progressively

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.message:
            p.fillRect(self.rect(), QColor(theme.BG))
            p.setPen(QColor(theme.TEXT))
            f = QFont(theme.FONT)
            f.setPixelSize(15)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            r = QRectF(self.rect())
            p.drawText(r.adjusted(0, -14, 0, -14), Qt.AlignCenter, self.message)
            f.setPixelSize(12)
            f.setWeight(QFont.Normal)
            p.setFont(f)
            p.setPen(QColor(theme.TEXT2))
            p.drawText(r.adjusted(40, 16, -40, 16), Qt.AlignCenter,
                       QFontMetrics(f).elidedText(self.sub_message, Qt.ElideMiddle, int(r.width() - 80)))
            return
        if self._dirty or self._pix is None or self._pix.size() != self.size() * self.devicePixelRatioF():
            self._layout()
            self._render()
            self._dirty = False
        p.drawPixmap(0, 0, self._pix)
        if not self.items:
            p.setPen(QColor(theme.TEXT3))
            p.drawText(self.rect(), Qt.AlignCenter, "Empty folder" if self.node is not None else "")
            return
        # selection
        if self.selected is not None:
            for it in self.items:
                if it.node is self.selected:
                    r = it.rect.adjusted(0.5, 0.5, -0.5, -0.5)
                    p.setPen(QPen(QColor(theme.ACCENT), 2.2))
                    p.setBrush(QColor(10, 132, 255, 40))
                    p.drawRoundedRect(r, 4, 4)
                    break
        if self.hover is not None:
            r = self.hover.rect.adjusted(1, 1, -1, -1)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.2))
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRoundedRect(r, 4, 4)
            self._paint_tooltip(p, self.hover)

    def _paint_tooltip(self, p: QPainter, it: Item):
        n = it.node
        f1 = QFont(theme.FONT)
        f1.setPixelSize(13)
        f1.setWeight(QFont.DemiBold)
        f2 = QFont(theme.FONT)
        f2.setPixelSize(11)
        fm1, fm2 = QFontMetrics(f1), QFontMetrics(f2)
        parent = n.parent
        share = (n.size / parent.size) if parent is not None and parent.size else 0
        line1 = n.name
        line2 = f"{fmt.size(n.size)} · {fmt.pct(share)} of {parent.name if parent is not None else ''}"
        if isinstance(n, Others):
            line3 = "Too small to display"
        elif n.is_dir:
            line3 = f"{fmt.num(n.nfiles)} files · {fmt.num(n.ndirs)} folders"
        else:
            line3 = fmt.kind_label(n.name, False) + " · " + fmt.ago(n.mtime)
        line4 = ""
        if self.lens == "changes" and not isinstance(n, Others):
            d = changes.delta(n)
            if d is None:
                line4 = "Not in the earlier scan's view"
            elif changes.is_new(n):
                line4 = f"New since {self.since_text}"
            elif d == 0:
                line4 = f"Unchanged since {self.since_text}"
            else:
                line4 = f"{fmt.signed_size(d)} since {self.since_text} (was {fmt.size(n.prev)})"
        w = max(fm1.horizontalAdvance(line1), fm2.horizontalAdvance(line2), fm2.horizontalAdvance(line3) + 20,
                fm2.horizontalAdvance(line4)) + 46
        w = min(w, 420)
        h = 90 if line4 else 72
        x = self._mouse.x() + 14
        y = self._mouse.y() + 16
        if x + w > self.width() - 4:
            x = self._mouse.x() - w - 10
        if y + h > self.height() - 4:
            y = self._mouse.y() - h - 10
        box = QRectF(max(4, x), max(4, y), w, h)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(QColor(38, 40, 44, 242))
        p.drawRoundedRect(box, 9, 9)
        ic = icons.pixmap("folder_fill" if n.is_dir else "file_fill",
                          icons.FOLDER_BLUE if n.is_dir else fmt.CAT_COLOR.get(fmt.category(n.name), "#8e8e93"), 16)
        p.drawPixmap(int(box.left() + 10), int(box.top() + 11), ic)
        p.setFont(f1)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(box.left() + 32, box.top() + 8, w - 42, 20), Qt.AlignVCenter,
                   fm1.elidedText(line1, Qt.ElideMiddle, int(w - 42)))
        p.setFont(f2)
        p.setPen(QColor(theme.TEXT2))
        p.drawText(QRectF(box.left() + 32, box.top() + 28, w - 42, 16), Qt.AlignVCenter,
                   fm2.elidedText(line2, Qt.ElideRight, int(w - 42)))
        p.setPen(QColor(theme.TEXT3))
        p.drawText(QRectF(box.left() + 32, box.top() + 46, w - 42, 16), Qt.AlignVCenter,
                   fm2.elidedText(line3, Qt.ElideRight, int(w - 42)))
        if line4:
            d = changes.delta(n) or 0
            p.setPen(C_NEW if changes.is_new(n) else C_GREW if d > 0 else C_SHRANK if d < 0 else QColor(theme.TEXT2))
            p.drawText(QRectF(box.left() + 32, box.top() + 64, w - 42, 16), Qt.AlignVCenter,
                       fm2.elidedText(line4, Qt.ElideRight, int(w - 42)))

    # ------------------------------------------------------------ events
    def resizeEvent(self, e):
        self._dirty = True
        super().resizeEvent(e)

    def item_at(self, pos):
        for it in reversed(self.items):
            if it.rect.contains(pos):
                return it
        return None

    def mouseMoveEvent(self, e):
        self._mouse = e.position()
        it = self.item_at(self._mouse)
        self.hover = it
        self.setCursor(Qt.PointingHandCursor if it else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self, e):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.BackButton:
            self.backRequested.emit()
            return
        it = self.item_at(e.position())
        if it is None or isinstance(it.node, Others):
            return
        if e.button() == Qt.LeftButton:
            self.nodeClicked.emit(it.node)
        elif e.button() == Qt.RightButton:
            self.nodeClicked.emit(it.node)
            self.contextRequested.emit(it.node, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        it = self.item_at(e.position())
        if it is not None and not isinstance(it.node, Others) and e.button() == Qt.LeftButton:
            self.nodeActivated.emit(it.node)
