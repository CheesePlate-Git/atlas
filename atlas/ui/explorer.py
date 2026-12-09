"""The main explorer page: header, treemap and the file table."""
from __future__ import annotations

import html
import os

from PySide6.QtCore import QItemSelectionModel, QSize, Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (QBoxLayout, QSizePolicy, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
                               QFrame, QLineEdit)

from ..core import archives, codegraph, fmt
from ..core.model import Node
from . import icons, theme
from .codegraph_view import CodeGraphWidget
from .models import NODE_ROLE, NodeProxy, NodeTableModel, make_table, remember_sort, selected_nodes
from .treemap import TreemapWidget
from .widgets import FilterEdit, Spinner, StatBlock, button, hbox, label, run_task, vbox


class PathEdit(QLineEdit):
    """The path bar in edit mode: Enter goes there, Esc (or clicking elsewhere) leaves it."""

    def __init__(self, done):
        super().__init__()
        self.done = done
        self.setObjectName("PathEdit")
        self.setStyleSheet(f"QLineEdit#PathEdit {{ background: {theme.CARD}; border: 1px solid {theme.ACCENT}; "
                           f"border-radius: 6px; padding: 1px 6px; font-size: 12px; }}")

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.done(self.text().strip())
            return
        if e.key() == Qt.Key_Escape:
            self.done(None)
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.isVisible() and e.reason() != Qt.PopupFocusReason:   # not for its own context menu
            self.done(None)


class Breadcrumb(QWidget):
    """The path above the list: click a part to go there; click the free space next to it (or double-click,
    or Ctrl+Shift+L) to type a path – it starts selected, so Ctrl+C copies it. Right-click: copy path."""

    def __init__(self, on_click, on_path=None):
        super().__init__()
        self.on_click = on_click
        self.on_path = on_path
        self.path = ""
        self.crumbs = QWidget()
        self.lay = QHBoxLayout(self.crumbs)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(1)
        self.edit = PathEdit(self._edit_done)
        self.edit.hide()
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.crumbs, 1)
        outer.addWidget(self.edit, 1)
        self.crumbs.setCursor(Qt.IBeamCursor)
        self.crumbs.setToolTip("Click next to the path to type one · right-click to copy it")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.on_path is not None:
            self.start_edit()
            return
        super().mousePressEvent(e)

    def start_edit(self):
        if not self.path or self.on_path is None:
            return
        self.edit.setText(self.path)
        self.crumbs.hide()
        self.edit.show()
        self.edit.setFocus(Qt.ShortcutFocusReason)
        self.edit.selectAll()

    def _edit_done(self, text):
        self.edit.hide()
        self.crumbs.show()
        if text and self.on_path is not None:
            self.on_path(text)
        elif text is None:
            w = self.window()
            if hasattr(w, "restore_key_focus"):
                w.restore_key_focus(force=True)

    def copy_path(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(self.path)
        w = self.window()
        if hasattr(w, "toast"):
            w.toast(f"Copied {fmt.home_short(self.path)}", "ok", ms=1600)

    def _menu(self, pos):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addAction(icons.icon("copy"), "Copy Path", self.copy_path)
        if self.on_path is not None:
            m.addAction(icons.icon("doc"), "Edit Path …\tCtrl+Shift+L", self.start_edit)
        m.exec(self.mapToGlobal(pos))

    def set_node(self, node: Node, root_label: str):
        self.path = node.path()
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        chain = [node] + list(node.ancestors())
        chain.reverse()
        keep = 4 if self.width() > 420 or self.width() == 0 else 2
        if len(chain) > keep + 2:
            chain = chain[:1] + [None] + chain[-keep:]
        for i, n in enumerate(chain):
            if i:
                sep = QLabel()
                sep.setPixmap(icons.pixmap("right", theme.TEXT3, 11))
                self.lay.addWidget(sep)
            if n is None:
                self.lay.addWidget(label("…", "Faint"))
                continue
            text = root_label if n.parent is None else n.name
            b = QPushButton(text if len(text) <= 22 else text[:20] + "…")
            b.setToolTip(text)
            b.setProperty("variant", "crumbLast" if n is node else "crumb")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, nn=n: self.on_click(nn))
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, bb=b: self._menu(bb.mapTo(self, pos)))
            self.lay.addWidget(b)
        self.lay.addStretch(1)


class ExplorerPage(QWidget):
    title = "Overview"
    uses_inspector = True

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.node: Node | None = None
        self.back_stack: list[Node] = []
        self.fwd_stack: list[Node] = []
        self._deep: Node | None = None
        self._suppress = False
        self.show_hidden = main.settings.value("show_hidden", True, type=bool)

        # header -------------------------------------------------------------
        self.title_lbl = label("—", "Title")
        self.crumbs = Breadcrumb(lambda n: self.show_node(n), lambda p: self.main.open_typed_path(p))
        self.last_scan = StatBlock("Last Scan", "—")
        self.last_scan.val.setStyleSheet("font-weight: 600;")
        self.st_scanned = StatBlock("Scanned")
        self.st_files = StatBlock("Files")
        self.st_dirs = StatBlock("Folders")
        self.st_warn = StatBlock("Warnings")
        for s in (self.last_scan, self.st_scanned, self.st_files, self.st_dirs, self.st_warn):
            s.cap.setAlignment(Qt.AlignRight)
            s.val.setAlignment(Qt.AlignRight)
        header = QWidget()
        hl = QVBoxLayout(header)
        hl.setContentsMargins(22, 14, 22, 12)
        hl.setSpacing(6)
        self.btn_eject = button("Eject", "eject", tip="Unmount this drive", on_click=self._eject)
        self.btn_eject.hide()
        # shown while something is on the discard pile: deletes all of it (after asking)
        self.btn_pile = button("Delete Pile", "x", "danger", on_click=self._delete_pile)
        self.btn_pile.hide()
        hl.addLayout(hbox(self.title_lbl, 10, self.btn_eject, None, self.btn_pile, 18, self.last_scan))
        self.stats_box = QWidget()
        self.stats_box.setLayout(hbox(self.st_scanned, 26, self.st_files, 26, self.st_dirs, 26, self.st_warn, spacing=0))
        self.row2 = QBoxLayout(QBoxLayout.LeftToRight)
        self.row2.setSpacing(6)
        self.git_lbl = QPushButton()
        self.git_lbl.setObjectName("GitChip")
        self.git_lbl.setCursor(Qt.PointingHandCursor)
        self.git_lbl.setFocusPolicy(Qt.NoFocus)
        self.git_lbl.setStyleSheet(f"QPushButton#GitChip {{ background: {theme.CARD}; border: 1px solid {theme.BORDER2}; "
                                   f"border-radius: 9px; padding: 1px 9px; color: {theme.TEXT2}; font-size: 12px; }}"
                                   f"QPushButton#GitChip:hover {{ border-color: {theme.ACCENT}; color: {theme.TEXT}; "
                                   f"background: {theme.CARD2}; }}")
        self.git_lbl.clicked.connect(lambda: self.main.open_git())
        self.git_lbl.hide()
        self.row2.addWidget(self.crumbs, 1)
        self.row2.addWidget(self.git_lbl)
        self.row2.addWidget(self.stats_box)
        hl.addLayout(self.row2)

        main.pile.changed.connect(self._pile_changed)
        self._pile_changed()

        # treemap -----------------------------------------------------------
        self.treemap = TreemapWidget()
        self.treemap.show_hidden = self.show_hidden
        self.treemap.nodeClicked.connect(self._treemap_click)
        self.treemap.nodeActivated.connect(self._treemap_activate)
        self.treemap.backRequested.connect(self.go_back)
        self.treemap.contextRequested.connect(lambda n, pos: self.main.context_menu([n], pos))

        # table ------------------------------------------------------------
        self.model = NodeTableModel(["name", "git", "size", "share", "kind", "files", "mtime"], main.pile, editable=True)
        self.model.renameRequested.connect(self.main.rename_node)
        self.proxy = NodeProxy()
        self.proxy.hidden_last = main.settings.value("hidden_last", False, type=bool)
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        remember_sort(self.table, main.settings, "explorer")
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.table.activated.connect(self._activate_index)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)

        self.filter = FilterEdit("Filter current contents   /", self.table)
        self.filter.setToolTip("Words match names – from two letters on also in all subfolders.\n"
                               "ext:lua,py   type:image   >100M  <4K   today  7d  2w  >1y   dir:  file:\n"
                               "?text  searches inside the files below this folder")
        self.filter.textChanged.connect(self._apply_filter)
        self._deep_timer = QTimer(self, singleShot=True, interval=150, timeout=self._deep_matches)
        self._deep_gen = 0
        self._deep_task = None
        self.filter.setMinimumWidth(110)
        self.filter.setMaximumWidth(260)
        self.filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.count_lbl = label("", "Faint")
        list_head = QWidget()
        self.contents_lbl = label("Current Contents", "Muted")
        self.count_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.count_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.count_lbl.setMinimumWidth(60)
        from .filetable import SelectionBar
        self.sel_bar = SelectionBar(self.table, lambda n: n.size)
        list_head.setLayout(hbox(self.contents_lbl, 6, self.filter, 1, self.sel_bar, self.count_lbl,
                                 margins=(18, 6, 18, 4)))
        list_panel = QWidget()
        list_panel.setLayout(vbox(list_head, self.table, spacing=0))
        self.table.setStyleSheet("QTableView { margin-left: 10px; margin-right: 10px; }")

        # code graph beside the treemap (shown where a code graph was built)
        self.graph = CodeGraphWidget()
        self.graph.hide()
        self.graph.fileActivated.connect(self._graph_goto)
        self.graph.fillToggled.connect(self.toggle_graph_fill)
        self.graph_filled = False
        self._graph_task = None
        self.top = QSplitter(Qt.Horizontal)
        self.top.addWidget(self.treemap)
        self.top.addWidget(self.graph)
        self.top.setChildrenCollapsible(False)
        self.top.setSizes([600, 400])
        self.list_panel = list_panel

        self.split = QSplitter(Qt.Vertical)
        self.split.addWidget(self.top)
        self.split.addWidget(list_panel)
        self.split.setStretchFactor(0, 5)
        self.split.setStretchFactor(1, 4)
        self.split.setChildrenCollapsible(False)
        self.split.setSizes([420, 340])

        # warning bar --------------------------------------------------------
        self.warn_bar = QFrame()
        self.warn_bar.setObjectName("StatusBar")
        self.warn_icon = QLabel()
        self.warn_icon.setPixmap(icons.pixmap("warning", theme.WARN, 14, 2))
        self.warn_text = label("", "Muted")
        self.warn_btn = QPushButton("Details")
        self.warn_btn.setProperty("variant", "ghost")
        self.warn_btn.setFocusPolicy(Qt.NoFocus)
        self.warn_btn.setStyleSheet(f"color: {theme.ACCENT};")
        self.warn_btn.clicked.connect(self._show_warnings)
        self.warn_bar.setLayout(hbox(self.warn_icon, self.warn_text, None, self.warn_btn, margins=(18, 5, 12, 5)))
        self.warn_bar.hide()

        # scan bar (shown while the current location is still being scanned)
        self.scan_bar = QFrame()
        self.scan_bar.setObjectName("ScanBar")
        self.scan_bar.setStyleSheet(f"QFrame#ScanBar {{ background: rgba(10,132,255,0.10); "
                                    f"border-top: 1px solid rgba(10,132,255,0.30); border-bottom: 1px solid rgba(10,132,255,0.30); }}")
        self.scan_spin = Spinner()
        self.scan_text = label("", None)
        self.scan_text.setStyleSheet("font-weight: 600;")
        self.scan_sub = label("", "Faint")
        self.scan_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.scan_cancel = button("Cancel", "stop", "danger", "Esc", on_click=lambda: self.main.cancel_scan())
        info = vbox(self.scan_text, self.scan_sub, spacing=1)
        bar = hbox(self.scan_spin, spacing=10, margins=(22, 6, 18, 6))
        bar.addLayout(info, 1)
        bar.addWidget(self.scan_cancel)
        self.scan_bar.setLayout(bar)
        self.scan_bar.hide()

        # archive bar: shown while browsing inside a zip/tar/…
        self.arc_bar = QFrame()
        self.arc_bar.setObjectName("ArcBar")
        self.arc_bar.setStyleSheet("QFrame#ArcBar { background: rgba(191,90,242,0.08); "
                                   "border-top: 1px solid rgba(191,90,242,0.28); "
                                   "border-bottom: 1px solid rgba(191,90,242,0.28); }")
        self.arc_icon = QLabel()
        self.arc_icon.setPixmap(icons.pixmap("archive", "#d39cf7", 16, 1.8))
        self.arc_text = label("", None)
        self.arc_text.setTextFormat(Qt.RichText)
        self.arc_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.arc_extract = button("Extract Here", "download", "primary", "Ctrl E",
                                  on_click=lambda: self.main.extract_here([self.main.ws.path]))
        self.arc_replace = button("Extract & Replace", "pile", tip="Extract into a folder named like the archive, "
                                  "then put the archive on the discard pile (Ctrl+Shift+E)",
                                  on_click=lambda: self.main.extract_replace([self.main.ws.path]))
        self.arc_sel = button("Extract Selected", "download",
                              on_click=lambda: self.main.extract_here(
                                  [self.model.path_of(n) for n in self.selected_nodes()]))
        self.arc_close = button("Close", "x", tip="Back to the folder (Backspace at the top)",
                                on_click=lambda: self.main.leave_archive())
        self.arc_bar.setLayout(hbox(self.arc_icon, self.arc_text, 1, self.arc_sel, self.arc_extract, self.arc_replace,
                                    self.arc_close, spacing=8, margins=(22, 6, 18, 6)))
        self.arc_bar.layout().setStretchFactor(self.arc_text, 1)
        self.arc_bar.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(header)
        lay.addWidget(self.arc_bar)
        lay.addWidget(self.scan_bar)
        lay.addWidget(self.split, 1)
        lay.addWidget(self.warn_bar)

    # ------------------------------------------------------------ responsive layout
    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        # narrow: stats go below the breadcrumb, fewer columns, shorter labels
        self.row2.setDirection(QBoxLayout.TopToBottom if w < 720 else QBoxLayout.LeftToRight)
        self.stats_box.layout().setAlignment(Qt.AlignLeft if w < 720 else Qt.AlignRight)
        self.contents_lbl.setVisible(w >= 560)
        cols = self.model.columns
        hide = set()
        if w < 900:
            hide.add("files")
        if w < 780:
            hide.add("kind")
        if w < 640:
            hide.add("mtime")
        if w < 480:
            hide.add("share")
        if self.model.git is None or not self.main.settings.value("git/column", True, type=bool):
            hide.add("git")
        for i, c in enumerate(cols):
            self.table.setColumnHidden(i, c in hide)

    # ------------------------------------------------------------ discard pile
    def _pile_changed(self):
        pile = self.main.pile
        n = len(pile)
        self.btn_pile.setVisible(n > 0)
        if n:
            self.btn_pile.setText(f"Delete Pile · {n} · {fmt.size(pile.total)}")
            self.btn_pile.setToolTip(f"Permanently delete the {n} item{'s' if n != 1 else ''} on the discard pile "
                                     f"(no confirmation). Open the pile with 7 to review it.")

    def _delete_pile(self):
        self.main.pile.prune()          # drop entries that are already gone
        paths = list(self.main.pile.items)
        if paths:
            self.main.delete_paths(paths, confirm=False)   # the pile is the confirmation

    # ------------------------------------------------------------ page api
    def on_show(self):
        pass

    def paths_removed(self, paths):
        pass

    def main_view(self):
        return self.table

    def focus_main(self):
        self.table.setFocus()
        if not self.table.currentIndex().isValid() and self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))

    def focus_filter(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def selected_nodes(self) -> list[Node]:
        nodes = selected_nodes(self.table)
        if self._deep is not None and len(nodes) <= 1:
            return [self._deep]
        return nodes

    def update_stats(self):
        tree = self.main.tree
        info = self.main.scan_info
        ws = self.main.ws
        if tree is None:
            return
        self.st_scanned.set(fmt.size(tree.size))
        self.st_files.set(fmt.num(tree.nfiles))
        self.st_dirs.set(fmt.num(tree.ndirs))
        self.st_warn.set(fmt.num(info.nwarnings if info else 0))
        if ws is not None and ws.task is not None:
            self.last_scan.cap.setText("Status")
            self.last_scan.set("Scanning …")
        elif ws is not None and ws.refresh_task is not None:
            self.last_scan.cap.setText("Updating …")
            self.last_scan.set(fmt.date(info.finished_at) if info else "—")
            self.last_scan.setToolTip("Showing the saved scan while the location is rescanned in the background")
        elif ws is not None and not ws.complete:
            self.last_scan.cap.setText("Status")
            self.last_scan.set("Cancelled – partial")
        else:
            self.last_scan.cap.setText("Last Scan")
            self.last_scan.set(fmt.date(info.finished_at) if info else "—")
            self.last_scan.setToolTip("")
        drive = self.main.drive_for_path(tree.name)
        self.btn_eject.setVisible(drive is not None)
        if drive is not None:
            self.btn_eject.setToolTip(f"Unmount {drive.title}" + (" and power it off" if drive.removable else ""))

    def live_refresh(self):
        """Re-read the (growing) tree without disturbing the selection."""
        node = self.node
        if node is None:
            return
        self.update_stats()
        rows = [c for c in node.children if self.show_hidden or not c.name.startswith(".")]
        if len(rows) != len(self.model.all_rows()):
            sel = selected_nodes(self.table)
            self._suppress = True
            self.model.set_rows(rows, ref_size=max(1, node.size))
            if sel:
                self.select_node(sel[0])
            elif self.proxy.rowCount():
                self.table.setCurrentIndex(self.proxy.index(0, 0))
            self._suppress = False
        else:
            self.model.ref_size = max(1, node.size)
            self.model.refresh()
            self.proxy.invalidate()
        self.treemap.invalidate()
        self._update_count()

    def swap_tree(self, root: Node):
        """A background rescan finished: show the fresh tree in the same place, as if nothing happened."""
        def remap(n):
            if n is None:
                return None
            m = n if n.root() is root else root.find(n.path())
            return m
        path = self.node.path() if self.node is not None else root.name
        node = root.find(path)
        while node is None and path not in ("/", ""):
            path = os.path.dirname(path)
            node = root.find(path)
        node = node or root
        sel = [remap(n) for n in self.selected_nodes()]
        sel = [n for n in sel if n is not None and n.parent is node]
        cur_ix = self.table.currentIndex()
        cur = remap(cur_ix.data(NODE_ROLE)) if cur_ix.isValid() else None
        vs = self.table.verticalScrollBar().value()
        ftxt = self.filter.text()
        back = [m for m in (remap(n) for n in self.back_stack) if m is not None]
        fwd = [m for m in (remap(n) for n in self.fwd_stack) if m is not None]
        self._suppress = True
        try:
            self.node = None
            self.show_node(node, push_history=False)
            if ftxt:
                self.filter.blockSignals(True)
                self.filter.setText(ftxt)
                self.filter.blockSignals(False)
                self.proxy.setFilterFixedString(ftxt)
                self.model.set_deep([])
                self._deep_timer.start()
            sm = self.table.selectionModel()
            sm.clearSelection()
            for n in sel:
                for r in range(self.proxy.rowCount()):
                    ix = self.proxy.index(r, 0)
                    if ix.data(NODE_ROLE) is n:
                        sm.select(ix, QItemSelectionModel.Select | QItemSelectionModel.Rows)
                        if n is cur or cur is None:
                            sm.setCurrentIndex(ix, QItemSelectionModel.NoUpdate)
                        break
            self.table.verticalScrollBar().setValue(vs)
        finally:
            self._suppress = False
        self.back_stack, self.fwd_stack = back, fwd
        self.update_stats()
        self._update_count()
        nodes = selected_nodes(self.table)
        self.treemap.set_selected(nodes[0] if nodes else None)
        self.main.inspect(nodes[0] if nodes else self.node, max(1, len(nodes)))
        self.main.update_nav_buttons()

    def set_git(self, st):
        """Git status for the folder shown (None = not in a repository)."""
        self.model.git = st
        if st is None:
            self.git_lbl.hide()
        else:
            ab = (f" ↑{st.ahead}" if st.ahead else "") + (f" ↓{st.behind}" if st.behind else "")
            ch = f" · {st.changed} changed" if st.changed else " · clean"
            self.git_lbl.setText(f"⎇ {st.branch or 'detached'}{ab}{ch}")
            self.git_lbl.setToolTip(f"Git repository: {fmt.home_short(st.root)} – click for the Git panel (Ctrl+G)\n"
                                    "Git column: M modified · A added · U untracked · D deleted · R renamed · "
                                    "C conflict · • folder contains changes")
            self.git_lbl.show()
        self.model.refresh()
        self.resizeEvent(QResizeEvent(self.size(), self.size()))

    def update_archive_bar(self):
        ws = self.main.ws
        on = ws is not None and ws.archive and ws.root is not None
        self.arc_bar.setVisible(on)
        if not on:
            return
        root = ws.root
        try:
            packed = os.path.getsize(ws.path)
        except OSError:
            packed = 0
        ratio = f" · packed {fmt.size(packed)}" if packed else ""
        self.arc_text.setText(f"<b>{html.escape(os.path.basename(ws.path))}</b> "
                              f"<span style='color:#a1a1aa'>· {fmt.num(root.nfiles)} files · {fmt.size(root.size)}"
                              f"{ratio} · read-only</span>")
        self.arc_text.setToolTip("Enter opens a file (from a temporary copy) · Ctrl+C then Ctrl+V in a folder, "
                                 "or drag, copies items out · Ctrl+E extracts · Ctrl+Shift+E extracts and discards "
                                 "the archive · Backspace at the top leaves")
        self.arc_sel.setVisible(self.width() > 980)
        self.arc_replace.setVisible(self.width() > 760)
        self.arc_extract.setText(f"Extract Here → {archives.stem(os.path.basename(ws.path))}/"
                                 if self.width() > 1100 else "Extract Here")

    def show_scan_bar(self, text, sub=""):
        if text is None:
            self.scan_bar.hide()
            self.scan_spin.stop()
            return
        self.scan_text.setText(text)
        self.scan_sub.setText(self.scan_sub.fontMetrics().elidedText(sub, Qt.ElideMiddle, max(100, self.width() - 360)))
        self.scan_spin.start()
        self.scan_bar.show()

    def on_tree_changed(self):
        tree = self.main.tree
        info = self.main.scan_info
        if tree is None:
            return
        node = self.node if self.node is not None and self.node.root() is tree else tree
        self.update_stats()
        if info and info.nwarnings:
            self.warn_text.setText(f"{fmt.num(info.nwarnings)} locations are protected (no permission) "
                                   f"and were skipped.")
            self.warn_bar.show()
        else:
            self.warn_bar.hide()
        self.show_node(node, push_history=False, keep_selection=True)

    # ------------------------------------------------------------ navigation
    def show_node(self, node: Node, select: Node | None = None, push_history=True, keep_selection=False):
        if node is None:
            return
        if not node.is_dir:
            select = node
            node = node.parent
        prev_sel = self.selected_nodes() if keep_selection else []
        if push_history and self.node is not None and node is not self.node:
            self.back_stack.append(self.node)
            self.back_stack = self.back_stack[-100:]
            self.fwd_stack.clear()
        changed = node is not self.node
        self.node = node
        self._deep = None
        if changed:
            self.filter.blockSignals(True)
            self.filter.clear()
            self.filter.blockSignals(False)
            self.proxy.setFilterFixedString("")
            self.model.set_deep([])
            self._deep_gen += 1
        rows = [c for c in node.children if self.show_hidden or not c.name.startswith(".")]
        self.model.set_rows(rows, ref_size=max(1, node.size))
        self.model.ref_node = node
        self.treemap.set_node(node)
        self.title_lbl.setText(self.main.place_label(node) if node.parent is None else node.name)
        self.crumbs.set_node(node, self.main.place_label(node.root()))
        self._update_count()
        target = select or (prev_sel[0] if prev_sel and prev_sel[0].parent is node else None)
        if target is not None:
            self.select_node(target)
        elif self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))
            self.table.scrollToTop()
        else:
            self.main.inspect(node)
        self.update_archive_bar()
        self.main.request_git(node)
        self.main.note_visit(node)
        self.main.update_nav_buttons()

    def reload(self):
        if self.node is not None:
            self.show_node(self.node, push_history=False, keep_selection=True)

    def select_node(self, node: Node):
        for r in range(self.proxy.rowCount()):
            ix = self.proxy.index(r, 0)
            if ix.data(NODE_ROLE) is node:
                self.table.setCurrentIndex(ix)
                self.table.selectionModel().select(ix, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
                self.table.scrollTo(ix)
                return True
        return False

    def go_up(self):
        if self.node is not None and self.node.parent is not None:
            self.show_node(self.node.parent, select=self.node)
            return True
        ws = self.main.ws
        if ws is not None and ws.archive:
            self.main.leave_archive()
            return True
        self.main.toast("Top of the scan reached – pick another location in the sidebar.", "info")
        return False

    def go_back(self):
        while self.back_stack:
            n = self.back_stack.pop()
            if n.root() is self.main.tree:
                if self.node is not None:
                    self.fwd_stack.append(self.node)
                self.show_node(n, select=self.node if self.node and self.node.parent is n else None, push_history=False)
                return

    def go_forward(self):
        while self.fwd_stack:
            n = self.fwd_stack.pop()
            if n.root() is self.main.tree:
                if self.node is not None:
                    self.back_stack.append(self.node)
                self.show_node(n, push_history=False)
                return

    def enter_selected(self):
        nodes = selected_nodes(self.table)
        if nodes and nodes[0].is_dir:
            self.show_node(nodes[0])
            return True
        if nodes and archives.is_archive(nodes[0].name):
            self.main.activate_file(self.model.path_of(nodes[0]))   # browse the archive inside Atlas
            return True
        return False

    def set_show_hidden(self, on: bool):
        self.show_hidden = on
        self.treemap.show_hidden = on
        self.reload()

    # ------------------------------------------------------------ events
    def _eject(self):
        tree = self.main.tree
        drive = self.main.drive_for_path(tree.name) if tree is not None else None
        if drive is not None:
            self.main.device_action("eject" if drive.removable else "unmount", drive.path)

    # ------------------------------------------------------------ code graph
    def update_graph(self, node):
        """Show the code graph of the selected file (or of the folder) if one was built here."""
        path = node.path() if node is not None else None
        g = codegraph.for_path(path) if path and self.main.archive_of(path) is None else None
        if g is not None and not node.is_dir and g.has(path):
            self.graph.show_file(g, path)
        elif g is not None:
            # a folder without code (or a non-code file): the folder shown, so the graph doesn't come and go
            folder = path if node.is_dir else os.path.dirname(path)
            if not g.files_under(folder) and self.node is not None:
                folder = self.node.path()
            if g.files_under(folder):
                self.graph.show_folder(g, folder)
            else:
                g = None
        if g is not None and codegraph.positions(g, compute=False) is None and self._graph_task is None:
            def laid_out(_):
                self._graph_task = None
                if self.graph.g is g:
                    self.graph._layout()
            self._graph_task = run_task(lambda g, progress=None, cancel=None: codegraph.positions(g), g,
                                        on_done=laid_out,
                                        on_fail=lambda _: setattr(self, "_graph_task", None))
        if g is None and self.graph_filled:
            self.toggle_graph_fill()
        self.graph.setVisible(g is not None)
        self.update_top()

    def _graph_goto(self, path):
        """A file picked in the graph: select it (the graph re-centres on it) and keep the keys in the graph."""
        keep = self.graph.hasFocus() or self.graph_filled
        self.main.goto_path(path)
        if keep:
            QTimer.singleShot(0, self.graph.setFocus)

    def update_top(self):
        """The treemap row disappears when neither the treemap nor the graph is in it."""
        self.top.setVisible(not self.treemap.isHidden() or not self.graph.isHidden())

    def toggle_graph_fill(self):
        """The code graph takes the whole page (treemap and file list step aside), or goes back."""
        self.graph_filled = not self.graph_filled
        self.graph.set_filled(self.graph_filled)
        self.list_panel.setVisible(not self.graph_filled)
        self.treemap.setVisible(not self.graph_filled and self.main.treemap_on)
        if self.graph_filled:
            self.graph.setFocus()
        else:
            self.table.setFocus()
        self.update_top()

    def handle_key(self, key, mods, text) -> bool:
        if self.graph.hasFocus() and self.graph.handle_key(key):
            return True
        if key == Qt.Key_Escape and self.graph_filled:
            self.toggle_graph_fill()
            return True
        if key == Qt.Key_Escape and self.main.ws is not None and self.main.ws.task is not None \
                and not self.model.cut and not self.table.marking():   # marks and a cut are cleared first
            self.main.cancel_scan()
            return True
        if key in (Qt.Key_Backspace,) or text == "h" or (key == Qt.Key_Left and not mods):
            self.go_up()
            return True
        if text == "l" or (key == Qt.Key_Right and not mods):
            if not self.enter_selected():
                nodes = selected_nodes(self.table)
                if nodes:
                    self.main.quick_look()
            return True
        return False

    def _activate_index(self, ix):
        n = ix.data(NODE_ROLE)
        if n is None:
            return
        if n.is_dir:
            self.show_node(n)
        else:
            self.main.activate_file(self.model.path_of(n))

    def _table_menu(self, pos):
        gpos = self.table.viewport().mapToGlobal(pos)
        if not self.table.indexAt(pos).isValid():
            self.main.background_menu(gpos)  # empty space: create new files/folders, paste …
        else:
            self.main.context_menu(self.selected_nodes(), gpos)

    def _on_selection(self, *_):
        if self._suppress:
            return
        self._deep = None
        nodes = selected_nodes(self.table)
        self.treemap.set_selected(nodes[0] if nodes else None)
        self.main.inspect(nodes[0] if nodes else self.node, len(nodes))
        self._update_count()

    def _treemap_click(self, node):
        if node.parent is self.node:
            self.select_node(node)
            self.table.setFocus()
            return
        anc = node
        while anc is not None and anc.parent is not self.node:
            anc = anc.parent
        if anc is None:
            return
        self._suppress = True
        self.select_node(anc)
        self._suppress = False
        self._deep = node
        self.treemap.set_selected(node)
        self.main.inspect(node)
        self.table.setFocus()

    def _treemap_activate(self, node):
        if node.is_dir:
            self.show_node(node)
        else:
            self.show_node(node.parent, select=node)

    def _apply_filter(self, text):
        self.proxy.setFilterFixedString(text)
        self.model.set_deep([])
        self._deep_gen += 1
        q = self.model.query
        if self._content_pattern() is not None:
            if len(self._content_pattern()) >= 2:
                self._deep_timer.start()
        elif q is not None and (q.has_ops or sum(len(w) for w in q.words) >= 2):
            self._deep_timer.start()      # matches in subfolders come a moment later, so typing stays instant
        self.table.scrollToTop()
        if self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))
        self._update_count()

    DEEP_LIMIT = 300

    def _content_pattern(self) -> str | None:
        """The text after "?" when the filter searches inside files, else None."""
        t = self.filter.text().strip()
        return t[1:].strip() if t.startswith("?") else None

    def _deep_matches(self):
        """Fill in filter matches from all subfolders of the shown folder (in the background)."""
        if self._content_pattern() is not None:
            self._content_matches()
            return
        from ..core import query
        q = self.model.query
        idx = self.main.search_index
        node = self.node
        if q is None or idx is None or node is None or node.root() is not idx.root:
            return
        if self._deep_task is not None:
            self._deep_task.cancel()
        gen = self._deep_gen
        hidden = self.show_hidden

        def work(progress=None, cancel=None):
            return query.deep_matches(idx, node, q, hidden, self.DEEP_LIMIT, cancel)

        self._deep_task = run_task(work, on_done=lambda hits, g=gen, n=node: self._deep_done(g, n, hits))

    def _content_matches(self):
        """"?text": files below the shown folder whose contents contain the text (ripgrep, else grep)."""
        from ..core import grep
        pattern, node, ws = self._content_pattern(), self.node, self.main.ws
        if not pattern or node is None or (ws is not None and ws.archive):
            return
        cmd = grep.command(pattern, node.path(), files_only=True)
        if cmd is None:
            self.count_lbl.setText("ripgrep or grep is needed")
            return
        if self._deep_task is not None:
            self._deep_task.cancel()
        gen, hidden = self._deep_gen, self.show_hidden
        base = node.path().rstrip(os.sep) + os.sep

        def work(progress=None, cancel=None):
            hits = []
            for p in sorted(grep.matching_files(cmd, self.DEEP_LIMIT, cancel)):
                rel = p[len(base):]
                if not hidden and (rel.startswith(".") or "/." in rel):
                    continue
                n = node.find(p)
                if n is not None and not n.is_dir:
                    hits.append(n)
            return hits

        self.count_lbl.setText("Searching inside files …")
        self._deep_task = run_task(work, on_done=lambda hits, g=gen, n=node: self._deep_done(g, n, hits))

    def _deep_done(self, gen, node, hits):
        self._deep_task = None
        if gen != self._deep_gen or node is not self.node:
            return
        cur = self.table.currentIndex()
        self.model.set_deep(hits)
        if not cur.isValid() and self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))
        self._update_count()

    def _update_count(self):
        rows = self.model.rows
        n = len(rows)
        sm = self.table.selectionModel()
        sel = len(sm.selectedRows()) if sm is not None and sm.hasSelection() else 0
        total = sum(r.size for r in rows)
        txt = f"{fmt.num(n)} items · {fmt.size(total)}"
        self.sel_bar.refresh(selected_nodes(self.table) if sel > 1 else None)
        self.count_lbl.setText(txt)

    def _show_warnings(self):
        info = self.main.scan_info
        if not info:
            return
        paths = "\n".join(fmt.home_short(p) for p in info.warnings[:40])
        more = f"\n… and {info.nwarnings - 40} more" if info.nwarnings > 40 else ""
        QMessageBox.information(self, "Skipped locations",
                                "These folders belong to other users or the system and could not be "
                                "read:\n\n" + paths + more)
