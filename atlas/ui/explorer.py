"""The main explorer page: header, treemap and the file table."""
from __future__ import annotations

import html
import os

from PySide6.QtCore import QItemSelectionModel, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QResizeEvent
from PySide6.QtWidgets import (QBoxLayout, QSizePolicy, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
                               QFrame)

from ..core import changes, fmt
from ..core.model import Node
from . import icons, theme
from .models import NODE_ROLE, NodeProxy, NodeTableModel, make_table, remember_sort, selected_nodes
from .treemap import C_GREW, C_NEW, C_SAME, C_SHRANK, TreemapWidget
from .widgets import FilterEdit, Spinner, StatBlock, button, hbox, label, vbox


class ChangeLegend(QWidget):
    """Little color key for the Changes lens."""
    ITEMS = (("New", C_NEW), ("Grew", C_GREW), ("Shrank", C_SHRANK), ("Same", C_SAME))

    def __init__(self):
        super().__init__()
        self.f = QFont(theme.FONT)
        self.f.setPixelSize(11)
        fm = QFontMetrics(self.f)
        self._w = sum(fm.horizontalAdvance(t) + 26 for t, _ in self.ITEMS)
        self.setFixedSize(self._w, 18)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.f)
        fm = QFontMetrics(self.f)
        x = 0
        for t, c in self.ITEMS:
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x, 4, 10, 10), 2.5, 2.5)
            p.setPen(QColor(theme.TEXT2))
            p.drawText(QRectF(x + 15, 0, fm.horizontalAdvance(t) + 2, 18), Qt.AlignVCenter | Qt.AlignLeft, t)
            x += fm.horizontalAdvance(t) + 26


class Breadcrumb(QWidget):
    def __init__(self, on_click):
        super().__init__()
        self.on_click = on_click
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(1)

    def set_node(self, node: Node, root_label: str):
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
        self.crumbs = Breadcrumb(lambda n: self.show_node(n))
        self.last_scan = StatBlock("Last Scan", "—")
        self.last_scan.val.setStyleSheet("font-weight: 600;")
        self.st_scanned = StatBlock("Scanned")
        self.st_files = StatBlock("Files")
        self.st_dirs = StatBlock("Folders")
        self.st_warn = StatBlock("Warnings")
        self.st_change = StatBlock("Change")
        self.st_change.hide()
        for s in (self.last_scan, self.st_scanned, self.st_files, self.st_dirs, self.st_warn, self.st_change):
            s.cap.setAlignment(Qt.AlignRight)
            s.val.setAlignment(Qt.AlignRight)
        header = QWidget()
        hl = QVBoxLayout(header)
        hl.setContentsMargins(22, 14, 22, 12)
        hl.setSpacing(6)
        self.btn_eject = button("Eject", "eject", tip="Unmount this drive", on_click=self._eject)
        self.btn_eject.hide()
        # lens: what the treemap and list emphasize – sizes, or what changed since the baseline scan
        self.lens = main.settings.value("lens", "size")
        self.lens_box = QFrame()
        self.lens_box.setObjectName("Lens")
        self.lens_box.setStyleSheet(f"QFrame#Lens {{ background: {theme.CARD}; border-radius: 8px; }}")
        self.btn_size = QPushButton("Size")
        self.btn_changes = QPushButton("Changes")
        self.btn_size.setIcon(icons.icon("treemap", theme.TEXT2, 14))
        self.btn_changes.setIcon(icons.icon("clock", theme.TEXT2, 14))
        for b, lens in ((self.btn_size, "size"), (self.btn_changes, "changes")):
            b.setProperty("variant", "segment")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, l=lens: self.set_lens(l))
        self.btn_size.setToolTip("Color by size and kind (C toggles)")
        self.btn_changes.setToolTip("Show what grew, shrank or is new since an earlier scan (C)")
        self.lens_box.setLayout(hbox(self.btn_size, self.btn_changes, spacing=2, margins=(3, 3, 3, 3)))
        hl.addLayout(hbox(self.title_lbl, 10, self.btn_eject, 14, self.lens_box, None, self.last_scan))
        self.stats_box = QWidget()
        self.stats_box.setLayout(hbox(self.st_change, 26, self.st_scanned, 26, self.st_files, 26, self.st_dirs, 26,
                                      self.st_warn, spacing=0))
        self.row2 = QBoxLayout(QBoxLayout.LeftToRight)
        self.row2.setSpacing(6)
        self.row2.addWidget(self.crumbs, 1)
        self.row2.addWidget(self.stats_box)
        hl.addLayout(self.row2)

        # treemap -----------------------------------------------------------
        self.treemap = TreemapWidget()
        self.treemap.show_hidden = self.show_hidden
        self.treemap.nodeClicked.connect(self._treemap_click)
        self.treemap.nodeActivated.connect(self._treemap_activate)
        self.treemap.backRequested.connect(self.go_back)
        self.treemap.contextRequested.connect(lambda n, pos: self.main.context_menu([n], pos))

        # table ------------------------------------------------------------
        self.model = NodeTableModel(["name", "size", "change", "share", "kind", "files", "mtime"], main.pile, editable=True)
        self.model.renameRequested.connect(self.main.rename_node)
        self.proxy = NodeProxy()
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        remember_sort(self.table, main.settings, "explorer")
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.table.activated.connect(self._activate_index)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.main.context_menu(self.selected_nodes(), self.table.viewport().mapToGlobal(pos)))

        self.filter = FilterEdit("Filter current contents   /", self.table)
        self.filter.textChanged.connect(self._apply_filter)
        self.filter.setMinimumWidth(110)
        self.filter.setMaximumWidth(260)
        self.filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.count_lbl = label("", "Faint")
        list_head = QWidget()
        self.contents_lbl = label("Current Contents", "Muted")
        self.count_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.count_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.count_lbl.setMinimumWidth(60)
        list_head.setLayout(hbox(self.contents_lbl, 6, self.filter, 1, self.count_lbl,
                                 margins=(18, 6, 18, 4)))
        list_panel = QWidget()
        list_panel.setLayout(vbox(list_head, self.table, spacing=0))
        self.table.setStyleSheet("QTableView { margin-left: 10px; margin-right: 10px; }")

        self.split = QSplitter(Qt.Vertical)
        self.split.addWidget(self.treemap)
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

        # changes bar (Changes lens): summary, legend and jump-to chips for the biggest growth
        self.change_bar = QFrame()
        self.change_bar.setObjectName("ChangeBar")
        self.change_bar.setStyleSheet("QFrame#ChangeBar { background: rgba(255,179,64,0.07); "
                                      "border-top: 1px solid rgba(255,179,64,0.22); "
                                      "border-bottom: 1px solid rgba(255,179,64,0.22); }")
        self.change_text = label("", None)
        self.change_text.setTextFormat(Qt.RichText)
        self.change_text.setWordWrap(True)
        self.change_text.setMinimumWidth(120)
        self.change_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.legend = ChangeLegend()
        self.chips_lbl = label("Grew most", "Faint")
        self.chips_box = QHBoxLayout()
        self.chips_box.setSpacing(6)
        self.chips_row = QWidget()
        self.chips_row.setLayout(hbox(self.chips_lbl, 4, spacing=6))
        self.chips_row.layout().addLayout(self.chips_box)
        self.chips_row.layout().addStretch(1)
        self.chips_row.layout().addWidget(self.legend, 0, Qt.AlignVCenter)
        cb = vbox(spacing=6, margins=(22, 8, 18, 8))
        cb.addWidget(self.change_text)
        cb.addWidget(self.chips_row)
        self.change_bar.setLayout(cb)
        self.change_bar.hide()
        self._chips_timer = QTimer(self, singleShot=True, interval=120, timeout=self.update_changes)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(header)
        lay.addWidget(self.change_bar)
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
        if self._diff() is None or (self.lens == "size" and w < 1000) or w < 560:
            hide.add("change")
        for i, c in enumerate(cols):
            self.table.setColumnHidden(i, c in hide)
        if self.lens == "changes" and self.change_bar.isVisible():
            self._chips_timer.start()  # re-fit the chips to the new width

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
        if len(rows) != len(self.model.rows):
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

    # ------------------------------------------------------------ changes lens
    def _diff(self):
        ws = getattr(self.main, "ws", None)
        d = getattr(ws, "diff", None) if ws is not None else None
        return d if d is not None and ws.root is not None and self.node is not None and \
            self.node.root() is ws.root else None

    def toggle_lens(self):
        self.set_lens("size" if self.lens == "changes" else "changes")

    def set_lens(self, lens: str):
        changed = lens != self.lens
        self.lens = lens
        self.main.settings.setValue("lens", lens)
        self.treemap.lens = lens
        self.treemap.invalidate()
        if changed and self._diff() is not None:
            # the Changes lens sorts by change for the moment; your own sort choice stays saved
            if lens == "changes":
                self.table.sort_auto = True
                self.table.sortByColumn(self.model.columns.index("change"), Qt.DescendingOrder)
                self.table.sort_auto = False
            else:
                self.table.sort_auto = True
                self.table.restore_sort()
                self.table.sort_auto = False
        self.update_changes()
        self.resizeEvent(QResizeEvent(self.size(), self.size()))

    def update_changes(self):
        """Refresh everything that shows changes since the baseline scan (cheap; called on navigation)."""
        d = self._diff()
        on = self.lens == "changes"
        self.btn_size.setChecked(not on)
        self.btn_changes.setChecked(on)
        self.treemap.lens = self.lens
        if d is None:
            self.st_change.hide()
            self.btn_changes.setText("Changes")
            self.treemap.since_text = ""
            if on:
                ws = self.main.ws
                busy = ws is not None and (ws.task is not None or ws.refresh_task is not None or ws.loading)
                self.change_text.setText(
                    "<span style='color:#a1a1aa'>" + ("Comparing with the earlier scan …" if busy else
                    "No earlier scan of this location to compare with yet. Atlas keeps one snapshot a day – "
                    "changes show up after the next update.") + "</span>")
                self._set_chips([])
                self.legend.hide()
                self.change_bar.show()
            else:
                self.change_bar.hide()
            return
        since = fmt.date(d.since)
        self.treemap.since_text = since
        total = d.delta
        col = "#ffb340" if total > 0 else "#3fc8e4" if total < 0 else "#a1a1aa"
        self.btn_changes.setText(f"Changes  {fmt.signed_size(total)}")
        self.st_change.cap.setText(f"Since {fmt.date(d.since).split(' at ')[0]}")
        self.st_change.set(fmt.signed_size(total))
        self.st_change.val.setStyleSheet(f"color: {col};")
        self.st_change.setToolTip(f"Change of the whole scan since {since}")
        self.st_change.show()
        if not on:
            self.change_bar.hide()
            return
        node = self.node
        nd = changes.delta(node)
        here = ""
        if node is not None and node.parent is not None and nd is not None:
            c2 = "#ff7a5c" if changes.is_new(node) else "#ffb340" if nd > 0 else "#3fc8e4" if nd < 0 else "#a1a1aa"
            here = (f"<b>{html.escape(node.name)}</b> <span style='color:{c2}'><b>"
                    f"{'new' if changes.is_new(node) else fmt.signed_size(nd)}</b></span> · ")
        root_name = html.escape(self.main.place_label(node.root()) if node is not None else "")
        parts = [f"{here}<b>{root_name}</b> <span style='color:{col}'><b>{fmt.signed_size(total)}</b></span>"
                 f" since {since}"]
        if d.new_files:
            parts.append(f"<span style='color:#ff7a5c'>{fmt.num(d.new_files)} new files</span> ({fmt.size(d.new_size)})")
        if d.removed_files:
            parts.append(f"<span style='color:#3fc8e4'>{fmt.num(d.removed_files)} removed</span> "
                         f"({fmt.size(d.removed_size)})")
        self.change_text.setText(" · ".join(parts))
        self.legend.show()
        self._set_chips(changes.culprits(node, limit=5) if node is not None else [])
        self.change_bar.show()

    def _set_chips(self, nodes):
        while self.chips_box.count():
            it = self.chips_box.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        f = QFont(theme.FONT)
        f.setPixelSize(12)
        fm = QFontMetrics(f)
        room = self.width() - 22 - 18 - self.legend.width() - fm.horizontalAdvance("Grew most") - 40
        for n in nodes:
            d = changes.delta(n) or 0
            name = n.name if len(n.name) <= 26 else n.name[:14] + "…" + n.name[-11:]
            b = QPushButton(f"{name}   " + (f"new · {fmt.size(n.size)}" if changes.is_new(n) else fmt.signed_size(d)))
            bw = fm.horizontalAdvance(b.text()) + 22 + 13 + 12
            if bw > room:
                b.deleteLater()
                break
            room -= bw + 6
            b.setFixedWidth(bw)
            b.setIcon(icons.icon("folder" if n.is_dir else "file", "#ffd08a", 13))
            b.setProperty("variant", "chip")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(fmt.home_short(n.path()) + "\nClick to go there")
            b.clicked.connect(lambda _=False, n=n: self._jump_to(n))
            self.chips_box.addWidget(b)
        self.chips_lbl.setVisible(bool(nodes))
        self.chips_row.setVisible(bool(nodes) or self.legend.isVisibleTo(self.change_bar))

    def _jump_to(self, n):
        if n.parent is None:
            return
        self.show_node(n.parent, select=n)
        self.table.setFocus()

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
        self.update_changes()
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

    def handle_key(self, key, mods, text) -> bool:
        if text == "c" and not mods:
            self.toggle_lens()
            return True
        if key == Qt.Key_Escape and self.main.ws is not None and self.main.ws.task is not None:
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
            self.main.open_paths([self.model.path_of(n)])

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
        self._update_count()
        if self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(0, 0))

    def _update_count(self):
        n = self.proxy.rowCount()
        sel = len(self.table.selectionModel().selectedRows()) if self.table.selectionModel() else 0
        total = sum(self.proxy.index(r, 0).data(NODE_ROLE).size for r in range(n)) if n < 5000 else 0
        txt = f"{fmt.num(n)} items · {fmt.size(total)}"
        if sel > 1:
            sz = sum(x.size for x in selected_nodes(self.table))
            txt = f"{sel} selected · {fmt.size(sz)}   —   " + txt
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
