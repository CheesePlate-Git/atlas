"""Second pane for the dual view (F3): a plain, fast folder list next to the explorer.

It reads folders directly (no scan needed). F5 copies and F6 moves the selection to the other side,
Tab switches sides. Folder sizes are taken from a scan when one covers the folder."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..core import fmt, model as M
from . import icons, theme
from .models import NODE_ROLE, NodeProxy, NodeTableModel, make_table, remember_sort, selected_nodes
from .widgets import FilterEdit, hbox, icon_button, label, vbox


class _Focus(QObject):
    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane

    def eventFilter(self, obj, e):
        if e.type() == QEvent.FocusIn:
            self.pane.main.set_active_side("right" if obj is self.pane.table else "left")
        return False


class SidePane(QWidget):
    navigated = Signal(str)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.path: str | None = None
        self.node: M.Node | None = None
        self.back: list[str] = []
        self.setMinimumWidth(260)

        self.head = QFrame()
        self.head.setObjectName("PaneHead")
        self.icon = QLabel()
        self.icon.setPixmap(icons.pixmap("folder", theme.TEXT2, 16, 1.8))
        self.icon.setFixedSize(18, 18)
        self.title = label("—", None)
        self.title.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sub = label("", "Faint")
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_up = icon_button("up", "Parent folder (Backspace)", self.go_up)
        self.btn_swap = icon_button("sort", "Same folder as the other side", self.match_other)
        self.btn_close = icon_button("x", "Close dual view (F3)", lambda: self.main.toggle_dual(False))
        texts = vbox(self.title, self.sub, spacing=0)
        hl = hbox(self.icon, spacing=8, margins=(16, 12, 10, 10))
        hl.addLayout(texts, 1)
        for b in (self.btn_up, self.btn_swap, self.btn_close):
            hl.addWidget(b)
        self.head.setLayout(hl)

        self.model = NodeTableModel(["name", "size", "mtime"], main.pile, editable=True)
        self.model.renameRequested.connect(self._rename)
        self.proxy = NodeProxy()
        self.proxy.hidden_last = main.settings.value("hidden_last", False, type=bool)
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        remember_sort(self.table, main.settings, "pane", default_col="name", default_order=Qt.AscendingOrder)
        self.table.activated.connect(self._activate)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.selectionModel().selectionChanged.connect(self._sel_changed)
        self.table.setStyleSheet("QTableView { margin-left: 6px; margin-right: 6px; }")
        self._focus = _Focus(self)
        self.table.installEventFilter(self._focus)

        self.filter = FilterEdit("Filter   /", self.table)
        self.filter.textChanged.connect(lambda t: self.proxy.setFilterFixedString(t))
        self.count = label("", "Faint")
        from .filetable import SelectionBar
        self.sel_bar = SelectionBar(self.table, lambda n: n.size)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.head)
        lay.addLayout(hbox(self.filter, 1, self.sel_bar, self.count, margins=(14, 2, 14, 4)))
        lay.addWidget(self.table, 1)
        self.set_active(False)

    # ------------------------------------------------------------ look
    def set_active(self, on: bool):
        col = theme.ACCENT if on else theme.BORDER
        self.head.setStyleSheet(f"QFrame#PaneHead {{ border-top: 2px solid {col}; border-left: 1px solid {theme.BORDER}; }}")
        self.setStyleSheet(f"SidePane {{ border-left: 1px solid {theme.BORDER}; }}")

    # ------------------------------------------------------------ data
    def load(self, path: str, select: str | None = None, push=True):
        path = os.path.abspath(os.path.expanduser(path))
        while not os.path.isdir(path) and path not in ("/", ""):
            path = os.path.dirname(path)
        if push and self.path and self.path != path:
            self.back.append(self.path)
            self.back = self.back[-50:]
        keep = select or (self._current_name() if path == self.path else None)
        self.path = path
        root = M.Node(path, None, M.Node.DIR)
        kids = []
        show_hidden = self.main.explorer.show_hidden
        try:
            entries = list(os.scandir(path))
        except OSError as e:
            entries = []
            self.main.toast(f"Cannot read {path}: {e.strerror}", "error")
        for e in entries:
            if not show_hidden and e.name.startswith("."):
                continue
            try:
                n = M.stat_node(e.path, root)
            except OSError:
                continue
            if n.is_dir:
                known = self._known(e.path)
                if known is not None:
                    n.size, n.lsize, n.nfiles, n.ndirs = known.size, known.lsize, known.nfiles, known.ndirs
                else:
                    n.size = 0
            kids.append(n)
        root.children = kids
        root.size = sum(k.size for k in kids)
        self.node = root
        self.model.set_rows(kids, ref_size=max(1, root.size))
        name = os.path.basename(path) or "/"
        self.title.setText(self.main.place_label_path(path) if path in (os.path.expanduser("~"), "/") else name)
        self.sub.setText(fmt.home_short(path))
        self.count.setText(f"{len(kids)} items")
        self.main.settings.setValue("pane_path", path)
        if keep:
            self.select_name(os.path.basename(keep))
        elif self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))
        self.sel_bar.refresh()
        self.navigated.emit(path)

    def _known(self, path):
        for w in self.main.workspaces.values():
            if w.root is not None and not w.archive and (path + "/").startswith(w.path.rstrip("/") + "/"):
                n = w.root.find(path)
                if n is not None:
                    return n
        return None

    def reload(self):
        if self.path:
            self.load(self.path, push=False)

    def _current_name(self):
        ix = self.table.currentIndex()
        n = ix.data(NODE_ROLE) if ix.isValid() else None
        return n.name if n is not None else None

    def select_name(self, name):
        for r in range(self.proxy.rowCount()):
            ix = self.proxy.index(r, 0)
            n = ix.data(NODE_ROLE)
            if n is not None and n.name == name:
                self.table.setCurrentIndex(ix)
                self.table.scrollTo(ix)
                return True
        return False

    def selected_nodes(self):
        return selected_nodes(self.table)

    # ------------------------------------------------------------ navigation
    def _activate(self, ix):
        n = ix.data(NODE_ROLE)
        if n is None:
            return
        if n.is_dir:
            self.load(n.path())
        else:
            self.main.activate_file(n.path())

    def enter(self):
        ix = self.table.currentIndex()
        if ix.isValid():
            self._activate(ix)

    def go_up(self):
        if self.path and self.path != "/":
            self.load(os.path.dirname(self.path), select=self.path)

    def go_back(self):
        if self.back:
            self.load(self.back.pop(), push=False)

    def match_other(self):
        n = self.main.explorer.node
        if n is not None and os.path.isdir(n.path()):
            self.load(n.path())

    def _rename(self, node, new_name):
        self.main.rename_node(node, new_name)
        self.reload()

    def _menu(self, pos):
        g = self.table.viewport().mapToGlobal(pos)
        self.main.set_active_side("right")
        nodes = self.selected_nodes()
        if nodes and self.table.indexAt(pos).isValid():
            self.main.context_menu(nodes, g)

    def _sel_changed(self, *_):
        nodes = self.selected_nodes()
        self.sel_bar.refresh(nodes)
        if nodes and self.main.active_side == "right":
            self.main.inspect(nodes[0], len(nodes))

    def handle_key(self, key, mods, text) -> bool:
        if key in (Qt.Key_Return, Qt.Key_Enter) or text == "l" or (key == Qt.Key_Right and not mods):
            self.enter()
            return True
        if key == Qt.Key_Backspace or text == "h" or (key == Qt.Key_Left and not mods):
            self.go_up()
            return True
        if key == Qt.Key_Left and mods & Qt.AltModifier:
            self.go_back()
            return True
        if text == "/":
            self.filter.setFocus()
            return True
        return False
