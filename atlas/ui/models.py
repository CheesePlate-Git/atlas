"""Table models and delegates for node lists."""
from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from ..core import changes, fmt
from ..core.model import Node
from . import icons, theme

SORT_ROLE = Qt.UserRole
NODE_ROLE = Qt.UserRole + 1

COLUMNS = {
    "name": "Name",
    "size": "Allocated",
    "share": "Share",
    "change": "Change",
    "kind": "Kind",
    "files": "Files",
    "mtime": "Modified",
    "used": "Last Used",
    "location": "Location",
}


def display_name(n: Node) -> str:
    return os.path.basename(n.name.rstrip(os.sep)) or n.name if n.parent is None else n.name


class NodeTableModel(QAbstractTableModel):
    renameRequested = Signal(object, str)

    def __init__(self, columns, pile=None, editable=False):
        super().__init__()
        self.columns = columns
        self.rows: list[Node] = []
        self.pile = pile
        self.editable = editable
        self.ref_size = 1
        self.ref_node = None  # if set, shares are relative to this node's (possibly growing) size
        self._paths: dict[int, str] = {}
        self._mono = QFont(theme.FONT)
        self._strike = QFont(theme.FONT)
        self._strike.setStrikeOut(True)

    def set_rows(self, rows, ref_size=None):
        self.beginResetModel()
        self.rows = list(rows)
        self._paths = {}
        self.ref_size = ref_size or max(1, sum(r.size for r in self.rows))
        self.endResetModel()

    def ref_total(self) -> int:
        if self.ref_node is not None:
            return max(1, self.ref_node.size)
        return max(1, self.ref_size)

    def path_of(self, n: Node) -> str:
        p = self._paths.get(id(n))
        if p is None:
            p = n.path()
            self._paths[id(n)] = p
        return p

    def refresh(self):
        self._paths = {}
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1))

    def remove_nodes(self, nodes):
        ids = {id(n) for n in nodes}
        keep = [r for r in self.rows if id(r) not in ids]
        if len(keep) != len(self.rows):
            self.set_rows(keep, self.ref_size)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[self.columns[section]]
        return None

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.editable and self.columns[index.column()] == "name":
            f |= Qt.ItemIsEditable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        n = self.rows[index.row()]
        col = self.columns[index.column()]
        if role == NODE_ROLE:
            return n
        if role == Qt.DisplayRole:
            if col == "name":
                return display_name(n)
            if col == "size":
                return fmt.size(n.size)
            if col == "share":
                return fmt.pct(min(1.0, n.size / self.ref_total()))
            if col == "change":
                if changes.is_new(n):
                    return "New"
                d = changes.delta(n)
                return fmt.signed_size(d) if d else ""
            if col == "kind":
                return fmt.kind_label(n.name, n.is_dir, n.is_link)
            if col == "files":
                return fmt.num(n.nfiles) if n.is_dir else ""
            if col == "mtime":
                return fmt.date(n.mtime)
            if col == "used":
                return fmt.ago(n.last_used)
            if col == "location":
                return fmt.home_short(os.path.dirname(self.path_of(n)))
        elif role == Qt.EditRole and col == "name":
            return display_name(n)
        elif role == SORT_ROLE:
            if col == "name":
                return (0 if n.is_dir else 1, display_name(n).lower())
            if col in ("size", "share"):
                return n.size
            if col == "change":
                d = changes.delta(n)
                return -1 << 62 if d is None else d
            if col == "kind":
                return fmt.kind_label(n.name, n.is_dir).lower()
            if col == "files":
                return n.nfiles
            if col == "mtime":
                return n.mtime
            if col == "used":
                return n.last_used
            if col == "location":
                return self.path_of(n).lower()
        elif role == Qt.DecorationRole and col == "name":
            if n.denied:
                return icons.icon("lock", theme.TEXT3, 16)
            return icons.node_icon(n.is_dir, None if n.is_dir else fmt.category(n.name))
        elif role == Qt.ForegroundRole:
            if self.pile is not None and self.pile.contains(self.path_of(n)):
                return QColor("#ff8a82")
            if col == "change":
                d = changes.delta(n)
                if changes.is_new(n):
                    return QColor("#ff7a5c")
                return QColor("#ffb340") if (d or 0) > 0 else QColor("#3fc8e4") if (d or 0) < 0 else QColor(theme.TEXT3)
            if col != "name":
                return QColor(theme.TEXT2)
            if n.denied or (n.parent is not None and n.name.startswith(".")):
                return QColor(theme.TEXT2)
        elif role == Qt.FontRole and col == "name":
            if self.pile is not None and self.pile.contains(self.path_of(n)):
                return self._strike
        elif role == Qt.ToolTipRole:
            if col in ("name", "location"):
                tip = self.path_of(n)
                if n.denied:
                    tip += "\nNo access – contents could not be read"
                if self.pile is not None and self.pile.contains(tip.split("\n")[0]):
                    tip += "\nOn the discard pile"
                return tip
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or self.columns[index.column()] != "name":
            return False
        value = str(value).strip()
        n = self.rows[index.row()]
        if not value or value == n.name or "/" in value:
            return False
        self.renameRequested.emit(n, value)
        return True


class NodeProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.setSortRole(SORT_ROLE)
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterKeyColumn(0)

    def lessThan(self, a, b):
        va = a.data(SORT_ROLE)
        vb = b.data(SORT_ROLE)
        try:
            return va < vb
        except TypeError:
            return str(va) < str(vb)


class ShareDelegate(QStyledItemDelegate):
    """Percentage with a small bar."""

    def paint(self, p: QPainter, opt, index):
        self.initStyleOption(opt, index)
        selected = bool(opt.state & QStyle.State_Selected)
        style = opt.widget.style() if opt.widget else None
        text = opt.text
        opt.text = ""
        if style:
            style.drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        model = index.model()
        n = index.data(NODE_ROLE)
        src = model.sourceModel() if hasattr(model, "sourceModel") else model
        frac = min(1.0, n.size / src.ref_total()) if n is not None else 0
        r = opt.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        bw = 54
        bar = QRectF(r.left() + 8, r.center().y() - 2.5, bw, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 60 if selected else 22))
        p.drawRoundedRect(bar, 2.5, 2.5)
        fill = QRectF(bar.left(), bar.top(), max(2.0, bw * min(1.0, frac)), bar.height())
        p.setBrush(QColor("#ffffff") if selected else QColor(theme.ACCENT))
        p.drawRoundedRect(fill, 2.5, 2.5)
        p.setPen(QColor("#ffffff") if selected else QColor(theme.TEXT2))
        p.drawText(r.adjusted(bw + 16, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()


def make_table(model, proxy=None, stretch_col=0, widths=None) -> QTableView:
    t = QTableView()
    t.setModel(proxy or model)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection)
    t.setEditTriggers(QAbstractItemView.EditKeyPressed)
    t.setWordWrap(False)
    t.setTextElideMode(Qt.ElideMiddle)
    t.setSortingEnabled(proxy is not None)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(30)
    t.verticalHeader().setMinimumSectionSize(24)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setIconSize(t.iconSize().__class__(16, 16))
    t.setFocusPolicy(Qt.StrongFocus)
    t.setMouseTracking(True)
    t.setTabKeyNavigation(False)
    h = t.horizontalHeader()
    h.setHighlightSections(False)
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    h.setSectionResizeMode(QHeaderView.Interactive)
    h.setStretchLastSection(False)
    h.setMinimumSectionSize(50)
    cols = model.columns
    widths = widths or {}
    defaults = {"size": 100, "share": 120, "change": 110, "kind": 150, "files": 90, "mtime": 160, "used": 130, "location": 260}
    for i, c in enumerate(cols):
        if i == stretch_col:
            h.setSectionResizeMode(i, QHeaderView.Stretch)
        else:
            h.resizeSection(i, widths.get(c, defaults.get(c, 120)))
    if "share" in cols:
        t.setItemDelegateForColumn(cols.index("share"), ShareDelegate(t))
    return t


def selected_nodes(view: QTableView) -> list[Node]:
    sm = view.selectionModel()
    if sm is None:
        return []
    rows = sm.selectedRows()
    if not rows and view.currentIndex().isValid():
        rows = [view.currentIndex()]
    rows = sorted(rows, key=lambda i: i.row())
    out = []
    for ix in rows:
        n = ix.data(NODE_ROLE)
        if n is not None:
            out.append(n)
    return out


def remember_sort(table: QTableView, settings, key: str, default_col: str = "size",
                  default_order=Qt.DescendingOrder):
    """Sort a node table by the column the user picked last time, and remember every new choice.

    The column is stored by name, so it survives column changes. Set `table.sort_auto = True` around
    programmatic sorts that should not be remembered."""
    src = table.model().sourceModel() if isinstance(table.model(), QSortFilterProxyModel) else table.model()
    cols = src.columns
    name = settings.value(f"sort/{key}/col", default_col)
    if name not in cols:
        name = default_col
    try:
        desc = int(settings.value(f"sort/{key}/desc", 1 if default_order == Qt.DescendingOrder else 0))
    except (TypeError, ValueError):
        desc = 1
    table.sort_auto = False
    table.sortByColumn(cols.index(name), Qt.DescendingOrder if desc else Qt.AscendingOrder)

    def save(section, order):
        if getattr(table, "sort_auto", False) or not (0 <= section < len(cols)):
            return
        settings.setValue(f"sort/{key}/col", cols[section])
        settings.setValue(f"sort/{key}/desc", 1 if order == Qt.DescendingOrder else 0)
    table.horizontalHeader().sortIndicatorChanged.connect(save)
    table.restore_sort = lambda: table.sortByColumn(
        cols.index(settings.value(f"sort/{key}/col", default_col) if settings.value(f"sort/{key}/col", default_col)
                   in cols else default_col),
        Qt.DescendingOrder if int(settings.value(f"sort/{key}/desc", 1)) else Qt.AscendingOrder)

