"""File list table with comfortable keyboard multi-selection.

* Shift+↑/↓ marks, releasing Shift keeps the marks: the arrows then only move the cursor (a ring around the
  row) and Shift+arrows marks the next range on top. Insert marks the row under the cursor and moves on,
  Ctrl+Space toggles it, Esc clears back to the row under the cursor.
* Tapping Shift on its own marks a row too (tap again to unmark): the row under the mouse when the mouse was
  moved over the list last, otherwise the row under the cursor. A marked row stays marked when you move on
  with the arrows, even if it's the only one.
* The mouse drags files: pressing on one of several marked rows drags all of them.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QItemSelection, QItemSelectionModel, QPersistentModelIndex, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QApplication, QLineEdit, QPlainTextEdit, QTableView, QTextEdit, QWidget

from . import theme
from .models import NODE_ROLE, is_hidden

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
    the mouse in whichever FileTable it is over (if the mouse was moved there last), else the cursor row."""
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
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return   # typing (a capital letter is never a tap, but leave text fields alone entirely)
        if QApplication.mouseButtons() != Qt.NoButton:
            return
        w = QApplication.widgetAt(QCursor.pos())
        while w is not None and not isinstance(w, FileTable):
            w = w.parentWidget()
        if w is not None and w.isVisible() and w._mouse_recent:
            w.tap_hover(w.viewport().mapFromGlobal(QCursor.pos()))
        elif isinstance(fw, FileTable) and fw.isVisible():
            fw.tap_current()


class FileTable(QTableView):
    _shift_tap: _ShiftTap | None = None

    def __init__(self):
        super().__init__()
        if FileTable._shift_tap is None:
            FileTable._shift_tap = _ShiftTap()
        self._anchor: QPersistentModelIndex | None = None
        self._base: QItemSelection | None = None
        self._pending: QPersistentModelIndex | None = None
        self._pinned = False         # marks stay when the cursor moves on, even a single one
        self._mouse_recent = False   # the mouse moved over the list after the last key press here

    # ------------------------------------------------------------ helpers
    def name_column(self) -> int:
        m = self.model()
        src = m.sourceModel() if hasattr(m, "sourceModel") else m
        cols = getattr(src, "columns", None) or []
        return cols.index("name") if "name" in cols else 0

    def marked_count(self) -> int:
        sm = self.selectionModel()
        return len(sm.selectedRows()) if sm is not None else 0

    def marking(self) -> bool:
        """Rows are marked (several, or one marked on purpose): arrows move only the cursor, Esc clears."""
        if self.multi():
            return True
        if self._pinned and self.marked_count() == 0:
            self._pinned = False
        return self._pinned

    def setModel(self, model):
        super().setModel(model)
        if model is not None:
            model.modelReset.connect(self._unpin)

    def _unpin(self):
        self._pinned = False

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
        self._pinned = False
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
        self._pinned = True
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

    def tap_current(self):
        """Shift tapped with the keyboard: mark the row under the cursor so it stays marked when moving on."""
        cur = self.currentIndex()
        if not cur.isValid():
            return
        if self.selectionModel().isRowSelected(cur.row(), cur.parent()) and not self.marking():
            self._pinned = True          # the lone selected row becomes a mark
            self.selectionModel().selectionChanged.emit(QItemSelection(), QItemSelection())   # selection bar
            self.viewport().update()
        else:
            self.toggle_row(cur.row())
        self._anchor = None

    # ------------------------------------------------------------ keyboard
    def keyPressEvent(self, e):
        k, mods = e.key(), e.modifiers()
        self._mouse_recent = False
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
            if self.marking():
                sm.setCurrentIndex(new, QItemSelectionModel.NoUpdate)   # keep the marks, move the cursor
                self.scrollTo(new)
                self.viewport().update()
                e.accept()
                return
            return super().keyPressEvent(e)
        if k == Qt.Key_Escape and not mods and self.marking():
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
        ix = self.indexAt(pos)
        self._pending = None
        if e.button() == Qt.LeftButton and not e.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier) \
                and ix.isValid():
            sm = self.selectionModel()
            if sm.isRowSelected(ix.row(), ix.parent()) and self.multi():
                # pressing on one of several marked rows: keep them all so they can be dragged together;
                # a click without dragging selects just this row on release
                self._pending = QPersistentModelIndex(ix)
                sm.setCurrentIndex(ix, QItemSelectionModel.NoUpdate)
                self.setFocus(Qt.MouseFocusReason)
                e.accept()
                return
            self._pinned = False   # a plain click on a name selects just that row again
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            e.accept()   # the mouse drags files (see dnd.FileDragSource), it doesn't sweep a selection
            return
        self._mouse_recent = True
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        p, self._pending = self._pending, None
        if p is not None and p.isValid() and e.button() == Qt.LeftButton:
            ix = self.model().index(p.row(), p.column())
            if self.indexAt(e.position().toPoint()) == ix:
                self.selectionModel().select(ix, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
                self._pinned = False
                self.viewport().update()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def leaveEvent(self, e):
        self._mouse_recent = False
        super().leaveEvent(e)

    # ------------------------------------------------------------ cursor ring
    def set_drop_row(self, ix):
        """While dragging: the folder row a drop would go into (None = none)."""
        new = QPersistentModelIndex(ix) if ix is not None and ix.isValid() else None
        if new != getattr(self, "_drop_row", None):
            self._drop_row = new
            self.viewport().update()

    def _paint_drop_row(self):
        ix = getattr(self, "_drop_row", None)
        if ix is None or not ix.isValid():
            return
        r = self.visualRect(self.model().index(ix.row(), 0))
        if not r.isValid():
            return
        r.setLeft(0)
        r.setRight(self.viewport().width() - 1)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.setBrush(QColor(10, 132, 255, 45))
        p.drawRoundedRect(QRectF(r).adjusted(1, 1, -1, -1), 5, 5)
        p.end()

    def paintEvent(self, e):
        self._is_multi = self.marking()
        super().paintEvent(e)
        self._paint_hidden_divider()
        self._paint_drop_row()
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
                p.drawLine(6, y, self.viewport().width() - 6, y)
                p.end()
                return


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
        if n == 0 or not self.t.marking():
            self.hide()
            return
        txt = f"{n} marked"
        if self.size_of is not None and nodes is not None:
            from ..core import fmt
            txt += f" · {fmt.size(sum(self.size_of(x) for x in nodes))}"
        self.lbl.setText(txt)
        self.show()
