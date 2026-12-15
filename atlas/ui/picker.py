"""A compact file / folder picker for other apps (see atlas/portal.py): "Open File", "Save As", "Select Folder".

Keyboard first like the rest of Atlas: ↑↓ move, Enter opens a folder or picks, Backspace goes up, Alt+←/→ back and
forward, Ctrl+L types a path, / filters, Ctrl+H (or .) shows hidden files, Space Quick Look, Esc cancels. The panel on
the right previews the file under the cursor."""
from __future__ import annotations

import fnmatch
import os

from PySide6.QtCore import QAbstractTableModel, QIdentityProxyModel, QItemSelectionModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QLineEdit, QListWidgetItem, QMessageBox,
                               QPushButton, QTableView, QVBoxLayout, QWidget)

from ..core import fmt, model as M
from . import icons, theme
from .nameedit import NameEdit
from .previewbox import PreviewBox
from .sidebar import ROLE_ICON, ROLE_PATH, ROLE_SUB, SideList, places
from .state import history, settings
from .widgets import hbox, icon_button, label

PATH = Qt.UserRole + 1


class Entries(QAbstractTableModel):
    """The folder's entries. Sorting and filtering happen here on plain lists (one sort with a key function), not in
    a QSortFilterProxyModel that would call back into Python for every comparison."""
    COLS = ("Name", "Size", "Modified")

    def __init__(self):
        super().__init__()
        self.rows: list[tuple] = []     # shown, in order: (name, is_dir, size, mtime, path)
        self._all: list[tuple] = []
        self.needle = ""
        self.sort_col = 0
        self.sort_order = Qt.AscendingOrder

    def load(self, rows):
        self.beginResetModel()
        self._all = list(rows)
        self.rows = self._arranged()
        self.endResetModel()

    def _arranged(self):
        rows = self._all
        if self.needle:
            n = self.needle
            rows = [r for r in rows if n in r[0].lower()]
        c = self.sort_col
        key = (lambda r: r[0].lower()) if c == 0 else (lambda r: r[2]) if c == 1 else (lambda r: r[3])
        rows = sorted(rows, key=key, reverse=self.sort_order == Qt.DescendingOrder)
        return [r for r in rows if r[1]] + [r for r in rows if not r[1]]   # folders first, whichever way

    def _relayout(self):
        """Re-sort/re-filter; selection and current row follow their entries (or go when filtered out)."""
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        keys = [(self.rows[ix.row()][4] if 0 <= ix.row() < len(self.rows) else None, ix.column()) for ix in old]
        self.rows = self._arranged()
        pos = {r[4]: i for i, r in enumerate(self.rows)}
        new = [self.index(pos[p], c) if p in pos else QModelIndex() for p, c in keys]
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

    def set_filter(self, text: str):
        text = (text or "").strip().lower()
        if text != self.needle:
            self.needle = text
            self._relayout()

    def sort(self, column, order=Qt.AscendingOrder):
        self.sort_col, self.sort_order = column, order
        self._relayout()

    def row_of(self, name: str) -> int:
        return next((i for i, r in enumerate(self.rows) if r[0] == name), -1)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        name, is_dir, size, mtime, path = self.rows[index.row()]
        c = index.column()
        if role == Qt.DisplayRole:
            return name if c == 0 else ("" if is_dir else fmt.size(size)) if c == 1 else fmt.date(mtime)
        if role == Qt.DecorationRole and c == 0:
            return icons.node_icon(is_dir, None if is_dir else fmt.category(name))
        if role == Qt.ForegroundRole:
            if c or name.startswith("."):
                return QColor(theme.TEXT2)
        if role == PATH:
            return path
        if role == Qt.UserRole + 2:
            return is_dir
        return None


class Proxy(QIdentityProxyModel):
    """Pass-through kept for its API; Entries sorts and filters itself."""

    def setFilterFixedString(self, text: str):
        self.sourceModel().set_filter(text)

    def sort(self, column, order=Qt.AscendingOrder):
        self.sourceModel().sort(column, order)


class Picker(QWidget):
    """mode: "open" (files), "folder", "save" (one file name), "save_files" (a folder to save several files into).
    Emits `finished(paths, filter_index)` with the chosen paths, or an empty list when cancelled."""

    finished = Signal(list, int)

    def __init__(self, mode="open", title="", multiple=False, accept_label="", filters=None, current_filter=0,
                 folder=None, name="", parent=None):
        super().__init__(parent, Qt.Window)
        self.mode = mode
        self.multiple = multiple
        self.filters = filters or []          # [(name, [glob, …])]
        self._done = False
        self.show_hidden = settings().value("picker/hidden", False, type=bool)
        self.back: list[str] = []
        self.fwd: list[str] = []
        self.path = ""
        default_title = {"open": "Open File" + ("s" if multiple else ""), "folder": "Select Folder",
                         "save": "Save As", "save_files": "Save Files Into Folder"}[mode]
        self.setWindowTitle(title or default_title)
        self.setObjectName("Picker")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#Picker {{ background: {theme.BG}; }}")

        # header: up / back / forward, the path, hidden files
        self.b_back = icon_button("left", "Back (Alt+←)", self.go_back)
        self.b_fwd = icon_button("right", "Forward (Alt+→)", self.go_forward)
        self.b_up = icon_button("up", "Parent folder (Backspace)", self.go_up)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Type a path …")
        self.path_edit.returnPressed.connect(self._path_entered)
        self.b_hidden = icon_button("eye", "Show hidden files (Ctrl+H)", self.toggle_hidden, checkable=True)
        self.b_hidden.setChecked(self.show_hidden)
        self.title_lbl = label(self.windowTitle(), "Title")
        self.title_lbl.setStyleSheet("font-size: 17px; font-weight: 700;")

        # left: places and recent folders
        self.side = SideList()
        self.side.setFixedWidth(210)
        self.side.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._fill_side()
        self.side.itemClicked.connect(lambda it: self.go(it.data(ROLE_PATH)))

        # the list
        self.model = Entries()
        self.proxy = Proxy()
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection if multiple else
                                    QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setTabKeyNavigation(False)
        h = self.table.horizontalHeader()
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.resizeSection(1, 90)
        h.resizeSection(2, 185)
        self.table.doubleClicked.connect(lambda ix: self.activate(ix))
        self.table.selectionModel().selectionChanged.connect(self._sel_changed)
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._update_preview())
        self.table.installEventFilter(self)

        # right: preview of the file under the cursor
        self.pv_name = label("", "Muted")
        self.pv_name.setStyleSheet("font-weight: 700;")
        self.pv_name.setWordWrap(True)
        self.pv_meta = label("", "Faint", wrap=True)
        self.pv_box = PreviewBox(250)
        self.preview_panel = QWidget()
        self.preview_panel.setFixedWidth(260)
        pl = QVBoxLayout(self.preview_panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        for w in (self.pv_name, self.pv_meta, self.pv_box):
            pl.addWidget(w)
        pl.addWidget(label("Space: Quick Look", "Faint"))
        pl.addStretch(1)
        self.quicklook = None

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter  ( / )")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter_changed)
        self.filter_edit.installEventFilter(self)
        self.count_lbl = label("", "Faint")

        # footer
        # Save As: name with the extension in grey; its menu holds the app's file types (merged with the filters)
        self.name_edit = NameEdit()
        self.name_edit.filters = [(fname, [p[1:] for p in pats if p.startswith("*.") and "*" not in p[2:]])
                                  for fname, pats in self.filters]
        self.name_edit.filterChosen = lambda i: self.filter_box.setCurrentIndex(i)
        self.name_edit.setText(name)
        self.name_edit.setPlaceholderText("File name")
        self.name_edit.returnPressed.connect(self.accept)
        self.name_edit.textChanged.connect(lambda _: self._update_accept())
        self.filter_box = QComboBox()
        for fname, pats in self.filters:
            self.filter_box.addItem(f"{fname}  ({', '.join(pats[:4])}{' …' if len(pats) > 4 else ''})" if pats else fname)
        if self.filters:
            self.filter_box.setCurrentIndex(max(0, min(current_filter, len(self.filters) - 1)))
        self.filter_box.currentIndexChanged.connect(lambda _: self.reload())
        self.filter_box.setVisible(bool(self.filters) and mode == "open")
        self.b_cancel = QPushButton("Cancel")
        self.b_cancel.clicked.connect(self.cancel)
        self.accept_text = accept_label.replace("_", "") if accept_label else \
            {"open": "Open", "folder": "Select Folder", "save": "Save", "save_files": "Save Here"}[mode]
        self.b_ok = QPushButton(self.accept_text)
        self.b_ok.setProperty("variant", "primary")
        self.b_ok.setDefault(True)
        self.b_ok.clicked.connect(self.accept)
        for b in (self.b_cancel, self.b_ok):
            b.setMinimumWidth(110)
            b.setCursor(Qt.PointingHandCursor)
        self.hint = label(self._hint_text(), "Faint")

        top = hbox(self.b_back, self.b_fwd, self.b_up, self.path_edit, self.b_hidden, spacing=4)
        top.setStretchFactor(self.path_edit, 1)
        right = QVBoxLayout()
        right.setSpacing(6)
        fl = hbox(self.filter_edit, self.count_lbl, spacing=10)
        fl.setStretchFactor(self.filter_edit, 1)
        right.addLayout(fl)
        right.addWidget(self.table, 1)
        body = hbox(self.side, spacing=10)
        body.addLayout(right, 1)
        body.addWidget(self.preview_panel)
        foot = hbox(spacing=8)
        if mode == "save":
            foot.addWidget(label("Name", "Muted"))
            foot.addWidget(self.name_edit, 1)
        else:
            self.name_edit.hide()
            foot.addWidget(self.hint, 1)
        foot.addWidget(self.filter_box)
        foot.addWidget(self.b_cancel)
        foot.addWidget(self.b_ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        lay.addWidget(self.title_lbl)
        lay.addLayout(top)
        lay.addLayout(body, 1)
        if mode == "save":
            lay.addWidget(self.hint)
        lay.addLayout(foot)

        for seq, fn in (("Ctrl+L", self._focus_path), ("Ctrl+H", self.toggle_hidden), ("Alt+Left", self.go_back),
                        ("Alt+Right", self.go_forward), ("Alt+Up", self.go_up), ("Ctrl+F", self._focus_filter),
                        ("Escape", self.cancel)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(fn)

        start = folder if folder and os.path.isdir(folder) else settings().value("picker/last_dir", "")
        if not start or not os.path.isdir(start):
            start = os.path.expanduser("~")
        self.go(start, push=False)
        self._size_to_screen()
        (self.name_edit if mode == "save" else self.table).setFocus()
        if mode == "save":
            i = self.filter_box.currentIndex()
            exts = self.name_edit.filters[i][1] if 0 <= i < len(self.name_edit.filters) else []
            if not self.name_edit.ext() and exts:       # the app's chosen type gives the extension
                self.name_edit.set_ext(exts[0])
            self.name_edit.select_stem()

    # ------------------------------------------------------------ layout
    def _size_to_screen(self):
        scr = QGuiApplication.primaryScreen()
        g = scr.availableGeometry() if scr else None
        w = min(1320, int(g.width() * 0.62)) if g else 1000
        h = min(640, int(g.height() * 0.66)) if g else 620
        # a fixed size makes tiling compositors (Hyprland) float the picker instead of filling the screen
        self.setFixedSize(max(700, w), max(460, h))
        self.preview_panel.setVisible(self.width() >= 1000)      # too cramped below that
        if g:
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

    def _fill_side(self):
        self.side.clear()
        h = os.path.expanduser("~")
        shown = set()
        for title, path, ic, _hint in places():
            if not os.path.isdir(path):
                continue
            it = QListWidgetItem(title)
            it.setData(ROLE_PATH, path)
            it.setData(ROLE_ICON, ic)
            self.side.addItem(it)
            shown.add(path)
        rec = history().top(6, exclude=shown | {"/", h})
        if rec:
            sep = QListWidgetItem("")
            sep.setFlags(Qt.NoItemFlags)
            sep.setSizeHint(sep.sizeHint())
            self.side.addItem(sep)
        for p in rec:
            it = QListWidgetItem(os.path.basename(p.rstrip("/")) or p)
            it.setData(ROLE_PATH, p)
            it.setData(ROLE_ICON, "clock")
            it.setData(ROLE_SUB, fmt.home_short(os.path.dirname(p)))
            it.setToolTip(p)
            self.side.addItem(it)

    def _hint_text(self):
        if self.mode in ("folder", "save_files"):
            return "Enter opens a folder · the button picks the marked folder, or this one if none is marked"
        if self.mode == "save":
            return "Enter in the name field saves · type a folder path to go there"
        return "Enter opens a folder or picks the file" + (" · Shift/Ctrl+click or Shift+↑↓ to pick several"
                                                           if self.multiple else "")

    # ------------------------------------------------------------ navigation
    def go(self, path, push=True):
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            return
        if push and self.path and path != self.path:
            self.back.append(self.path)
            self.fwd.clear()
        prev = self.path
        self.path = path
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.proxy.setFilterFixedString("")
        self.reload(select=os.path.basename(prev) if prev and os.path.dirname(prev) == path else None)

    def reload(self, select=None):
        pats = self._patterns()
        rows = []
        try:
            entries = list(os.scandir(self.path))
        except OSError as e:
            entries = []
            self.count_lbl.setText(f"Can't read this folder: {e.strerror}")
        for e in entries:
            if not self.show_hidden and e.name.startswith("."):
                continue
            try:
                is_dir = e.is_dir()
                st = e.stat(follow_symlinks=True)
            except OSError:
                continue
            if not is_dir:
                if self.mode in ("folder", "save_files"):
                    continue
                if pats and not any(fnmatch.fnmatch(e.name.lower(), p.lower()) for p in pats):
                    continue
            rows.append((e.name, is_dir, st.st_size, st.st_mtime, e.path))
        self.model.load(rows)
        self.path_edit.setText(fmt.home_short(self.path) if self.path != "/" else "/")
        self.b_back.setEnabled(bool(self.back))
        self.b_fwd.setEnabled(bool(self.fwd))
        self.b_up.setEnabled(self.path != "/")
        self._update_count()
        self.table.clearSelection()
        target = None
        if select:
            r = self.model.row_of(select)
            target = self.proxy.index(r, 0) if r >= 0 else None
        if target is not None:
            self.table.setCurrentIndex(target)
            self.table.scrollTo(target)
        elif self.proxy.rowCount():
            # cursor on the first row; in folder mode nothing is marked, so the button means "this folder"
            first = self.proxy.index(0, 0)
            if self.mode in ("folder", "save_files", "save"):
                # nothing marked: the button means "this folder" (or, saving, keeps the suggested name)
                self.table.selectionModel().setCurrentIndex(first, QItemSelectionModel.NoUpdate)
            else:
                self.table.setCurrentIndex(first)
            self.table.scrollToTop()
        self._update_accept()

    def _patterns(self):
        if not self.filters or self.mode not in ("open", "save"):
            return []
        i = self.filter_box.currentIndex()
        return self.filters[i][1] if 0 <= i < len(self.filters) else []

    def go_up(self):
        parent = os.path.dirname(self.path.rstrip("/")) or "/"
        if parent != self.path:
            self.go(parent)

    def go_back(self):
        if self.back:
            self.fwd.append(self.path)
            p = self.back.pop()
            self.go(p, push=False)

    def go_forward(self):
        if self.fwd:
            self.back.append(self.path)
            self.go(self.fwd.pop(), push=False)

    def toggle_hidden(self):
        self.show_hidden = not self.show_hidden
        self.b_hidden.setChecked(self.show_hidden)
        settings().setValue("picker/hidden", self.show_hidden)
        self.reload()

    def _path_entered(self):
        t = os.path.expanduser(self.path_edit.text().strip())
        if not t:
            return
        p = t if os.path.isabs(t) else os.path.join(self.path, t)
        if os.path.isdir(p):
            self.go(p)
            self.table.setFocus()
        elif os.path.isfile(p) and self.mode == "open":
            self._finish([p])
        elif self.mode == "save" and os.path.isdir(os.path.dirname(p)):
            self.go(os.path.dirname(p))
            self.name_edit.setText(os.path.basename(p))
            self.accept()
        else:
            self.path_edit.selectAll()

    def _focus_path(self):
        self.path_edit.setFocus()
        self.path_edit.setText(self.path if self.path.endswith("/") else self.path + "/")
        self.path_edit.end(False)

    def _focus_filter(self):
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def _filter_changed(self, t):
        self.proxy.setFilterFixedString(t)
        self._update_count()
        if self.proxy.rowCount() and self.mode == "open":
            self.table.setCurrentIndex(self.proxy.index(0, 0))

    def _update_count(self):
        n = self.proxy.rowCount()
        self.count_lbl.setText(f"{n} item{'s' if n != 1 else ''}")

    # ------------------------------------------------------------ choosing
    def _selected(self):
        rows = self.table.selectionModel().selectedRows(0)
        return [(ix.data(PATH), ix.data(Qt.UserRole + 2)) for ix in rows]

    def _sel_changed(self, *_):
        sel = self._selected()
        if self.mode == "save" and len(sel) == 1 and not sel[0][1]:
            self.name_edit.setText(os.path.basename(sel[0][0]))
        self._update_accept()

    def _update_preview(self):
        ix = self.table.currentIndex()
        if not ix.isValid():
            self.pv_name.setText("")
            self.pv_meta.setText("")
            self.pv_box.clear()
            return
        ix = ix.siblingAtColumn(0)
        path, is_dir = ix.data(PATH), ix.data(Qt.UserRole + 2)
        name = os.path.basename(path)
        self.pv_name.setText(name)
        try:
            st = os.stat(path)
        except OSError:
            self.pv_meta.setText("")
            self.pv_box.clear()
            return
        self.pv_meta.setText(f"Folder · modified {fmt.date(st.st_mtime)}" if is_dir else
                             f"{fmt.size(st.st_size)} · modified {fmt.date(st.st_mtime)}")
        if self.quicklook is not None and self.quicklook.isVisible():
            self.quicklook.show_node(self._node(path))
        if is_dir:
            self.pv_box.clear()
        else:
            self.pv_box.show_file(path, name, st.st_size)

    # ------------------------------------------------------------ Quick Look (Space) – it uses the picker as its
    # main window, so the picker answers the few things it asks of one
    def quick_look(self):
        ix = self.table.currentIndex()
        if self.quicklook is not None and self.quicklook.isVisible():
            self.quicklook.close()
            return
        if not ix.isValid():
            return
        from .dialogs import QuickLook
        if self.quicklook is None:
            self.quicklook = QuickLook(self)
        self.quicklook.show_node(self._node(ix.siblingAtColumn(0).data(PATH)))
        self.quicklook.show()
        self.quicklook.raise_()
        self.quicklook.activateWindow()

    @staticmethod
    def _node(path):
        return M.stat_node(path, M.Node(os.path.dirname(path), None, M.Node.DIR))

    def archive_of(self, path):
        return None

    def real_path(self, path, max_size=0):
        return path

    def move_selection(self, delta):
        n = self.proxy.rowCount()
        if n:
            r = max(0, min(n - 1, self.table.currentIndex().row() + delta))
            self.table.setCurrentIndex(self.proxy.index(r, 0))      # the preview and Quick Look follow

    def open_paths(self, paths):
        """Enter in Quick Look: what Enter does in the list (pick the file, or open the folder)."""
        self.quicklook.close()
        self.activate()

    def activate_file(self, path):
        self.open_paths([path])

    def _update_accept(self):
        sel = self._selected()
        if self.mode in ("folder", "save_files"):
            dirs = [p for p, d in sel if d]
            what = os.path.basename(dirs[0]) if len(dirs) == 1 else (f"{len(dirs)} folders" if dirs else
                                                                    (os.path.basename(self.path) or "/"))
            self.b_ok.setText(f"{self.accept_text}  “{what}”" if len(what) < 28 else self.accept_text)
            self.b_ok.setEnabled(True)
        elif self.mode == "save":
            self.b_ok.setEnabled(bool(self.name_edit.text().strip()))
        else:
            files = [p for p, d in sel if not d]
            self.b_ok.setText(self.accept_text if len(files) <= 1 else f"{self.accept_text} {len(files)} Files")
            self.b_ok.setEnabled(bool(sel))

    def activate(self, ix=None):
        """Enter / double-click: open a folder, or pick a file."""
        ix = ix if ix is not None else self.table.currentIndex()
        if not ix.isValid():
            self.accept()
            return
        ix = ix.siblingAtColumn(0)
        path, is_dir = ix.data(PATH), ix.data(Qt.UserRole + 2)
        if is_dir:
            self.go(path)
        elif self.mode == "open":
            sel = [p for p, d in self._selected() if not d]
            self._finish(sel if self.multiple and path in sel else [path])
        elif self.mode == "save":
            self.name_edit.setText(os.path.basename(path))
            self.accept()

    def accept(self):
        if self.mode in ("folder", "save_files"):
            dirs = [p for p, d in self._selected() if d]
            self._finish((dirs if self.multiple else dirs[:1]) if dirs else [self.path])
        elif self.mode == "save":
            name = self.name_edit.text().strip()
            if not name:
                return
            target = os.path.join(self.path, os.path.expanduser(name))
            if os.path.isdir(target):
                self.go(target)
                self.name_edit.clear()
                return
            if not os.path.isdir(os.path.dirname(target)):
                QMessageBox.warning(self, "Folder not found", f"“{os.path.dirname(target)}” doesn't exist.")
                return
            if os.path.exists(target):
                r = QMessageBox.question(self, "Replace file?",
                                         f"“{os.path.basename(target)}” already exists here. Replace it?",
                                         QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
                if r != QMessageBox.Yes:
                    return
            self._finish([target])
        else:
            sel = self._selected()
            files = [p for p, d in sel if not d]
            if not files:
                dirs = [p for p, d in sel if d]
                if dirs:
                    self.go(dirs[0])
                return
            self._finish(files if self.multiple else files[:1])

    def cancel(self):
        self._finish([])

    def _finish(self, paths):
        if self._done:
            return
        self._done = True
        if paths:
            folder = paths[0] if self.mode in ("folder", "save_files") else os.path.dirname(paths[0])
            settings().setValue("picker/last_dir", folder if self.mode != "folder" else os.path.dirname(folder))
            if os.path.isdir(folder):
                history().record(folder)
        self.finished.emit(paths, self.filter_box.currentIndex() if self.filters else -1)
        self.close()

    def closeEvent(self, e):
        if not self._done:
            self._done = True
            self.finished.emit([], -1)
        super().closeEvent(e)

    # ------------------------------------------------------------ keys in the list
    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if e.type() != QEvent.KeyPress:
            return False
        k, mods, t = e.key(), e.modifiers(), e.text()
        if obj is self.table:
            if k == Qt.Key_Space and not mods:
                self.quick_look()
                return True
            if k in (Qt.Key_Up, Qt.Key_Down) and not mods and \
                    not self.table.selectionModel().hasSelection():
                cur = self.table.currentIndex()
                if cur.isValid():          # nothing marked yet: the first key marks the row under the cursor
                    self.table.selectionModel().select(cur, QItemSelectionModel.ClearAndSelect |
                                                       QItemSelectionModel.Rows)
                    return True
            if k in (Qt.Key_Return, Qt.Key_Enter) and not mods & Qt.ControlModifier:
                self.activate()
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self.accept()        # Ctrl+Enter: pick even if the cursor is on a folder
                return True
            if k == Qt.Key_Backspace or (k == Qt.Key_Left and not mods):
                self.go_up()
                return True
            if k == Qt.Key_Right and not mods:
                ix = self.table.currentIndex()
                if ix.isValid() and ix.siblingAtColumn(0).data(Qt.UserRole + 2):
                    self.go(ix.siblingAtColumn(0).data(PATH))
                return True
            if t == "/":
                self._focus_filter()
                return True
            if t == "." and not mods & Qt.ControlModifier:
                self.toggle_hidden()
                return True
            if t == "~":
                self.go(os.path.expanduser("~"))
                return True
        elif obj is self.filter_edit:
            if k in (Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter):
                self.table.setFocus()
                if k != Qt.Key_Down and self.proxy.rowCount() == 1:
                    self.activate(self.proxy.index(0, 0))
                return True
        return False
