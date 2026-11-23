"""File list table with comfortable multi-selection.

* A narrow margin left of the names (the "gutter") shows a check circle: click it to mark or unmark a row
  without losing the others, drag in it (or in the empty space below the rows) to lasso a range. Lassoing
  always adds to what is marked already, starting on a marked row unmarks instead.
* Shift+↑/↓ marks, releasing Shift keeps the marks: the arrows then only move the cursor (a ring around the
  row) and Shift+arrows marks the next range on top. Insert marks the row under the cursor and moves on,
  Ctrl+Space toggles it, Esc clears back to the row under the cursor.
* Tapping Shift on its own while the mouse is over a row marks it too (tap again to unmark).
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QItemSelection, QItemSelectionModel, QPersistentModelIndex, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QIcon, QPainter, QPalette, QPen, QPainterPath
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QLineEdit, QPlainTextEdit, QRubberBand, QStyle,
                               QStyledItemDelegate, QTableView, QTextEdit, QWidget)

from . import theme
from .models import CUT_ROLE, NODE_ROLE, is_hidden

GUTTER = 24

_NAV = {
    Qt.Key_Up: QAbstractItemView.MoveUp,
    Qt.Key_Down: QAbstractItemView.MoveDown,
    Qt.Key_PageUp: QAbstractItemView.MovePageUp,
    Qt.Key_PageDown: QAbstractItemView.MovePageDown,
    Qt.Key_Home: QAbstractItemView.MoveHome,
    Qt.Key_End: QAbstractItemView.MoveEnd,
}


class _ShiftTap(QObject):
    """App-wide: Shift pressed and released on its own (no other key, no click, quickly) marks the row under
    the mouse in whichever FileTable it is over, whatever has the keyboard focus."""
    TAP = 0.45

    def __init__(self):
        super().__init__(QApplication.instance())
        self.pressed_at: float | None = None
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.KeyPress:
            if e.key() == Qt.Key_Shift and not e.isAutoRepeat():
                if self.pressed_at is None:
                    self.pressed_at = time.monotonic()
            elif e.key() != Qt.Key_Shift:
                self.pressed_at = None
        elif t in (QEvent.MouseButtonPress, QEvent.Wheel):
            self.pressed_at = None
        elif t == QEvent.KeyRelease and e.key() == Qt.Key_Shift and not e.isAutoRepeat():
            at, self.pressed_at = self.pressed_at, None
            if at is not None and time.monotonic() - at < self.TAP:
                self._tap()
        return False

    def _tap(self):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit)):
            return   # typing (a capital letter is never a tap, but leave text fields alone entirely)
        if QApplication.mouseButtons() != Qt.NoButton:
            return
        w = QApplication.widgetAt(QCursor.pos())
        while w is not None and not isinstance(w, FileTable):
            w = w.parentWidget()
        if w is not None and w.isVisible():
            w.tap_hover(w.viewport().mapFromGlobal(QCursor.pos()))


class FileTable(QTableView):
    _shift_tap: _ShiftTap | None = None

    def __init__(self):
        super().__init__()
        if FileTable._shift_tap is None:
            FileTable._shift_tap = _ShiftTap()
        self.gutter = 0
        self._anchor: QPersistentModelIndex | None = None
        self._base: QItemSelection | None = None
        self._band: dict | None = None
        self._hover_row = -1
        self._hover_gutter = False
        self._rb = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self._rb.setStyleSheet(f"background: rgba(10,132,255,0.16); border: 1px solid {theme.ACCENT};")
        self._scroll = QTimer(self, interval=35)
        self._scroll.timeout.connect(self._autoscroll)
        self._last_pos = QPoint()

    # ------------------------------------------------------------ helpers
    def name_column(self) -> int:
        m = self.model()
        src = m.sourceModel() if hasattr(m, "sourceModel") else m
        cols = getattr(src, "columns", None) or []
        return cols.index("name") if "name" in cols else 0

    def in_gutter(self, pos: QPoint) -> bool:
        if not self.gutter:
            return False
        x0 = self.columnViewportPosition(self.name_column())
        return pos.x() < x0 + self.gutter and self.indexAt(pos).isValid()

    def marked_count(self) -> int:
        sm = self.selectionModel()
        return len(sm.selectedRows()) if sm is not None else 0

    def multi(self) -> bool:
        """More than one row marked (cheap: stops counting at two)."""
        sm = self.selectionModel()
        if sm is None:
            return False
        rows = set()
        for rg in sm.selection():
            for r in range(rg.top(), rg.bottom() + 1):
                rows.add(r)
                if len(rows) > 1:
                    return True
        return False

    def _row_sel(self, r0, r1) -> QItemSelection:
        m = self.model()
        r0, r1 = sorted((r0, r1))
        return QItemSelection(m.index(r0, 0), m.index(r1, m.columnCount() - 1))

    def clear_marks(self):
        """Back to a single selected row: the one under the cursor."""
        sm = self.selectionModel()
        cur = self.currentIndex()
        if cur.isValid():
            sm.select(cur, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        else:
            sm.clearSelection()
        self._anchor = None
        self.viewport().update()

    def invert_marks(self):
        m = self.model()
        if not m.rowCount():
            return
        self.selectionModel().select(self._row_sel(0, m.rowCount() - 1),
                                     QItemSelectionModel.Toggle | QItemSelectionModel.Rows)
        self._anchor = None

    def toggle_row(self, row, move_on=False):
        m = self.model()
        if not (0 <= row < m.rowCount()):
            return
        sm = self.selectionModel()
        ix = m.index(row, self.name_column())
        sm.select(ix, QItemSelectionModel.Toggle | QItemSelectionModel.Rows)
        nxt = m.index(min(row + 1, m.rowCount() - 1), self.name_column()) if move_on else ix
        sm.setCurrentIndex(nxt, QItemSelectionModel.NoUpdate)
        self.scrollTo(nxt)
        self._anchor = None
        self.viewport().update()

    def tap_hover(self, pos: QPoint):
        """Shift tapped with the mouse over a row: add it to the marks (or take it out again)."""
        if not self.viewport().rect().contains(pos):
            return
        row = self.rowAt(pos.y())
        if row < 0:
            return
        self.toggle_row(row)
        self._anchor = None

    # ------------------------------------------------------------ keyboard
    def keyPressEvent(self, e):
        k, mods = e.key(), e.modifiers()
        sm = self.selectionModel()
        if k in _NAV and not mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier) and sm is not None:
            cur = self.currentIndex()
            new = self.moveCursor(_NAV[k], mods)
            if not new.isValid():
                return super().keyPressEvent(e)
            if cur.isValid():
                new = new.siblingAtColumn(cur.column())
            if mods & Qt.ShiftModifier:
                if self._anchor is None or not self._anchor.isValid():
                    a = cur if cur.isValid() else new
                    self._anchor = QPersistentModelIndex(a)
                    self._base = QItemSelection(sm.selection())
                    if cur.isValid() and not sm.isRowSelected(cur.row(), cur.parent()) and self.marked_count() <= 1:
                        self._base = QItemSelection()   # a lone selection elsewhere: start fresh
                sel = QItemSelection(self._base)
                sel.merge(self._row_sel(self._anchor.row(), new.row()), QItemSelectionModel.Select)
                sm.select(sel, QItemSelectionModel.ClearAndSelect)
                sm.setCurrentIndex(new, QItemSelectionModel.NoUpdate)
                self.scrollTo(new)
                e.accept()
                return
            self._anchor = None
            if self.multi():
                sm.setCurrentIndex(new, QItemSelectionModel.NoUpdate)   # keep the marks, move the cursor
                self.scrollTo(new)
                self.viewport().update()
                e.accept()
                return
            return super().keyPressEvent(e)
        if k == Qt.Key_Escape and not mods and self.multi():
            self.clear_marks()
            e.accept()
            return
        if k == Qt.Key_Insert and not mods and self.currentIndex().isValid():
            self.toggle_row(self.currentIndex().row(), move_on=True)
            e.accept()
            return
        if k == Qt.Key_Space and mods & Qt.ControlModifier and self.currentIndex().isValid():
            self.toggle_row(self.currentIndex().row())
            e.accept()
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Shift:
            self._anchor = None        # the next Shift+arrow starts a new range on top of the marks
        super().keyReleaseEvent(e)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e):
        pos = e.position().toPoint()
        if e.button() == Qt.LeftButton and not e.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier):
            ix = self.indexAt(pos)
            if self.in_gutter(pos) or not ix.isValid():
                self.setFocus(Qt.MouseFocusReason)
                sm = self.selectionModel()
                self._band = dict(pos0=pos, y0=pos.y() + self.verticalOffset(), row=ix.row() if ix.isValid() else -1,
                                  moved=False, base=QItemSelection(sm.selection()),
                                  deselect=ix.isValid() and sm.isRowSelected(ix.row(), ix.parent()))
                e.accept()
                return
        self._band = None
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if self._band is not None and e.buttons() & Qt.LeftButton:
            self._last_pos = pos
            if not self._band["moved"] and (pos - self._band["pos0"]).manhattanLength() >= QApplication.startDragDistance():
                self._band["moved"] = True
            if self._band["moved"]:
                self._update_band(pos)
                edge = 24
                if pos.y() < edge or pos.y() > self.viewport().height() - edge:
                    if not self._scroll.isActive():
                        self._scroll.start()
                else:
                    self._scroll.stop()
            e.accept()
            return
        ix = self.indexAt(pos)
        row = ix.row() if ix.isValid() else -1
        g = self.in_gutter(pos)
        if row != self._hover_row or g != self._hover_gutter:
            self._hover_row, self._hover_gutter = row, g
            self.viewport().update()
        self.viewport().setCursor(Qt.PointingHandCursor if g else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._band is not None and e.button() == Qt.LeftButton:
            b, self._band = self._band, None
            self._scroll.stop()
            self._rb.hide()
            if not b["moved"]:
                if b["row"] >= 0:
                    self.toggle_row(b["row"])
                else:
                    self.selectionModel().clearSelection()     # a click into empty space clears
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def leaveEvent(self, e):
        if self._hover_row != -1:
            self._hover_row, self._hover_gutter = -1, False
            self.viewport().update()
        super().leaveEvent(e)

    def _row_at_content_y(self, y):
        n = self.model().rowCount()
        if not n:
            return -1
        vy = y - self.verticalOffset()
        r = self.rowAt(vy)
        if r >= 0:
            return r
        return n - 1 if vy > 0 else 0

    def _update_band(self, pos):
        b = self._band
        m = self.model()
        y1 = pos.y() + self.verticalOffset()
        lo, hi = sorted((b["y0"], y1))
        x0, x1 = sorted((b["pos0"].x(), pos.x()))
        voff = self.verticalOffset()
        self._rb.setGeometry(QRect(QPoint(x0, lo - voff), QPoint(max(x1, x0 + 2), hi - voff)).normalized())
        self._rb.show()
        sel = QItemSelection(b["base"])
        n = m.rowCount()
        if n:
            last = n - 1
            bottom = self.rowViewportPosition(last) + self.rowHeight(last) + voff
            if lo < bottom:
                r0, r1 = self._row_at_content_y(lo), self._row_at_content_y(min(hi, bottom - 1))
                sel.merge(self._row_sel(r0, r1),
                          QItemSelectionModel.Deselect if b["deselect"] else QItemSelectionModel.Select)
                sm = self.selectionModel()
                sm.select(sel, QItemSelectionModel.ClearAndSelect)
                end = r1 if y1 >= b["y0"] else r0
                sm.setCurrentIndex(m.index(end, self.name_column()), QItemSelectionModel.NoUpdate)
                return
        self.selectionModel().select(sel, QItemSelectionModel.ClearAndSelect)

    def _autoscroll(self):
        if self._band is None:
            self._scroll.stop()
            return
        sb = self.verticalScrollBar()
        step = 18 if self._last_pos.y() > self.viewport().height() // 2 else -18
        before = sb.value()
        sb.setValue(before + step)
        if sb.value() != before:
            self._update_band(self._last_pos)

    # ------------------------------------------------------------ cursor ring
    def paintEvent(self, e):
        self._is_multi = self.multi()
        super().paintEvent(e)
        self._paint_hidden_divider()
        cur = self.currentIndex()
        if not cur.isValid() or not self._is_multi:
            return
        sm = self.selectionModel()
        r = self.visualRect(cur.siblingAtColumn(0))
        if not r.isValid():
            return
        r.setLeft(0)
        r.setRight(self.viewport().width() - 1)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        selected = sm.isRowSelected(cur.row(), cur.parent())
        p.setPen(QPen(QColor("#ffffff" if selected else theme.ACCENT), 1.5, Qt.DashLine if selected else Qt.SolidLine))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(r).adjusted(1, 1, -1, -1), 5, 5)
        p.end()


    def _paint_hidden_divider(self):
        """With "hidden files at the bottom" on, a thin dashed line above the first dot file."""
        m = self.model()
        if not getattr(m, "hidden_last", False) or not m.rowCount():
            return
        top = max(0, self.rowAt(0))
        bottom = self.rowAt(self.viewport().height() - 1)
        bottom = m.rowCount() - 1 if bottom < 0 else bottom
        for r in range(max(1, top), bottom + 1):
            if is_hidden(m.index(r, 0).data(NODE_ROLE)) and not is_hidden(m.index(r - 1, 0).data(NODE_ROLE)):
                y = self.rowViewportPosition(r)
                p = QPainter(self.viewport())
                p.setPen(QPen(QColor(theme.TEXT3), 1, Qt.DashLine))
                p.drawLine(self.gutter + 6, y, self.viewport().width() - 6, y)
                p.end()
                return


class NameDelegate(QStyledItemDelegate):
    """Name column with the selection gutter on the left."""

    def __init__(self, table: FileTable):
        super().__init__(table)
        self.t = table

    def _content_rect(self, rect):
        return rect.adjusted(self.t.gutter, 0, 0, 0)

    def paint(self, p: QPainter, opt, index):
        self.initStyleOption(opt, index)
        icon, text = QIcon(opt.icon), opt.text
        opt.icon = QIcon()
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, p, widget)   # background, selection
        selected = bool(opt.state & QStyle.State_Selected)
        r = opt.rect
        g = self.t.gutter
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        # check circle in the gutter
        row = index.row()
        hover = row == self.t._hover_row
        if g and (hover or getattr(self.t, "_is_multi", False)):
            c = QRectF(r.left() + (g - 14) / 2 + 2, r.center().y() - 6.5, 13, 13)
            if selected:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(c)
                path = QPainterPath()
                path.moveTo(c.left() + 3.4, c.center().y() + 0.2)
                path.lineTo(c.left() + 5.6, c.center().y() + 2.4)
                path.lineTo(c.right() - 3.0, c.top() + 4.0)
                p.setPen(QPen(QColor(theme.ACCENT), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            else:
                strong = hover and self.t._hover_gutter
                p.setPen(QPen(QColor(theme.TEXT2 if strong else theme.TEXT3), 1.3))
                p.setBrush(QColor(255, 255, 255, 30) if strong else Qt.NoBrush)
                p.drawEllipse(c)
        # icon + text (faded while the item is cut and waiting to be pasted)
        if index.data(CUT_ROLE):
            p.setOpacity(0.42)
        cr = self._content_rect(r)
        x = cr.left() + 6
        if not icon.isNull():
            sz = opt.decorationSize
            icon.paint(p, QRect(x, r.center().y() - sz.height() // 2, sz.width(), sz.height()))
            x += sz.width() + 6
        p.setFont(opt.font)
        col = QColor("#ffffff") if selected else opt.palette.color(QPalette.Text)
        p.setPen(col)
        tr = QRect(x, r.top(), max(0, r.right() - x - 6), r.height())
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft, opt.fontMetrics.elidedText(text, opt.textElideMode, tr.width()))
        p.restore()

    def updateEditorGeometry(self, editor, opt, index):
        r = self._content_rect(opt.rect)
        editor.setGeometry(r.adjusted(6 + opt.decorationSize.width() + 2, 0, 0, 0))


class SelectionBar(QWidget):
    """“5 marked · 1.2 GB   All  Invert  ✕ Clear” – shown while more than one row is marked."""

    def __init__(self, table: FileTable, size_of=None):
        super().__init__()
        from .widgets import hbox, label
        self.t = table
        self.size_of = size_of
        self.setObjectName("SelBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#SelBar {{ background: rgba(10,132,255,0.14); border: 1px solid rgba(10,132,255,0.45); "
                           f"border-radius: 9px; }} QWidget#SelBar QPushButton {{ padding: 1px 7px; font-size: 12px; }}")
        self.lbl = label("", None)
        self.lbl.setStyleSheet("font-size: 12px; font-weight: 600; background: transparent; border: none;")
        self.b_all = self._btn("All", "Mark everything (Ctrl+A)", lambda: self.t.selectAll())
        self.b_inv = self._btn("Invert", "Swap marked and unmarked", self.t.invert_marks)
        self.b_clr = self._btn("Clear", "Unmark all but the row under the cursor (Esc)", self.t.clear_marks)
        from . import icons
        self.b_clr.setIcon(icons.icon("x", theme.TEXT2, 12))
        self.setLayout(hbox(self.lbl, 4, self.b_all, self.b_inv, self.b_clr, spacing=2, margins=(9, 1, 3, 1)))
        self.hide()

    def _btn(self, text, tip, fn):
        from PySide6.QtWidgets import QPushButton
        b = QPushButton(text)
        b.setProperty("variant", "ghost")
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(lambda *_: (fn(), self.t.setFocus()))
        return b

    def refresh(self, nodes=None):
        n = self.t.marked_count()
        if n <= 1:
            self.hide()
            return
        txt = f"{n} marked"
        if self.size_of is not None and nodes is not None:
            from ..core import fmt
            txt += f" · {fmt.size(sum(self.size_of(x) for x in nodes))}"
        self.lbl.setText(txt)
        self.show()
