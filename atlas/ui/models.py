"""Table models and delegates for node lists."""
from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from ..core import fmt
from ..core.model import Node
from . import icons, theme

SORT_ROLE = Qt.UserRole
NODE_ROLE = Qt.UserRole + 1
CUT_ROLE = Qt.UserRole + 2   # True while the item is cut (Ctrl+X) and waiting to be pasted

COLUMNS = {
    "name": "Name",
    "size": "Allocated",
    "share": "Share",
    "git": "Git",
    "kind": "Kind",
    "files": "Files",
    "mtime": "Modified",
    "used": "Last Used",
    "location": "Location",
}


_faded: dict[int, QIcon] = {}


def faded(icon: QIcon) -> QIcon:
    key = icon.cacheKey()
    f = _faded.get(key)
    if f is None:
        pm = icon.pixmap(16, 16)
        out = QPixmap(pm.size())
        out.setDevicePixelRatio(pm.devicePixelRatio())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setOpacity(0.4)
        p.drawPixmap(0, 0, pm)
        p.end()
        f = _faded[key] = QIcon(out)
    return f


def display_name(n: Node) -> str:
    return os.path.basename(n.name.rstrip(os.sep)) or n.name if n.parent is None else n.name


GIT_COLORS = {"M": "#ffb340", "A": "#30d158", "U": "#30d158", "D": "#ff453a", "R": "#64d2ff", "C": "#ff453a",
              "•": "#c69a52"}
GIT_NAMES = {"M": "Modified", "A": "Added (staged)", "U": "Untracked – new, not in Git yet", "D": "Deleted",
             "R": "Renamed", "C": "Conflict", "•": "Contains changes"}


class NodeTableModel(QAbstractTableModel):
    renameRequested = Signal(object, str)
    cut: set[str] = set()   # shared by every list: paths cut with Ctrl+X (drawn greyed out until pasted)

    def __init__(self, columns, pile=None, editable=False):
        super().__init__()
        self.columns = columns
        self.rows: list[Node] = []
        self.pile = pile
        self.editable = editable
        self.ref_size = 1
        self.ref_node = None  # if set, shares are relative to this node's (possibly growing) size
        self.git = None       # gitstatus.Status for the folder shown, if it is inside a repository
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
        if role == CUT_ROLE:
            return bool(self.cut) and self.path_of(n) in self.cut
        if role == Qt.DisplayRole:
            if col == "name":
                return display_name(n)
            if col == "size":
                return fmt.size(n.size)
            if col == "share":
                return fmt.pct(min(1.0, n.size / self.ref_total()))
            if col == "git":
                return self._git(n)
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
            if col == "git":
                return {"C": 0, "M": 1, "A": 2, "R": 3, "D": 4, "U": 5, "•": 6}.get(self._git(n), 9)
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
            ic = icons.node_icon(n.is_dir, None if n.is_dir else fmt.category(n.name))
            if self.cut and self.path_of(n) in self.cut:
                return faded(ic)   # cut and waiting to be pasted
            return ic
        elif role == Qt.ForegroundRole:
            if self.cut and self.path_of(n) in self.cut:
                return QColor(theme.TEXT3)
            if self.pile is not None and self.pile.contains(self.path_of(n)):
                return QColor("#ff8a82")
            if col == "git":
                return QColor(GIT_COLORS.get(self._git(n), theme.TEXT3))
            if col != "name":
                return QColor(theme.TEXT2)
            if n.denied or (n.parent is not None and n.name.startswith(".")):
                return QColor(theme.TEXT2)
        elif role == Qt.FontRole and col == "name":
            if self.pile is not None and self.pile.contains(self.path_of(n)):
                return self._strike
        elif role == Qt.TextAlignmentRole and col == "git":
            return int(Qt.AlignCenter)
        elif role == Qt.ToolTipRole and col == "git":
            return GIT_NAMES.get(self._git(n), "")
        elif role == Qt.ToolTipRole:
            if col in ("name", "location"):
                tip = self.path_of(n)
                if n.denied:
                    tip += "\nNo access – contents could not be read"
                if self.pile is not None and self.pile.contains(tip.split("\n")[0]):
                    tip += "\nOn the discard pile"
                return tip
        return None

    def _git(self, n) -> str:
        g = self.git
        if g is None:
            return ""
        p = self.path_of(n)
        code = g.files.get(p)
        if code:
            return code
        return "•" if n.is_dir and p in g.dirs else ""

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or self.columns[index.column()] != "name":
            return False
        value = str(value).strip()
        n = self.rows[index.row()]
        if not value or value == n.name or "/" in value:
            return False
        self.renameRequested.emit(n, value)
        return True


def is_hidden(n: Node) -> bool:
    return n.parent is not None and n.name.startswith(".")


class NodeProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.setSortRole(SORT_ROLE)
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterKeyColumn(0)
        self.hidden_last = False   # dot files and folders below everything else, whatever the sort

    def set_hidden_last(self, on: bool):
        if on != self.hidden_last:
            self.hidden_last = on
            self.invalidate()

    def lessThan(self, a, b):
        if self.hidden_last:
            ha, hb = is_hidden(a.data(NODE_ROLE)), is_hidden(b.data(NODE_ROLE))
            if ha != hb:
                # Qt flips the result for descending order, so flip it here too to stay at the bottom
                return hb if self.sortOrder() == Qt.AscendingOrder else ha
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
    from .filetable import FileTable
    t = FileTable()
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
    defaults = {"git": 44, "size": 100, "share": 120, "kind": 150, "files": 90, "mtime": 160, "used": 130, "location": 260}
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

