"""Tool pages: cleanup, duplicates, large & old, downloads sorter, virus scan, discard pile."""
from __future__ import annotations

import os
import re
import time

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
                               QHeaderView, QLabel, QMenu, QProgressBar, QPushButton, QRadioButton, QSplitter,
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import cleanup, duplicates, fmt, organizer, virus
from ..core.model import Node
from . import icons, theme
from .models import NodeProxy, NodeTableModel, make_table, remember_sort, selected_nodes
from .widgets import (FilterEdit, PageHeader, Spinner, button, hbox, label, run_task, vbox)

DAY = 86400


class Page(QWidget):
    title = ""
    uses_inspector = False

    def __init__(self, main):
        super().__init__()
        self.main = main

    def main_view(self):
        return None

    def focus_main(self):
        v = self.main_view()
        if v is not None:
            v.setFocus()
            m = v.model()
            if m is not None and m.rowCount() and not v.currentIndex().isValid():
                v.setCurrentIndex(m.index(0, 0))

    def focus_filter(self):
        pass

    def selected_nodes(self) -> list:
        return []

    def handle_key(self, key, mods, text) -> bool:
        return False

    def on_tree_changed(self):
        pass

    def on_show(self):
        pass

    def paths_removed(self, paths: set):
        pass


def make_tree(headers, widths) -> QTreeWidget:
    t = QTreeWidget()
    t.setHeaderLabels(headers)
    t.setRootIsDecorated(True)
    t.setUniformRowHeights(True)
    t.setAlternatingRowColors(True)
    t.setSelectionMode(QAbstractItemView.ExtendedSelection)
    t.setIndentation(18)
    t.setIconSize(QSize(16, 16))
    t.setAllColumnsShowFocus(True)
    t.setTextElideMode(Qt.ElideMiddle)
    t.setStyleSheet("QTreeView::item { min-height: 28px; }")
    h = t.header()
    h.setStretchLastSection(False)
    h.setSectionResizeMode(0, QHeaderView.Stretch)
    for i, w in enumerate(widths, start=1):
        h.resizeSection(i, w)
    return t


def card(widget_or_layout, margins=(14, 12, 14, 12)):
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    if isinstance(widget_or_layout, QWidget):
        lay.addWidget(widget_or_layout)
    else:
        lay.addLayout(widget_or_layout)
    return f


# ============================================================================ Cleanup
class CleanupPage(Page):
    title = "Clean Up"

    def __init__(self, main):
        super().__init__(main)
        self.suggestions: list[cleanup.Suggestion] = []
        self.task = None
        self.header = PageHeader("Clean Up", "Suggestions to free up disk space – sorted by how much they save. "
                                 "Nothing is deleted without confirmation.", "sparkles")
        self.spinner = Spinner()
        self.spinner.hide()
        self.btn_refresh = button("Analyze again", "refresh", shortcut="R", on_click=self.analyze)
        self.header.actions.addWidget(self.spinner)
        self.header.actions.addWidget(self.btn_refresh)

        self.total_lbl = label("—", "BigNumber")
        self.total_sub = label("can be freed", "Muted")
        summary = QWidget()
        summary.setLayout(hbox(vbox(self.total_lbl, self.total_sub, spacing=0), None, margins=(22, 0, 22, 10)))

        self.tree = make_tree(["Suggestion", "Size", "Note"], [110, 200])
        self.tree.currentItemChanged.connect(self._on_current)
        self.tree.itemActivated.connect(lambda *_: self.primary_action())
        self.tree.itemChanged.connect(lambda *_: self._update_detail())

        # detail panel
        self.d_icon = QLabel()
        self.d_title = label("", None, wrap=True)
        self.d_title.setStyleSheet("font-size: 17px; font-weight: 700;")
        self.d_size = label("", "BigNumber")
        self.d_size.setStyleSheet("font-size: 24px; font-weight: 700;")
        self.d_risk = label("", "Pill")
        self.d_desc = label("", "Muted", wrap=True)
        self.d_cmd = label("", "Code", sel=True)
        self.d_cmd.setWordWrap(True)
        self.d_sel = label("", "Faint", wrap=True)
        self.d_primary = button("Action", "check", "primary", "Enter", on_click=self.primary_action)
        self.d_pile = button("Add selected to discard pile", "pile", shortcut="X", on_click=self.to_pile)
        self.d_all = button("Select all", None, shortcut="A", on_click=lambda: self._check_all(True))
        self.d_none = button("None", None, on_click=lambda: self._check_all(False))
        detail = QWidget()
        dl = vbox(hbox(self.d_icon, self.d_title, None, spacing=10), self.d_size, hbox(self.d_risk, None),
                  self.d_desc, self.d_cmd, self.d_sel, hbox(self.d_all, self.d_none, None, spacing=6),
                  self.d_primary, self.d_pile, None, spacing=10, margins=(20, 16, 20, 16))
        detail.setLayout(dl)
        detail.setMinimumWidth(320)
        detail.setMaximumWidth(420)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        left.setLayout(vbox(self.tree, margins=(12, 0, 0, 0)))
        split.addWidget(left)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setChildrenCollapsible(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(summary)
        lay.addWidget(split, 1)
        self._show_detail(None)

    def main_view(self):
        return self.tree

    def on_show(self):
        if not self.suggestions and self.task is None and self.main.tree is not None:
            self.analyze()

    def on_tree_changed(self):
        if self.isVisible():
            self.analyze()
        else:
            self.suggestions = []

    def paths_removed(self, paths):
        if self.suggestions:
            self.analyze()

    def analyze(self):
        if self.task is not None:
            return
        self.spinner.start()
        self.btn_refresh.setEnabled(False)
        self.total_lbl.setText("Analyzing …")
        self.total_sub.setText("")
        wasted = sum(g.wasted for g in self.main.dup_groups) if self.main.dup_groups else None
        self.task = run_task(cleanup.analyze, self.main.tree, wasted,
                             on_done=self._done, on_fail=self._fail,
                             on_progress=lambda m: self.total_sub.setText(str(m) + " …"))

    def _fail(self, msg):
        self.task = None
        self.spinner.stop()
        self.btn_refresh.setEnabled(True)
        if msg != "cancelled":
            self.total_lbl.setText("Error")
            self.total_sub.setText(msg)

    def _done(self, sugs):
        self.task = None
        self.spinner.stop()
        self.btn_refresh.setEnabled(True)
        self.suggestions = sugs
        total = sum(s.size for s in sugs if s.key != "dups" or s.size)
        self.total_lbl.setText(fmt.size(total))
        self.total_sub.setText(f"can be freed · {len(sugs)} suggestions")
        self.tree.blockSignals(True)
        self.tree.clear()
        bold = QFont(theme.FONT)
        bold.setWeight(QFont.DemiBold)
        for s in sugs:
            it = QTreeWidgetItem([s.title, fmt.size(s.size) if s.size else "—",
                                  ("Safe" if s.risk == "safe" else "Review first") +
                                  (f" · {len(s.items)} entries" if s.items else "")])
            it.setIcon(0, icons.icon(s.icon, theme.ACCENT, 16))
            it.setFont(0, bold)
            it.setForeground(2, QBrush(QColor(theme.OK if s.risk == "safe" else theme.WARN)))
            it.setData(0, Qt.UserRole, s)
            checkable = s.action in ("delete", "pile")
            for item in s.items[:400]:
                c = QTreeWidgetItem([fmt.home_short(item.path), fmt.size(item.size) if item.size else "", item.note])
                c.setData(0, Qt.UserRole, item)
                c.setForeground(1, QBrush(QColor(theme.TEXT2)))
                c.setForeground(2, QBrush(QColor(theme.TEXT3)))
                c.setToolTip(0, item.path)
                if checkable:
                    c.setFlags(c.flags() | Qt.ItemIsUserCheckable)
                    c.setCheckState(0, Qt.Checked if s.risk == "safe" else Qt.Unchecked)
                it.addChild(c)
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        else:
            self._show_detail(None)
            self.total_lbl.setText("All clean ✓")

    # ------------------------------------------------------------ detail
    def _current_suggestion(self):
        it = self.tree.currentItem()
        if it is None:
            return None, None
        top = it if it.parent() is None else it.parent()
        return top.data(0, Qt.UserRole), top

    def _on_current(self, *_):
        s, _top = self._current_suggestion()
        self._show_detail(s)
        if self.main.inspector.isVisible():
            pass

    def _checked_items(self, top):
        out = []
        for i in range(top.childCount()):
            c = top.child(i)
            if c.flags() & Qt.ItemIsUserCheckable and c.checkState(0) == Qt.Checked:
                out.append(c.data(0, Qt.UserRole))
        return out

    def _update_detail(self):
        s, top = self._current_suggestion()
        if s is not None and top is not None and s.action in ("delete", "pile"):
            items = self._checked_items(top)
            self.d_sel.setText(f"{len(items)} of {len(s.items)} selected · {fmt.size(sum(i.size for i in items))}")

    def _show_detail(self, s):
        vis = s is not None
        for w in (self.d_icon, self.d_title, self.d_size, self.d_risk, self.d_desc, self.d_primary):
            w.setVisible(vis)
        if not vis:
            self.d_cmd.hide()
            self.d_sel.hide()
            self.d_pile.hide()
            self.d_all.hide()
            self.d_none.hide()
            return
        self.d_icon.setPixmap(icons.pixmap(s.icon, theme.ACCENT, 22, 2))
        self.d_title.setText(s.title)
        self.d_size.setText(fmt.size(s.size) if s.size else "—")
        self.d_risk.setText("Safe" if s.risk == "safe" else "Review first")
        self.d_risk.setStyleSheet(f"color: {theme.OK if s.risk == 'safe' else theme.WARN};")
        self.d_desc.setText(s.desc)
        self.d_cmd.setVisible(bool(s.command))
        self.d_cmd.setText(s.command)
        sel_based = s.action in ("delete", "pile")
        self.d_sel.setVisible(sel_based)
        self.d_all.setVisible(sel_based)
        self.d_none.setVisible(sel_based)
        self.d_pile.setVisible(s.action == "delete")
        self.d_primary.setText(s.action_label)
        self._update_detail()

    def _check_all(self, on):
        _s, top = self._current_suggestion()
        if top is None:
            return
        self.tree.blockSignals(True)
        for i in range(top.childCount()):
            c = top.child(i)
            if c.flags() & Qt.ItemIsUserCheckable:
                c.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        self.tree.blockSignals(False)
        self._update_detail()

    # ------------------------------------------------------------ actions
    def primary_action(self):
        s, top = self._current_suggestion()
        if s is None:
            return
        if s.action == "command":
            QGuiApplication.clipboard().setText(s.command)
            self.main.toast(f"Command copied: {s.command}", "ok")
        elif s.action == "goto":
            self.main.switch_view(s.goto)
        elif s.action == "pile":
            self.to_pile()
        elif s.action == "delete":
            items = self._checked_items(top)
            if not items:
                self.main.toast("Nothing selected – press Space to check entries", "warn")
                return
            total = sum(i.size for i in items)
            if self.main.confirm(f"Delete {len(items)} entries?",
                                 f"{fmt.size(total)} will be deleted permanently.\n\n{s.desc}",
                                 "Delete permanently", permanent=True):
                self.main.delete_paths([i.path for i in items], confirm=False)

    def to_pile(self):
        s, top = self._current_suggestion()
        if s is None:
            return
        it = self.tree.currentItem()
        if it is not None and it.parent() is not None and not (it.flags() & Qt.ItemIsUserCheckable):
            items = [it.data(0, Qt.UserRole)]
        else:
            items = self._checked_items(top) if top is not None else []
            if not items and it is not None and it.parent() is not None:
                items = [it.data(0, Qt.UserRole)]
        if not items:
            self.main.toast("Nothing selected", "warn")
            return
        self.main.pile.add([(i.path, i.size) for i in items])
        self.main.toast(f"{len(items)} entries added to the discard pile", "ok", "Open pile",
                        lambda: self.main.switch_view(6))

    def selected_nodes(self):
        it = self.tree.currentItem()
        if it is None or it.parent() is None:
            return []
        n = self.main.node_for_path(it.data(0, Qt.UserRole).path)
        return [n] if n else []

    def handle_key(self, key, mods, text):
        if key == Qt.Key_Space:
            it = self.tree.currentItem()
            if it is not None and it.flags() & Qt.ItemIsUserCheckable:
                it.setCheckState(0, Qt.Unchecked if it.checkState(0) == Qt.Checked else Qt.Checked)
                return True
            if it is not None and it.parent() is None:
                it.setExpanded(not it.isExpanded())
                return True
            return False
        if text == "x":
            self.to_pile()
            return True
        if text == "a":
            self._check_all(True)
            return True
        if text == "r":
            self.analyze()
            return True
        return False


# ============================================================================ Duplicates
class DuplicatesPage(Page):
    title = "Duplicates"
    uses_inspector = True

    def __init__(self, main):
        super().__init__(main)
        self.task = None
        self.groups: list[duplicates.DupGroup] = []
        self.header = PageHeader("Duplicate Files", "Finds identical files by their content (not just by "
                                 "name). Mark redundant copies for the discard pile.", "copy")
        self.min_size = QComboBox()
        for t, v in [("≥ 100 KB", 100_000), ("≥ 1 MB", 1_000_000), ("≥ 10 MB", 10_000_000), ("≥ 100 MB", 100_000_000)]:
            self.min_size.addItem(t, v)
        self.min_size.setCurrentIndex(1)
        self.min_size.setFocusPolicy(Qt.NoFocus)
        self.ignore = QCheckBox("Ignore hidden, app && cache folders")
        self.ignore.setChecked(True)
        self.ignore.setFocusPolicy(Qt.NoFocus)
        self.keep = QComboBox()
        for t, v in [("Keep oldest copy", "oldest"), ("Keep newest copy", "newest"),
                     ("Keep shortest path", "shortest")]:
            self.keep.addItem(t, v)
        self.keep.setFocusPolicy(Qt.NoFocus)
        self.btn_start = button("Search", "search", "primary", "Enter", on_click=self.start)
        self.btn_auto = button("Auto-mark", "check", shortcut="A", on_click=self.auto_mark)
        self.header.actions.addWidget(self.btn_start)

        self.progress = QProgressBar()
        self.progress.hide()
        self.status = label("Not searched yet. Press Enter to start.", "Muted")
        opts = QWidget()
        opts.setLayout(vbox(hbox(label("Size", "Muted"), self.min_size, 14, self.ignore, None,
                                 self.keep, self.btn_auto),
                            hbox(self.status, None), self.progress, margins=(22, 0, 22, 10)))

        self.tree = make_tree(["File", "Size", "Modified", "Status"], [100, 180, 160])
        self.tree.itemActivated.connect(self._activated)
        self.tree.currentItemChanged.connect(self._on_current)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(
            lambda pos: self.main.context_menu(self.selected_nodes(), self.tree.viewport().mapToGlobal(pos)))
        self.main.pile.changed.connect(self._refresh_marks)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(opts)
        w = QWidget()
        w.setLayout(vbox(self.tree, margins=(12, 0, 12, 0)))
        lay.addWidget(w, 1)
        self.btn_auto.setEnabled(False)

    def main_view(self):
        return self.tree

    def on_tree_changed(self):
        self.groups = []
        self.main.dup_groups = []
        self.tree.clear()
        self.status.setText("New scan – search for duplicates again (Enter).")
        self.btn_auto.setEnabled(False)

    def start(self):
        if self.task is not None:
            self.task.cancel()
            return
        if self.main.tree is None:
            return
        self.tree.clear()
        self.progress.setRange(0, 0)
        self.progress.show()
        self.btn_start.setText("Cancel")
        self.btn_start.setProperty("variant", "danger")
        self.btn_start.style().polish(self.btn_start)
        self.status.setText("Searching …")
        self.task = run_task(duplicates.find_duplicates, self.main.tree, self.min_size.currentData(),
                             self.ignore.isChecked(), on_done=self._done, on_fail=self._fail,
                             on_progress=self._progress)

    def _progress(self, p):
        phase, done, total = p
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.status.setText(f"{phase}: {fmt.num(done)} of {fmt.num(total)} files")
        else:
            self.status.setText(f"{phase}: {fmt.num(done)}")

    def _reset_btn(self):
        self.task = None
        self.progress.hide()
        self.btn_start.setText("Search")
        self.btn_start.setProperty("variant", "primary")
        self.btn_start.style().polish(self.btn_start)

    def _fail(self, msg):
        self._reset_btn()
        self.status.setText("Cancelled." if msg == "cancelled" else f"Error: {msg}")

    def _done(self, groups):
        self._reset_btn()
        self.groups = groups
        self.main.dup_groups = groups
        wasted = sum(g.wasted for g in groups)
        files = sum(len(g.nodes) for g in groups)
        if not groups:
            self.status.setText("No duplicates found ✓")
        else:
            self.status.setText(f"{fmt.num(len(groups))} groups · {fmt.num(files)} files · "
                                f"{fmt.size(wasted)} taken by extra copies.   x = mark file · a = auto-mark")
        self.btn_auto.setEnabled(bool(groups))
        self._fill()

    def _fill(self):
        self.tree.clear()
        bold = QFont(theme.FONT)
        bold.setWeight(QFont.DemiBold)
        for g in self.groups:
            if len(g.nodes) < 2:
                continue
            first = g.nodes[0]
            top = QTreeWidgetItem([f"{first.name}   ×{len(g.nodes)}", fmt.size(g.size), "",
                                   f"{fmt.size(g.wasted)} extra"])
            top.setIcon(0, icons.node_icon(False, fmt.category(first.name)))
            top.setFont(0, bold)
            top.setForeground(3, QBrush(QColor(theme.WARN)))
            top.setData(0, Qt.UserRole, g)
            for n in sorted(g.nodes, key=lambda n: n.mtime):
                p = n.path()
                c = QTreeWidgetItem([fmt.home_short(p), "", fmt.date(n.mtime), ""])
                c.setData(0, Qt.UserRole, n)
                c.setData(1, Qt.UserRole, p)
                c.setToolTip(0, p)
                top.addChild(c)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        self._refresh_marks()
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0).child(0))

    def _refresh_marks(self):
        pile = self.main.pile
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            marked = 0
            for j in range(top.childCount()):
                c = top.child(j)
                p = c.data(1, Qt.UserRole)
                on = pile.contains(p)
                marked += on
                c.setText(3, "discard pile" if on else "keep")
                col = QColor("#ff8a82") if on else QColor(theme.TEXT2)
                c.setForeground(0, QBrush(col if on else QColor(theme.TEXT)))
                c.setForeground(3, QBrush(col))
                f = c.font(0)
                f.setStrikeOut(on)
                c.setFont(0, f)
            if marked >= top.childCount():
                top.setText(3, "⚠ all copies marked")
                top.setForeground(3, QBrush(QColor(theme.DANGER)))
            elif marked:
                top.setText(3, f"✓ {marked} marked")
                top.setForeground(3, QBrush(QColor(theme.OK)))
            else:
                g = top.data(0, Qt.UserRole)
                top.setText(3, f"{fmt.size(g.wasted)} extra")
                top.setForeground(3, QBrush(QColor(theme.WARN)))

    def auto_mark(self):
        if not self.groups:
            return
        keep = self.keep.currentData()
        entries = []
        for g in self.groups:
            for n in duplicates.auto_select(g, keep):
                entries.append((n.path(), n.size))
        self.main.pile.add(entries)
        self.main.toast(f"{len(entries)} redundant copies marked ({fmt.size(sum(s for _, s in entries))})",
                        "ok", "Open discard pile", lambda: self.main.switch_view(6))

    def paths_removed(self, paths):
        if not self.groups:
            return
        changed = False
        for g in self.groups:
            before = len(g.nodes)
            g.nodes = [n for n in g.nodes if n.path() not in paths]
            changed |= before != len(g.nodes)
        if changed:
            self.groups = [g for g in self.groups if len(g.nodes) >= 2]
            self.main.dup_groups = self.groups
            self._fill()

    def _activated(self, item, _col):
        n = item.data(0, Qt.UserRole)
        if isinstance(n, Node):
            self.main.open_paths([n.path()])

    def _on_current(self, cur, _prev):
        if cur is None:
            return
        n = cur.data(0, Qt.UserRole)
        if isinstance(n, Node):
            self.main.inspect(n)
        elif isinstance(n, duplicates.DupGroup) and n.nodes:
            self.main.inspect(n.nodes[0])

    def selected_nodes(self):
        out = []
        for it in self.tree.selectedItems():
            n = it.data(0, Qt.UserRole)
            if isinstance(n, Node):
                out.append(n)
            elif isinstance(n, duplicates.DupGroup):
                out.extend(duplicates.auto_select(n, self.keep.currentData()))
        return out

    def handle_key(self, key, mods, text):
        if key in (Qt.Key_Return, Qt.Key_Enter) and (self.task is not None or not self.groups):
            self.start()
            return True
        if key == Qt.Key_Escape and self.task is not None:
            self.task.cancel()
            return True
        if text == "a":
            self.auto_mark()
            return True
        if text == "x":
            it = self.tree.currentItem()
            if it is not None and isinstance(it.data(0, Qt.UserRole), duplicates.DupGroup):
                g = it.data(0, Qt.UserRole)
                nodes = duplicates.auto_select(g, self.keep.currentData())
                self.main.pile.toggle([(n.path(), n.size) for n in nodes])
                return True
        if text == "r":
            self.start()
            return True
        return False


# ============================================================================ Large & old
class LargeOldPage(Page):
    title = "Large & Unused"
    uses_inspector = True

    PRESETS = [("Large files", 100_000_000, 0), ("Rarely used", 10_000_000, 365),
               ("Large & old", 100_000_000, 180)]

    def __init__(self, main):
        super().__init__(main)
        self.header = PageHeader("Large & Unused", "The biggest space hogs and files you haven't opened "
                                 "in a long time.", "clock")
        self.seg = QButtonGroup(self)
        seg_box = QFrame()
        seg_box.setStyleSheet(f"QFrame {{ background: {theme.CARD}; border-radius: 8px; }}")
        sl = hbox(spacing=2, margins=(3, 3, 3, 3))
        for i, (t, _s, _d) in enumerate(self.PRESETS):
            b = QPushButton(t.replace("&", "&&"))
            b.setProperty("variant", "segment")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            self.seg.addButton(b, i)
            sl.addWidget(b)
        seg_box.setLayout(sl)
        self.seg.idClicked.connect(self._preset)

        self.size_cb = QComboBox()
        for t, v in [("any size", 0), ("≥ 10 MB", 10_000_000), ("≥ 50 MB", 50_000_000),
                     ("≥ 100 MB", 100_000_000), ("≥ 500 MB", 500_000_000), ("≥ 1 GB", 1_000_000_000)]:
            self.size_cb.addItem(t, v)
        self.age_cb = QComboBox()
        for t, v in [("any time", 0), ("30 days", 30), ("90 days", 90), ("6 months", 180), ("1 year", 365),
                     ("2 years", 730)]:
            self.age_cb.addItem(t, v)
        self.cat_cb = QComboBox()
        self.cat_cb.addItem("all kinds", "")
        for c in list(fmt.CATEGORIES) + [fmt.OTHER]:
            self.cat_cb.addItem(c, c)
        self.hidden_cb = QCheckBox("include hidden folders")
        for w in (self.size_cb, self.age_cb, self.cat_cb, self.hidden_cb):
            w.setFocusPolicy(Qt.NoFocus)
        self.size_cb.currentIndexChanged.connect(self.recompute)
        self.age_cb.currentIndexChanged.connect(self.recompute)
        self.cat_cb.currentIndexChanged.connect(self.recompute)
        self.hidden_cb.toggled.connect(self.recompute)

        self.summary = label("", "Muted")
        self.filter = FilterEdit("Filter results   /")
        self.filter.setFixedWidth(240)

        self.model = NodeTableModel(["name", "size", "used", "mtime", "location"], main.pile)
        self.proxy = NodeProxy()
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        self.filter.target = self.table
        self.filter.textChanged.connect(self.proxy.setFilterFixedString)
        remember_sort(self.table, main.settings, "large")
        self.table.activated.connect(lambda ix: self.main.open_selected())
        self.table.selectionModel().selectionChanged.connect(self._sel)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.main.context_menu(self.selected_nodes(), self.table.viewport().mapToGlobal(pos)))
        main.pile.changed.connect(self.model.refresh)

        note = label("“Last used” is based on the filesystem access time (relatime) and is accurate to about "
                     "one day.", "Faint", wrap=True)

        opts = QWidget()
        opts.setLayout(vbox(hbox(seg_box, None),
                            hbox(label("Size", "Muted"), self.size_cb, 12, label("unused for", "Muted"),
                                 self.age_cb, 12, label("Kind", "Muted"), self.cat_cb, 12, self.hidden_cb, None),
                            hbox(self.summary, None, self.filter), spacing=10, margins=(22, 0, 22, 6)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(opts)
        tw = QWidget()
        tw.setLayout(vbox(self.table, margins=(12, 0, 12, 0)))
        lay.addWidget(tw, 1)
        nw = QWidget()
        nw.setLayout(vbox(note, margins=(22, 6, 22, 8)))
        lay.addWidget(nw)
        self._dirty = True
        self.seg.button(0).setChecked(True)
        self._preset(0, recompute=False)

    def _preset(self, idx, recompute=True):
        _t, s, d = self.PRESETS[idx]
        for cb, v in ((self.size_cb, s), (self.age_cb, d)):
            cb.blockSignals(True)
            cb.setCurrentIndex(max(0, cb.findData(v)))
            cb.blockSignals(False)
        if recompute:
            self.recompute()

    def main_view(self):
        return self.table

    def focus_filter(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def on_tree_changed(self):
        self._dirty = True
        if self.isVisible():
            self.recompute()

    def on_show(self):
        if self._dirty:
            self.recompute()

    def recompute(self):
        tree = self.main.tree
        if tree is None:
            return
        self._dirty = False
        min_size = self.size_cb.currentData()
        days = self.age_cb.currentData()
        cat = self.cat_cb.currentData()
        hidden = self.hidden_cb.isChecked()
        cutoff = time.time() - days * DAY if days else None
        # walk, pruning hidden dirs if requested
        res = []
        stack = [tree]
        while stack:
            n = stack.pop()
            for c in n.children:
                if c.flags & Node.DIR:
                    if not hidden and c.name.startswith("."):
                        continue
                    if c.size >= min_size:
                        stack.append(c)
                elif not c.flags:
                    if c.size < min_size:
                        continue
                    if cutoff is not None and c.last_used > cutoff:
                        continue
                    if not hidden and c.name.startswith("."):
                        continue
                    if cat and fmt.category(c.name) != cat:
                        continue
                    res.append(c)
        res.sort(key=lambda n: n.size, reverse=True)
        shown = res[:3000]
        self.model.set_rows(shown, ref_size=tree.size)
        total = sum(n.size for n in res)
        more = f" (largest {fmt.num(len(shown))} shown)" if len(res) > len(shown) else ""
        self.summary.setText(f"{fmt.num(len(res))} files · {fmt.size(total)} total · "
                             f"{fmt.pct(total / tree.size if tree.size else 0)} of the scan{more}")
        self.table.sortByColumn(self.table.horizontalHeader().sortIndicatorSection(),
                                self.table.horizontalHeader().sortIndicatorOrder())

    def paths_removed(self, paths):
        gone = [n for n in self.model.all_rows() if self.model.path_of(n) in paths]
        if gone:
            self.model.remove_nodes(gone)

    def _goto(self, ix):
        nodes = selected_nodes(self.table)
        if nodes:
            self.main.goto_node(nodes[0].parent, select=nodes[0])

    def _sel(self, *_):
        nodes = selected_nodes(self.table)
        if nodes:
            self.main.inspect(nodes[0], len(nodes))

    def selected_nodes(self):
        return selected_nodes(self.table)

    def handle_key(self, key, mods, text):
        if text in ("q", "w", "e") and False:
            return True
        return False


# ============================================================================ Downloads organizer
class OrganizerPage(Page):
    title = "Sort Downloads"
    uses_inspector = True

    def __init__(self, main):
        super().__init__(main)
        s = main.settings
        self.src = s.value("sort/src", organizer.downloads_dir())
        self.header = PageHeader("Sort Downloads", "Tidies up your Downloads folder: files are moved into folders by "
                                 "kind. Unfinished downloads are skipped, and everything can be undone.",
                                 "sort")
        self.src_lbl = label("", None)
        self.src_lbl.setStyleSheet("font-weight: 600;")
        self.btn_src = button("Change …", "folder", on_click=self._choose_src)

        self.r_sub = QRadioButton("Subfolders inside Downloads  (Downloads/Images, Downloads/Documents …)")
        self.r_xdg = QRadioButton("Your home folders  (images → ~/Pictures, documents → ~/Documents …)")
        (self.r_xdg if s.value("sort/xdg", False, type=bool) else self.r_sub).setChecked(True)
        self.c_month = QCheckBox("Also group by month  (e.g. Documents/2026-11)")
        self.c_month.setChecked(s.value("sort/month", False, type=bool))
        self.c_auto = QCheckBox("Sort automatically while Atlas is running  (new downloads after ~1 minute)")
        self.c_auto.setChecked(s.value("sort/auto", False, type=bool))
        for w in (self.r_sub, self.r_xdg, self.c_month, self.c_auto):
            w.setFocusPolicy(Qt.NoFocus)
            w.toggled.connect(self._opts_changed)
        self.c_auto.toggled.connect(lambda on: self.main.set_autosort(on))

        self.btn_sort = button("Sort now", "sort", "primary", "Enter", on_click=self.do_sort)
        self.btn_undo = button("Undo last sort", "undo", shortcut="U", on_click=self.undo)
        self.header.actions.addWidget(self.btn_undo)
        self.header.actions.addWidget(self.btn_sort)

        opts = card(vbox(hbox(label("Source", "Muted"), 8, self.src_lbl, None, self.btn_src),
                         label("DESTINATION", "SectionLabel"), self.r_sub, self.r_xdg,
                         label("OPTIONS", "SectionLabel"), self.c_month, self.c_auto, spacing=8))

        self.chips = QWidget()
        self.chips_lay = hbox(spacing=6)
        self.chips.setLayout(self.chips_lay)

        self.tree = make_tree(["File", "Category", "Will be moved to"], [120, 360])
        self.tree.setRootIsDecorated(False)
        self.tree.currentItemChanged.connect(self._on_current)
        self.preview_lbl = label("", "Muted")
        self.preview_lbl.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        body = QWidget()
        body.setLayout(vbox(opts, hbox(label("PREVIEW", "SectionLabel"), 10, self.preview_lbl, None),
                            self.chips, self.tree, spacing=10, margins=(22, 0, 22, 14)))
        lay.addWidget(body, 1)
        self._update_src()

    def main_view(self):
        return self.tree

    def _on_current(self, *_):
        nodes = self.selected_nodes()
        if nodes:
            self.main.inspect(nodes[0])

    def on_show(self):
        self.refresh()

    def _update_src(self):
        self.src_lbl.setText(fmt.home_short(self.src))

    def _choose_src(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder to sort", self.src)
        if d:
            self.src = d
            self.main.settings.setValue("sort/src", d)
            self._update_src()
            self.refresh()
            self.main.set_autosort(self.c_auto.isChecked())

    def _opts_changed(self, *_):
        s = self.main.settings
        s.setValue("sort/xdg", self.r_xdg.isChecked())
        s.setValue("sort/month", self.c_month.isChecked())
        s.setValue("sort/auto", self.c_auto.isChecked())
        self.refresh()

    def current_plan(self, min_age=30):
        return organizer.plan(self.src, self.r_xdg.isChecked(), self.c_month.isChecked(), min_age)

    def refresh(self):
        moves = self.current_plan()
        self.tree.clear()
        counts = {}
        for m in moves:
            it = QTreeWidgetItem([os.path.basename(m.src), m.category, fmt.home_short(os.path.dirname(m.dst))])
            it.setIcon(0, icons.node_icon(False, m.category))
            it.setForeground(1, QBrush(QColor(fmt.CAT_COLOR.get(m.category, theme.TEXT2))))
            it.setForeground(2, QBrush(QColor(theme.TEXT2)))
            it.setData(0, Qt.UserRole, m.src)
            self.tree.addTopLevelItem(it)
            counts[m.category] = counts.get(m.category, 0) + 1
        while self.chips_lay.count():
            w = self.chips_lay.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for cat, n in sorted(counts.items(), key=lambda x: -x[1]):
            chip = label(f"{cat}  {n}", "Pill")
            chip.setStyleSheet(f"color: {fmt.CAT_COLOR.get(cat, theme.TEXT2)};")
            self.chips_lay.addWidget(chip)
        self.chips_lay.addStretch(1)
        self.preview_lbl.setText(f"{len(moves)} files will be sorted" if moves else
                                 "Nothing to sort – the folder is tidy ✓")
        self.btn_sort.setEnabled(bool(moves))
        self.btn_undo.setEnabled(organizer.history_count() > 0)

    def do_sort(self, quiet=False):
        moves = self.current_plan()
        if not moves:
            return 0
        done = organizer.apply(moves)
        self.refresh()
        if done:
            self.main.after_external_change([self.src] + list({os.path.dirname(d) for _, d in done}))
            if not quiet:
                self.main.toast(f"{len(done)} files sorted", "ok", "Undo", self.undo)
        return len(done)

    def undo(self):
        restored = organizer.undo_last()
        self.refresh()
        if restored:
            self.main.after_external_change([self.src] + list({os.path.dirname(d) for d, _ in restored}))
            self.main.toast(f"{len(restored)} files moved back", "ok")
        else:
            self.main.toast("Nothing to undo", "info")

    def selected_nodes(self):
        it = self.tree.currentItem()
        if it is None:
            return []
        n = self.main.node_for_path(it.data(0, Qt.UserRole))
        return [n] if n else []

    def handle_key(self, key, mods, text):
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.do_sort()
            return True
        if text == "u":
            self.undo()
            return True
        if text == "r":
            self.refresh()
            return True
        return False


# ============================================================================ Virus scan
class VirusPage(Page):
    title = "Virus Scan"

    def __init__(self, main):
        super().__init__(main)
        self.task = None
        self.report = None
        self.header = PageHeader("Virus Scan", "Checks files for malware, disguised programs, dangerous scripts "
                                 "and suspicious autostart entries.", "shield")
        self.btn_start = button("Start scan", "play", "primary", "Enter", on_click=self.start)
        self.header.actions.addWidget(self.btn_start)

        # engine banner
        self.engine_icon = QLabel()
        self.engine_title = label("", None)
        self.engine_title.setStyleSheet("font-weight: 600;")
        self.engine_text = label("", "Muted", wrap=True)
        self.engine_cmd = label("sudo pacman -S clamav && sudo freshclam", "Code", sel=True)
        self.engine_copy = button("Copy", "copy", on_click=self._copy_cmd)
        self.banner = QFrame()
        self.banner.setLayout(hbox(self.engine_icon,
                                   vbox(self.engine_title, self.engine_text, hbox(self.engine_cmd, self.engine_copy, None)),
                                   spacing=12, margins=(14, 12, 14, 12)))
        self.banner.layout().setAlignment(self.engine_icon, Qt.AlignTop)

        # target selection
        self.target_cb = QComboBox()
        self.target_cb.setFocusPolicy(Qt.NoFocus)
        self._fill_targets()
        self.c_persist = QCheckBox("Check autostart && shell config")
        self.c_persist.setChecked(True)
        self.c_persist.setFocusPolicy(Qt.NoFocus)
        self.btn_eicar = button("Create test file", "info", tip="Creates a harmless EICAR test file in Downloads "
                                "to check that the scanner works", on_click=self._eicar)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.status = label("Ready.", "Muted")

        # segments
        self.seg_find = QPushButton("Findings")
        self.seg_q = QPushButton("Quarantine")
        for i, b in enumerate((self.seg_find, self.seg_q)):
            b.setProperty("variant", "segment")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, i=i: self._seg(i))
        self.seg_find.setChecked(True)
        seg_box = QFrame()
        seg_box.setStyleSheet(f"QFrame {{ background: {theme.CARD}; border-radius: 8px; }}")
        seg_box.setLayout(hbox(self.seg_find, self.seg_q, spacing=2, margins=(3, 3, 3, 3)))

        self.findings = make_tree(["Finding", "Severity", "Engine", "File"], [90, 100, 340])
        self.findings.setRootIsDecorated(False)
        self.findings.currentItemChanged.connect(self._on_finding)
        self.findings.setContextMenuPolicy(Qt.CustomContextMenu)
        self.findings.customContextMenuRequested.connect(self._finding_menu)
        self.detail = label("", "Muted", wrap=True)
        self.btn_q = button("Quarantine", "quarantine", shortcut="Q", on_click=self.quarantine_selected)
        self.btn_del = button("Add to pile", "pile", "danger", "Del", on_click=self.trash_selected)
        self.btn_ign = button("Ignore", "x", shortcut="I", on_click=self.ignore_selected)
        self.find_actions = hbox(self.detail, None, self.btn_ign, self.btn_q, self.btn_del)

        self.clean = QFrame()
        self.clean.setObjectName("BannerOk")
        self.clean_lbl = label("", None, wrap=True)
        self.clean_lbl.setStyleSheet("font-size: 14px; font-weight: 600;")
        ci = QLabel()
        ci.setPixmap(icons.pixmap("check_circle", theme.OK, 26, 2))
        self.clean.setLayout(hbox(ci, self.clean_lbl, None, spacing=12, margins=(16, 14, 16, 14)))
        self.clean.hide()

        self.qtree = make_tree(["File (original location)", "Finding", "Since"], [260, 130])
        self.qtree.setRootIsDecorated(False)
        self.btn_restore = button("Wiederherstellen", "undo", on_click=self.restore_selected)
        self.btn_qdel = button("Delete permanently", "trash", "danger", on_click=self.delete_quarantined)

        self.stack = QStackedWidget()
        p1 = QWidget()
        p1.setLayout(vbox(self.clean, self.findings, self.find_actions, spacing=8))
        p2 = QWidget()
        p2.setLayout(vbox(self.qtree, hbox(label("Quarantined files are moved away and cannot be executed.", "Faint"),
                                           None, self.btn_restore, self.btn_qdel), spacing=8))
        self.stack.addWidget(p1)
        self.stack.addWidget(p2)

        body = QWidget()
        body.setLayout(vbox(self.banner,
                            hbox(label("Scan", "Muted"), self.target_cb, 12, self.c_persist, None, self.btn_eicar),
                            hbox(self.status, None), self.progress,
                            hbox(seg_box, None), self.stack, spacing=10, margins=(22, 0, 22, 14)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(body, 1)
        self._update_engine()
        self._update_actions()

    # ------------------------------------------------------------ setup
    def _fill_targets(self):
        self.target_cb.clear()
        self.target_cb.addItem("Downloads", [organizer.downloads_dir()])
        self.target_cb.addItem("Downloads + Desktop + /tmp",
                               [p for p in (organizer.downloads_dir(), organizer.xdg_dirs().get("XDG_DESKTOP_DIR"), "/tmp")
                                if p and os.path.isdir(p)])
        self.target_cb.addItem("Home folder (thorough)", [os.path.expanduser("~")])
        self.target_cb.addItem("Current folder in Overview", None)
        self.target_cb.addItem("Choose folder …", "choose")

    def _update_engine(self):
        ok, txt = virus.clamav_status()
        if ok:
            self.banner.setObjectName("BannerOk")
            self.engine_icon.setPixmap(icons.pixmap("shield", theme.OK, 22, 2))
            self.engine_title.setText("ClamAV signatures active + Atlas heuristics")
            self.engine_text.setText(txt[:1].upper() + txt[1:] + ". The built-in heuristics additionally check for disguised "
                                     "programs, dangerous scripts and autostart entries.")
            self.engine_cmd.hide()
            self.engine_copy.hide()
        else:
            self.banner.setObjectName("Banner")
            self.engine_icon.setPixmap(icons.pixmap("shield_alert", theme.WARN, 22, 2))
            self.engine_title.setText("Built-in heuristics active – ClamAV not installed")
            self.engine_text.setText("Atlas detects disguised programs, dangerous scripts, macro documents, "
                                     "suspicious autostarts and known test signatures. To also detect "
                                     "millions of known virus signatures, install ClamAV – Atlas "
                                     "uses it automatically:")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    def _copy_cmd(self):
        QGuiApplication.clipboard().setText(self.engine_cmd.text())
        self.main.toast("Command copied – paste it into a terminal", "ok")

    def _eicar(self):
        p = organizer.unique_path(os.path.join(organizer.downloads_dir(), "eicar-test-file.txt"))
        with open(p, "wb") as fh:
            fh.write(virus.eicar_bytes())
        self.main.toast(f"Test file created: {fmt.home_short(p)} – now scan Downloads", "info")

    def on_show(self):
        self._update_engine()
        self._fill_quarantine()

    def main_view(self):
        return self.findings if self.stack.currentIndex() == 0 else self.qtree

    def _seg(self, i):
        self.seg_find.setChecked(i == 0)
        self.seg_q.setChecked(i == 1)
        self.stack.setCurrentIndex(i)
        if i == 1:
            self._fill_quarantine()

    # ------------------------------------------------------------ scanning
    def start(self):
        if self.task is not None:
            self.task.cancel()
            return
        targets = self.target_cb.currentData()
        if targets == "choose":
            d = QFileDialog.getExistingDirectory(self, "Scan folder", os.path.expanduser("~"))
            if not d:
                return
            targets = [d]
        elif targets is None:
            n = self.main.explorer.node
            targets = [n.path()] if n is not None else [os.path.expanduser("~")]
        ignored = set(self.main.settings.value("virus/ignored", [], type=list) or [])
        self._seg(0)
        self.findings.clear()
        self.clean.hide()
        self.progress.show()
        self.btn_start.setText("Cancel")
        self.btn_start.setProperty("variant", "danger")
        self.btn_start.style().polish(self.btn_start)
        self.status.setText("Scanning " + ", ".join(fmt.home_short(t) for t in targets) + " …")
        self.task = run_task(virus.scan, targets, self.c_persist.isChecked(), True, ignored,
                             on_done=self._done, on_fail=self._fail, on_progress=self._progress)

    def _progress(self, p):
        engine, n, path = p
        self.status.setText(f"{engine}: {fmt.num(n)} files checked · {fmt.home_short(str(path))}")

    def _reset(self):
        self.task = None
        self.progress.hide()
        self.btn_start.setText("Start scan")
        self.btn_start.setProperty("variant", "primary")
        self.btn_start.style().polish(self.btn_start)

    def _fail(self, msg):
        self._reset()
        self.status.setText("Scan cancelled." if msg == "cancelled" else f"Error: {msg}")

    def _done(self, rep: virus.ScanReport):
        self._reset()
        self.report = rep
        hi = sum(1 for f in rep.findings if f.severity == virus.HIGH)
        engines = "Heuristics" + (" + ClamAV" if rep.clamav else "")
        self.status.setText(f"{fmt.num(rep.files)} files checked in {rep.elapsed:.1f} s ({engines}) · "
                            f"{len(rep.findings)} findings, {hi} of them high severity")
        self._fill_findings()

    def _fill_findings(self):
        self.findings.clear()
        rep = self.report
        if rep is None:
            return
        if not rep.findings:
            self.clean_lbl.setText(f"No threats found – {fmt.num(rep.files)} files checked.")
            self.clean.show()
            self.findings.hide()
        else:
            self.clean.hide()
            self.findings.show()
        sev_col = {virus.HIGH: theme.DANGER, virus.MEDIUM: theme.WARN, virus.LOW: theme.YELLOW}
        for f in rep.findings:
            it = QTreeWidgetItem([f.threat, virus.SEVERITY_LABEL[f.severity], f.engine, fmt.home_short(f.path)])
            it.setIcon(0, icons.icon("shield_alert", sev_col[f.severity], 16))
            it.setForeground(1, QBrush(QColor(sev_col[f.severity])))
            it.setForeground(2, QBrush(QColor(theme.TEXT2)))
            it.setForeground(3, QBrush(QColor(theme.TEXT2)))
            it.setToolTip(3, f.path)
            it.setData(0, Qt.UserRole, f)
            self.findings.addTopLevelItem(it)
        if self.findings.topLevelItemCount():
            self.findings.setCurrentItem(self.findings.topLevelItem(0))
            self.findings.setFocus()
        self._update_actions()

    def _on_finding(self, cur, _prev):
        f = cur.data(0, Qt.UserRole) if cur else None
        self.detail.setText(f.detail if f else "")
        self._update_actions()

    def _update_actions(self):
        has = self.findings.currentItem() is not None
        for b in (self.btn_q, self.btn_del, self.btn_ign):
            b.setEnabled(has)

    def _selected_findings(self):
        items = self.findings.selectedItems() or ([self.findings.currentItem()] if self.findings.currentItem() else [])
        return [(it, it.data(0, Qt.UserRole)) for it in items if it is not None]

    def _remove_items(self, items):
        for it in items:
            idx = self.findings.indexOfTopLevelItem(it)
            if idx >= 0:
                self.findings.takeTopLevelItem(idx)
            if self.report:
                f = it.data(0, Qt.UserRole)
                self.report.findings = [x for x in self.report.findings if x is not f]
        self._update_actions()

    def quarantine_selected(self):
        sel = self._selected_findings()
        if not sel:
            return
        done = []
        paths = set()
        for it, f in sel:
            if f.path in paths:
                done.append(it)
                continue
            if not os.path.exists(f.path):
                done.append(it)
                continue
            try:
                virus.quarantine(f.path, f.threat)
                paths.add(f.path)
                done.append(it)
            except OSError as e:
                self.main.toast(f"Quarantine failed: {e}", "error")
        # drop all findings for moved paths
        for i in range(self.findings.topLevelItemCount()):
            it = self.findings.topLevelItem(i)
            if it.data(0, Qt.UserRole).path in paths and it not in done:
                done.append(it)
        self._remove_items(done)
        if paths:
            self.main.after_external_change(list({os.path.dirname(p) for p in paths}))
            self.main.toast(f"{len(paths)} file(s) moved to quarantine", "ok", "Show", lambda: self._seg(1))

    def trash_selected(self):
        """Del: the selected findings go on the discard pile (delete them there)."""
        sel = self._selected_findings()
        paths = list({f.path for _, f in sel if os.path.exists(f.path)})
        if paths:
            self.main.add_to_pile(paths)
            self._remove_items([it for it, f in sel])

    def ignore_selected(self):
        sel = self._selected_findings()
        ign = set(self.main.settings.value("virus/ignored", [], type=list) or [])
        for _, f in sel:
            ign.add(f.path)
        self.main.settings.setValue("virus/ignored", sorted(ign))
        self._remove_items([it for it, _ in sel])
        self.main.toast(f"{len(sel)} finding(s) will be ignored from now on", "info")

    def _finding_menu(self, pos):
        m = QMenu(self)
        m.addAction(icons.icon("quarantine"), "Quarantine", self.quarantine_selected)
        m.addAction(icons.icon("pile"), "Add to discard pile", self.trash_selected)
        m.addAction(icons.icon("x"), "Ignore", self.ignore_selected)
        m.addSeparator()
        m.addAction(icons.icon("reveal"), "Show in folder", self.main.reveal_selected)
        m.addAction(icons.icon("link"), "Copy path", self.main.copy_path)
        m.exec(self.findings.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ quarantine
    def _fill_quarantine(self):
        self.qtree.clear()
        items = virus.quarantine_list()
        for q in items:
            it = QTreeWidgetItem([fmt.home_short(q["original"]), q["threat"], fmt.ago(q["time"])])
            it.setIcon(0, icons.icon("quarantine", theme.WARN, 16))
            it.setData(0, Qt.UserRole, q["id"])
            self.qtree.addTopLevelItem(it)
        self.seg_q.setText(f"Quarantine ({len(items)})" if items else "Quarantine")

    def restore_selected(self):
        it = self.qtree.currentItem()
        if it is None:
            return
        dst = virus.restore(it.data(0, Qt.UserRole))
        self._fill_quarantine()
        if dst:
            self.main.after_external_change([os.path.dirname(dst)])
            self.main.toast(f"Restored: {fmt.home_short(dst)} (without execute permission)", "ok")

    def delete_quarantined(self):
        it = self.qtree.currentItem()
        if it is None:
            return
        if self.main.confirm("Delete permanently?", "The file will be permanently deleted from quarantine.",
                             "Delete permanently", permanent=True):
            virus.delete_quarantined(it.data(0, Qt.UserRole))
            self._fill_quarantine()

    def selected_nodes(self):
        if self.stack.currentIndex() != 0:
            return []
        out = []
        for _it, f in self._selected_findings():
            n = self.main.node_for_path(f.path)
            if n is not None:
                out.append(n)
        return out

    def handle_key(self, key, mods, text):
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self.stack.currentIndex() == 1:
                self.restore_selected()
            else:
                self.start()
            return True
        if key == Qt.Key_Escape and self.task is not None:
            self.task.cancel()
            return True
        if text == "q":
            self.quarantine_selected()
            return True
        if text == "i" and self.findings.currentItem() is not None and self.stack.currentIndex() == 0:
            self.ignore_selected()
            return True
        if key == Qt.Key_Tab:
            self._seg(1 - self.stack.currentIndex())
            return True
        if key == Qt.Key_Delete and self.stack.currentIndex() == 0:
            self.trash_selected()
            return True
        return False


# ============================================================================ Discard pile
class PilePage(Page):
    title = "Discard Pile"
    uses_inspector = True

    def __init__(self, main):
        super().__init__(main)
        self.header = PageHeader("Discard Pile", "Collect everything you want gone here (X or Del in any view). "
                                 "Review it, then delete it all at once – permanently.", "pile")
        self.btn_delete = button("Delete permanently", "x", "danger", "Shift+Del", on_click=self.delete_all)
        self.btn_clear = button("Clear pile", None, tip="Remove all marks without deleting anything", on_click=self.clear)
        for b in (self.btn_clear, self.btn_delete):
            self.header.actions.addWidget(b)
        self.total = label("—", "BigNumber")
        self.total_sub = label("", "Muted")
        self.model = NodeTableModel(["name", "size", "kind", "location"], None)
        self.proxy = NodeProxy()
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        remember_sort(self.table, main.settings, "pile")
        self.table.selectionModel().selectionChanged.connect(self._sel)
        self.table.activated.connect(lambda ix: self.main.open_selected())
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.main.context_menu(self.selected_nodes(), self.table.viewport().mapToGlobal(pos)))
        self.empty = label("The pile is empty. Mark files with X – in the overview, in duplicates or "
                           "in large files.", "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        top = QWidget()
        top.setLayout(hbox(vbox(self.total, self.total_sub, spacing=0), None, margins=(22, 0, 22, 10)))
        lay.addWidget(top)
        body = QWidget()
        body.setLayout(vbox(self.empty, self.table, margins=(12, 0, 12, 10)))
        lay.addWidget(body, 1)
        main.pile.changed.connect(self.reload)
        self.reload()

    def main_view(self):
        return self.table

    def on_show(self):
        self.main.pile.prune()
        self.reload()

    def reload(self):
        nodes = []
        for p in list(self.main.pile.items):
            n = self.main.node_for_path(p)
            if n is not None:
                nodes.append(n)
        self.model.set_rows(nodes)
        total = self.main.pile.total
        self.total.setText(fmt.size(total))
        self.total_sub.setText(f"{len(nodes)} items on the pile" if nodes else "")
        has = bool(nodes)
        self.empty.setVisible(not has)
        self.table.setVisible(has)
        for b in (self.btn_delete, self.btn_clear):
            b.setEnabled(has)

    def _sel(self, *_):
        nodes = selected_nodes(self.table)
        if nodes:
            self.main.inspect(nodes[0], len(nodes))

    def _goto(self):
        nodes = selected_nodes(self.table)
        if nodes and nodes[0].parent is not None:
            self.main.goto_node(nodes[0].parent, select=nodes[0])

    def selected_nodes(self):
        return selected_nodes(self.table)

    def delete_all(self):
        paths = list(self.main.pile.items)
        if paths:
            self.main.delete_paths(paths, confirm=False)   # the pile is the confirmation

    def clear(self):
        items = list(self.main.pile.items.items())
        self.main.pile.clear()
        if items:
            self.main.record("pile_remove", items, f"Clear the discard pile ({len(items)} items)")
        self.main.toast("Discard pile cleared – nothing was deleted", "info", "Undo", self.main.undo)

    def handle_key(self, key, mods, text):
        if key == Qt.Key_Delete and mods & Qt.ShiftModifier:
            self.delete_all()
            return True
        return False


# ============================================================================ Shelf
class ShelfPage(Page):
    title = "Shelf"
    uses_inspector = True

    def __init__(self, main):
        super().__init__(main)
        self.header = PageHeader("Shelf", "Collect files from anywhere with S, then copy or move them all into the "
                                 "folder you are in (Ctrl+Shift+V there), or pack them into one zip.", "shelf")
        self.btn_copy = button("Copy Here", "copy", "primary", "Ctrl+Shift+V", on_click=lambda: self.main.shelf_here(False))
        self.btn_move = button("Move Here", "sort", tip="Move everything on the shelf into the current folder",
                               on_click=lambda: self.main.shelf_here(True))
        self.btn_zip = button("Zip", "archive", tip="Pack everything on the shelf into one zip in the current folder",
                              on_click=self.main.shelf_zip)
        self.btn_remove = button("Remove", "x", tip="Take the selected items off the shelf", shortcut="Del",
                                 on_click=self.remove_selected)
        self.btn_clear = button("Clear", None, tip="Take everything off the shelf (nothing is deleted)",
                                on_click=self.clear)
        for b in (self.btn_clear, self.btn_remove, self.btn_zip, self.btn_move, self.btn_copy):
            self.header.actions.addWidget(b)
        self.dest = label("", "Muted")
        self.model = NodeTableModel(["name", "size", "kind", "location"], None)
        self.proxy = NodeProxy()
        self.proxy.setSourceModel(self.model)
        self.table = make_table(self.model, self.proxy)
        self.table.setSortingEnabled(False)
        self.table.selectionModel().selectionChanged.connect(self._sel)
        self.table.activated.connect(lambda ix: self.main.open_selected())
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.main.context_menu(self.selected_nodes(), self.table.viewport().mapToGlobal(pos)))
        self.empty = label("The shelf is empty. Select files anywhere and press S to put them here.", "Muted",
                           wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        top = QWidget()
        top.setLayout(hbox(self.dest, None, margins=(22, 0, 22, 10)))
        lay.addWidget(top)
        body = QWidget()
        body.setLayout(vbox(self.empty, self.table, margins=(12, 0, 12, 10)))
        lay.addWidget(body, 1)
        main.shelf.changed.connect(self.reload)
        self.reload()

    def main_view(self):
        return self.table

    def on_show(self):
        self.main.shelf.prune()
        self.reload()

    def reload(self):
        nodes = [n for n in (self.main.node_for_path(p) for p in list(self.main.shelf.items)) if n is not None]
        self.model.set_rows(nodes)
        has = bool(nodes)
        self.empty.setVisible(not has)
        self.table.setVisible(has)
        for b in (self.btn_copy, self.btn_move, self.btn_zip, self.btn_remove, self.btn_clear):
            b.setEnabled(has)
        here = self.main.shelf_target()
        self.dest.setText(f"{len(nodes)} items · {fmt.size(sum(n.size for n in nodes))}   ·   "
                          f"“Here” is {fmt.home_short(here) if here else '— (open a folder first)'}" if has else "")

    def _sel(self, *_):
        nodes = selected_nodes(self.table)
        if nodes:
            self.main.inspect(nodes[0], len(nodes))

    def selected_nodes(self):
        return selected_nodes(self.table)

    def remove_selected(self):
        paths = [self.model.path_of(n) for n in self.selected_nodes()]
        if paths:
            self.main.shelf.remove(paths)
            self.main.record("shelf_remove", paths, f"Take {len(paths)} item(s) off the shelf")

    def clear(self):
        items = list(self.main.shelf.items)
        self.main.shelf.clear()
        if items:
            self.main.record("shelf_remove", items, f"Clear the shelf ({len(items)} items)")
        self.main.toast("Shelf cleared – nothing was deleted", "info", "Undo", self.main.undo, ms=3000)

    def handle_key(self, key, mods, text):
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and not mods:
            self.remove_selected()
            return True
        return False


# ============================================================================ Network
class NetworkPage(Page):
    title = "Network"

    def __init__(self, main):
        super().__init__(main)
        from ..core import devices, gdrive
        from .state import places_store
        self.devices = devices
        self.gdrive = gdrive
        self.store = places_store()
        self.task = None
        self.signin = None          # the Google sign-in in progress
        self.header = PageHeader("Network", "Mounted network locations, your Google Drives, file servers found on "
                                 "your network, and connecting to a server.", "globe")
        self.btn_refresh = button("Search again", "refresh", shortcut="R", on_click=self.refresh)
        self.btn_gdrive = button("Add Google Drive …", "cloud", shortcut="G", on_click=self.add_gdrive)
        self.spinner = Spinner()
        self.spinner.hide()
        self.header.actions.addWidget(self.spinner)
        self.header.actions.addWidget(self.btn_gdrive)
        self.header.actions.addWidget(self.btn_refresh)

        self.url = QLineEditWithEnter(self.connect)
        self.url.setPlaceholderText("smb://server/share   ·   sftp://user@host/path")
        self.btn_connect = button("Connect", "link", "primary", "Enter", on_click=self.connect)
        self.banner = QFrame()
        self.banner.setObjectName("Banner")
        self.banner_text = label("", "Muted", wrap=True)
        self.banner_cmd = label("sudo pacman -S gvfs gvfs-smb sshfs", "Code", sel=True)
        self.banner_copy = button("Copy", "copy", on_click=lambda: (
            QGuiApplication.clipboard().setText(self.banner_cmd.text()),
            self.main.toast("Command copied – paste it into a terminal", "ok")))
        bi = QLabel()
        bi.setPixmap(icons.pixmap("info", theme.WARN, 20, 2))
        self.banner.setLayout(hbox(bi, vbox(self.banner_text, hbox(self.banner_cmd, self.banner_copy, None)),
                                   spacing=12, margins=(14, 12, 14, 12)))
        self.banner.layout().setAlignment(bi, Qt.AlignTop)

        self.tree = make_tree(["Location", "Type", "Address"], [110, 260])
        self.tree.itemActivated.connect(lambda it, _c: self._activate(it))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.status = label("", "Muted")

        body = QWidget()
        body.setLayout(vbox(self.banner, hbox(self.url, self.btn_connect), self.status, self.tree,
                            spacing=10, margins=(22, 0, 22, 14)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(body, 1)
        self._services = []
        self._need_rclone = False   # you tried to use Google Drive without rclone: say how to install it
        self._mounting = set()      # remotes being mounted right now (a second click must not mount again)
        self.store.changed.connect(lambda: self.isVisible() and self._fill())

    def main_view(self):
        return self.tree

    def focus_filter(self):
        self.url.setFocus()
        self.url.selectAll()

    def on_show(self):
        self._update_banner()
        self._fill()
        if self.task is None and not self._services:
            self.refresh()

    def _update_banner(self):
        caps = self.devices.can_mount_network()
        texts, pkgs = [], []
        if not (caps["gio"] or caps["sshfs"]):
            texts.append("Atlas can list servers on your network, but to open network shares it needs the GVFS "
                         "backends (SMB/Windows shares, SFTP, WebDAV) or sshfs.")
            pkgs += ["gvfs", "gvfs-smb", "sshfs"]
        if (self._need_rclone or self.store.clouds) and not self.gdrive.available():
            texts.append("Google Drive needs rclone.")
            pkgs.append("rclone")
        self.banner.setVisible(bool(pkgs))
        self.banner_text.setText(" ".join(texts) + " Install once:")
        self.banner_cmd.setText("sudo pacman -S " + " ".join(pkgs))

    def refresh(self):
        if self.task is not None:
            return
        self.spinner.start()
        self.status.setText("Looking for file servers on your network …")

        def work(progress=None, cancel=None):
            return self.devices.discover()

        def done(services):
            self.task = None
            self.spinner.stop()
            self._services = services
            self._fill()
        self.task = run_task(work, on_done=done, on_fail=lambda m: (setattr(self, "task", None), self.spinner.stop()))

    def _fill(self):
        self.tree.clear()
        bold = QFont(theme.FONT)
        bold.setWeight(QFont.DemiBold)
        all_mounts = self.devices.network_mounts()
        clouds = {c["path"] for c in self.store.clouds}
        mounts = [m for m in all_mounts if m[0] not in clouds]
        sec1 = QTreeWidgetItem(["Mounted", "", ""])
        sec1.setFont(0, bold)
        sec1.setFlags(Qt.ItemIsEnabled)
        for mp, fs, src in mounts:
            it = QTreeWidgetItem([os.path.basename(mp) or mp, fs, src])
            it.setIcon(0, icons.icon("server", theme.ACCENT, 16))
            it.setData(0, Qt.UserRole, ("path", mp))
            sec1.addChild(it)
        if not mounts:
            e = QTreeWidgetItem(["Nothing mounted", "", ""])
            e.setForeground(0, QBrush(QColor(theme.TEXT3)))
            e.setFlags(Qt.ItemIsEnabled)
            sec1.addChild(e)
        sec2 = QTreeWidgetItem(["On your network", "", ""])
        sec2.setFont(0, bold)
        sec2.setFlags(Qt.ItemIsEnabled)
        kinds = {"smb": "Windows share (SMB)", "sftp": "SSH / SFTP", "nfs": "NFS", "web": "WebDAV", "other": "Other"}
        for s in self._services:
            it = QTreeWidgetItem([s.name, kinds.get(s.kind, s.kind), s.url])
            it.setIcon(0, icons.icon("server", theme.TEXT2, 16))
            it.setData(0, Qt.UserRole, ("url", s.url))
            sec2.addChild(it)
        if not self._services:
            e = QTreeWidgetItem(["No file servers found" if self.task is None else "Searching …", "", ""])
            e.setForeground(0, QBrush(QColor(theme.TEXT3)))
            e.setFlags(Qt.ItemIsEnabled)
            sec2.addChild(e)
        sec3 = QTreeWidgetItem(["Google Drive", "", ""])
        sec3.setFont(0, bold)
        sec3.setFlags(Qt.ItemIsEnabled)
        on = {mp for mp, fs, _ in all_mounts if fs == "fuse.rclone"}
        for c in self.store.clouds:
            it = QTreeWidgetItem([c["remote"], "Connected" if c["path"] in on else "Not connected",
                                  fmt.home_short(c["path"]) + (" · connects when Atlas starts" if c["auto"] else "")])
            it.setIcon(0, icons.icon("cloud", theme.ACCENT if c["path"] in on else theme.TEXT2, 16))
            it.setData(0, Qt.UserRole, ("cloud", c["remote"]))
            it.setToolTip(0, "Enter: open · right-click: connect, disconnect, remove")
            sec3.addChild(it)
        if not self.store.clouds:
            e = QTreeWidgetItem(["Add Google Drive … (G) – sign in with Google in your browser", "", ""])
            e.setForeground(0, QBrush(QColor(theme.TEXT3)))
            e.setData(0, Qt.UserRole, ("add", ""))
            sec3.addChild(e)
        self.tree.addTopLevelItem(sec1)
        self.tree.addTopLevelItem(sec3)
        self.tree.addTopLevelItem(sec2)
        sec1.setExpanded(True)
        sec2.setExpanded(True)
        sec3.setExpanded(True)
        n = len(self._services)
        self.status.setText(f"{len(mounts)} mounted · {n} file server{'s' if n != 1 else ''} found")
        first = sec1.child(0) if mounts else (sec2.child(0) if self._services else None)
        if first is not None:
            self.tree.setCurrentItem(first)

    def _activate(self, it):
        data = it.data(0, Qt.UserRole)
        if not data:
            return
        kind, val = data
        if kind == "path":
            self.main.goto_path(val)
        elif kind == "cloud":
            self.mount_cloud(val)
        elif kind == "add":
            self.add_gdrive()
        else:
            self.url.setText(val)
            self.url.setFocus()
            self.url.end(False)

    def connect(self):
        url = self.url.text().strip()
        if not url:
            self.url.setFocus()
            return
        if "://" not in url:
            url = "smb://" + url.lstrip("/")
        self.status.setText(f"Connecting to {url} …")
        self.spinner.start()

        def work(progress=None, cancel=None):
            return self.devices.connect(url)

        def done(path):
            from .state import places_store
            self.spinner.stop()
            places_store().add_server(url)      # it shows up under NETWORK in the sidebar
            self.main.refresh_drives()
            self._fill()
            self.main.goto_path(path)

        def fail(msg):
            self.spinner.stop()
            self.status.setText(msg)
            self.main.toast(msg, "error", ms=7000)
        run_task(work, on_done=done, on_fail=fail)

    # ------------------------------------------------------------ Google Drive
    def _rclone_missing(self) -> bool:
        if self.gdrive.available():
            return False
        self._need_rclone = True
        self._update_banner()
        self.main.toast(f"Google Drive needs rclone – install it once:  {self.gdrive.INSTALL}", "error", ms=8000)
        return True

    def _cloud_mounted(self, path: str) -> bool:
        return any(mp == path and fs == "fuse.rclone" for mp, fs, _ in self.devices.network_mounts())

    def add_gdrive(self):
        if self.signin is not None:
            self.signin.cancel()
            return
        if self._rclone_missing():
            return
        names = {c["remote"] for c in self.store.clouds}
        dlg = AddGoogleDriveDialog(self, names)
        if not dlg.exec():
            return
        name, path, auto, cid, secret = dlg.values()
        self.spinner.start()
        self.btn_gdrive.setText("Cancel sign-in")
        self.status.setText("Sign in with Google in your browser and allow access – Atlas waits here …")

        def finish():
            self.signin = None
            self.spinner.stop()
            self.btn_gdrive.setText("Add Google Drive …")

        def done(_):
            finish()
            self.store.add_cloud(name, path, auto)
            self.mount_cloud(name)

        def fail(msg):
            finish()
            msg = "Sign-in cancelled" if msg == "cancelled" else msg
            self.status.setText(msg)
            self.main.toast(f"Could not add Google Drive: {msg}", "error", ms=8000)
        self.signin = run_task(lambda progress=None, cancel=None: self.gdrive.add(name, cancel, cid, secret),
                               on_done=done, on_fail=fail)

    def mount_cloud(self, remote: str, open_after: bool = True):
        c = self.store.cloud(remote)
        if c is None or remote in self._mounting or self._rclone_missing():
            return
        if self._cloud_mounted(c["path"]):
            if open_after:
                self.main.goto_path(c["path"])
            return
        self.status.setText(f"Connecting {remote} …")
        self.spinner.start()
        self._mounting.add(remote)

        def done(_):
            self._mounting.discard(remote)
            self.spinner.stop()
            self.main.refresh_drives()
            self._fill()
            if open_after:
                self.main.goto_path(c["path"])

        def fail(msg):
            self._mounting.discard(remote)
            self.spinner.stop()
            self.status.setText(f"{remote}: {msg}")
            self.main.toast(f"Could not connect {remote}: {msg}", "error", ms=8000)
        run_task(lambda **_: self.gdrive.mount(remote, c["path"]), on_done=done, on_fail=fail)

    def automount(self):
        """At start: connect the Google Drives you marked “Connect when Atlas starts”."""
        auto = [c for c in self.store.clouds if c["auto"]]
        if auto and not self._rclone_missing():
            for c in auto:
                self.mount_cloud(c["remote"], open_after=False)

    def unmount_cloud(self, remote: str):
        c = self.store.cloud(remote)
        if c is not None and self._cloud_mounted(c["path"]):
            self.main.disconnect_network(c["path"], "fuse.rclone")

    def remove_cloud(self, remote: str):
        c = self.store.cloud(remote)
        if c is None or not self.main.confirm(
                f"Remove {remote}?", "Atlas disconnects it and deletes rclone's sign-in for this Google account. "
                "Your files on Google Drive are not touched.", "Remove"):
            return
        mounted = self._cloud_mounted(c["path"])
        if mounted:
            self.main._release_path(c["path"])

        def work(progress=None, cancel=None):
            if mounted:
                self.devices.unmount_network(c["path"], "fuse.rclone")
            if self.gdrive.available() and remote in self.gdrive.remotes():
                self.gdrive.remove(remote)
            try:
                os.rmdir(c["path"])     # only if empty – never deletes files
            except OSError:
                pass

        def done(_):
            self.store.remove_cloud(remote)
            self.main.refresh_drives()
            self._fill()
            self.main.toast(f"{remote} removed – your files on Google Drive are untouched", "ok")
        run_task(work, on_done=done,
                 on_fail=lambda m: self.main.toast(f"Could not remove {remote}: {m}", "error", ms=8000))

    def _menu(self, pos):
        it = self.tree.itemAt(pos)
        data = it.data(0, Qt.UserRole) if it is not None else None
        m = QMenu(self)
        if data and data[0] == "cloud":
            remote = data[1]
            c = self.store.cloud(remote)
            if self._cloud_mounted(c["path"]):
                m.addAction(icons.icon("folder"), "Open", lambda: self.mount_cloud(remote))
                m.addAction(icons.icon("eject"), "Disconnect", lambda: self.unmount_cloud(remote))
            else:
                m.addAction(icons.icon("link"), "Connect", lambda: self.mount_cloud(remote))
            a = m.addAction("Connect When Atlas Starts")
            a.setCheckable(True)
            a.setChecked(c["auto"])
            a.toggled.connect(lambda on: self.store.set_cloud_auto(remote, on))
            m.addSeparator()
            m.addAction(icons.icon("x"), "Remove Google Drive …", lambda: self.remove_cloud(remote))
        else:
            m.addAction(icons.icon("cloud"), "Add Google Drive …", self.add_gdrive)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def handle_key(self, key, mods, text):
        if text == "r":
            self.refresh()
            return True
        if text == "g":
            self.add_gdrive()
            return True
        if key == Qt.Key_Delete and not mods:
            it = self.tree.currentItem()
            data = it.data(0, Qt.UserRole) if it is not None else None
            if data and data[0] == "cloud":
                self.remove_cloud(data[1])
                return True
        return False


class AddGoogleDriveDialog(QDialog):
    """Name, folder and “connect at start” for a new Google Drive. The sign-in itself happens in the browser."""

    def __init__(self, parent, taken: set[str]):
        super().__init__(parent)
        self.setWindowTitle("Add Google Drive")
        name = "Google Drive"
        n = 2
        while name in taken:
            name = f"Google Drive {n}"
            n += 1
        self.name = _QLineEdit(name)
        self.path = _QLineEdit()
        self._auto_path = True
        self.name.textChanged.connect(self._name_changed)
        self.path.textEdited.connect(lambda _: setattr(self, "_auto_path", False))
        self._name_changed(name)
        pick = button("Choose …", "folder", on_click=self._pick)
        self.auto = QCheckBox("Connect when Atlas starts")
        self.auto.setChecked(True)
        self.cid = _QLineEdit()
        self.cid.setPlaceholderText("optional – faster: your own Google client ID")
        self.secret = _QLineEdit()
        self.secret.setPlaceholderText("client secret for that ID")
        self.secret.setEchoMode(_QLineEdit.Password)
        self.error = label("", "Muted", wrap=True)
        self.taken = taken
        ok = button("Sign in with Google …", "cloud", "primary", on_click=self._ok)
        ok.setDefault(True)
        cancel = button("Cancel", on_click=self.reject)
        self.setLayout(vbox(
            label("Your browser opens Google's sign-in. Allow access there, then the drive appears as a folder. "
                  "rclone keeps the sign-in; Atlas never sees your password.", "Muted", wrap=True),
            label("Name"), self.name, label("Folder"), hbox(self.path, pick), self.auto,
            label("Own client ID (rclone's shared one is slow and being retired – see the README)", "Muted",
                  wrap=True), self.cid, self.secret, self.error,
            hbox(None, cancel, ok), spacing=8, margins=(18, 16, 18, 16)))
        self.resize(480, self.sizeHint().height())

    def _name_changed(self, name):
        if self._auto_path:
            self.path.setText(os.path.join(os.path.expanduser("~"), re.sub(r"[^\w.-]", "", name) or "GoogleDrive"))

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Folder for the drive", os.path.expanduser("~"))
        if d:
            self.path.setText(d)
            self._auto_path = False

    def values(self):
        return self.name.text().strip(), os.path.abspath(os.path.expanduser(self.path.text().strip())), \
            self.auto.isChecked(), self.cid.text().strip(), self.secret.text().strip()

    def _ok(self):
        from ..core import gdrive
        name, path, *_ = self.values()
        if not gdrive.NAME_RE.match(name):
            self.error.setText("Use letters, digits, spaces and . _ - + @ for the name.")
        elif name in self.taken:
            self.error.setText(f"There already is a drive called “{name}”.")
        elif os.path.isdir(path) and os.listdir(path):
            self.error.setText("That folder isn't empty – pick an empty or new folder.")
        elif os.path.exists(path) and not os.path.isdir(path):
            self.error.setText("That's a file – pick a folder.")
        elif bool(self.cid.text().strip()) != bool(self.secret.text().strip()):
            self.error.setText("Enter both the client ID and its secret – or neither.")
        else:
            self.accept()


from PySide6.QtWidgets import QLineEdit as _QLineEdit


class QLineEditWithEnter(_QLineEdit):
    def __init__(self, on_enter):
        super().__init__()
        self._on_enter = on_enter

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._on_enter()
            return
        if e.key() == Qt.Key_Escape:
            self.clearFocus()
            self.parentWidget().setFocus()
            return
        super().keyPressEvent(e)
