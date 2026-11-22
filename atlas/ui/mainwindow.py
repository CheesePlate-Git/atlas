"""Main window: layout, navigation, file actions and the global keyboard router."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QEvent, QFileSystemWatcher, QMimeData, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (QSizePolicy, QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QStackedWidget, QTextEdit, QVBoxLayout, QWidget)

from ..core import fileops, fmt, model as M, organizer
from ..core.model import Node
from . import icons, theme
from .dialogs import Command, CommandPalette, HelpDialog, QuickLook
from .openwith import OpenWithDialog
from .settings_view import SettingsView
from . import ipc
from .explorer import ExplorerPage
from .inspector import Inspector
from .pages import CleanupPage, DuplicatesPage, LargeOldPage, NetworkPage, OrganizerPage, PilePage, VirusPage
from .sidebar import Sidebar
from .state import Pile, settings
from .widgets import Toast, button, icon_button, label, run_task, Spinner

VIEW_NAMES = ["Overview", "Clean Up", "Duplicates", "Large & Unused", "Sort Downloads", "Virus Scan", "Discard Pile",
              "Network"]


class Workspace:
    """One scanned location: its live scan job, finished result and search index."""

    def __init__(self, path: str):
        self.path = path
        self.reset()
        self.last_used = time.time()

    def reset(self):
        self.job = M.ScanJob(self.path)
        self.task = None
        self.info: M.ScanResult | None = None
        self.index = None
        self.complete = False
        self.then_select = None

    @property
    def root(self):
        return self.info.root if self.info is not None else self.job.root


class SearchButton(QPushButton):
    """The search pill in the top bar; shortens its text when there's little room."""

    def __init__(self):
        super().__init__()
        self.kbd = None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        self.setText("  Search or run a command …" if w >= 290 else ("  Search …" if w >= 170 else ""))
        if self.kbd is not None:
            self.kbd.setVisible(w >= 150)


class KeyRouter(QObject):
    """Application-wide key handling so every action works from the keyboard."""

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.chord_timer = QTimer(self, singleShot=True, interval=900, timeout=self._clear_chord)

    def _clear_chord(self):
        self.win.chord = None
        self.win.set_chord_hint("")

    def eventFilter(self, obj, e):
        if e.type() != QEvent.KeyPress:
            return False
        win = self.win
        if QApplication.activeWindow() is not win or QApplication.activeModalWidget() is not None:
            return False
        if win.overlay_open():
            return False
        fw = QApplication.focusWidget()
        if obj is not fw and fw is not None:
            return False
        try:
            return win.handle_key(e, fw)
        except Exception:  # noqa: BLE001 - never let a key handler kill the app
            import traceback
            traceback.print_exc()
            return False


def is_text_input(w) -> bool:
    if w is None:
        return False
    if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return not (isinstance(w, (QTextEdit, QPlainTextEdit)) and w.isReadOnly())
    if isinstance(w, QComboBox) and w.isEditable():
        return True
    return False


class MainWindow(QMainWindow):
    def __init__(self, start_path=None):
        super().__init__()
        self.setWindowTitle("Atlas")
        self.resize(1440, 900)
        self.settings = settings()
        self.pile = Pile()
        self.workspaces: dict[str, Workspace] = {}
        self.ws: Workspace | None = None
        self.live_timer = QTimer(self, interval=600, timeout=self._live_tick)
        self.dup_groups = []
        self.clipboard_paths: list[str] = []
        self.clipboard_move = False
        self.undo_stack: list = []
        self.current_view = 0
        self.chord = None

        # ---------------------------------------------------------------- layout
        self.sidebar = Sidebar()
        self.sidebar.placeActivated.connect(lambda p: self.goto_path(p, prefer_root=True))
        self.sidebar.viewActivated.connect(self.switch_view)
        self.sidebar.deviceActivated.connect(self.open_device)
        self.sidebar.deviceAction.connect(self.device_action)
        self.sidebar.devices.ejectClicked.connect(self._eject_item)
        self._drive_sig = None
        self.refresh_drives()
        self.drive_timer = QTimer(self, interval=4000, timeout=self.refresh_drives)
        self.drive_timer.start()

        self.inspector = Inspector(self)

        self.explorer = ExplorerPage(self)
        self.pages = [self.explorer, CleanupPage(self), DuplicatesPage(self), LargeOldPage(self),
                      OrganizerPage(self), VirusPage(self), PilePage(self), NetworkPage(self)]
        (self.cleanup_page, self.dup_page, self.large_page, self.org_page, self.virus_page, self.pile_page,
         self.network_page) = self.pages[1:]
        self.stack = QStackedWidget()
        for p in self.pages:
            self.stack.addWidget(p)

        # top bar
        self.btn_sidebar = icon_button("sidebar", "Toggle sidebar (Ctrl+B)", self.toggle_sidebar)
        self.btn_back = icon_button("left", "Back (Alt+←)", lambda: self.explorer.go_back())
        self.btn_fwd = icon_button("right", "Forward (Alt+→)", lambda: self.explorer.go_forward())
        self.view_title = QLabel("Atlas")
        self.view_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.chord_lbl = label("", "Kbd")
        self.chord_lbl.hide()
        self.search_btn = SearchButton()
        self.search_btn.setProperty("variant", "search")
        self.search_btn.setIcon(icons.icon("search", theme.TEXT3, 14))
        self.search_btn.setMinimumWidth(130)
        self.search_btn.setMaximumWidth(380)
        self.search_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search_btn.setFocusPolicy(Qt.NoFocus)
        self.search_btn.setCursor(Qt.PointingHandCursor)
        self.search_btn.clicked.connect(lambda: self.palette.open())
        kb = label("Ctrl K", "Kbd")
        self.search_btn.kbd = kb
        sl = QHBoxLayout(self.search_btn)
        sl.setContentsMargins(0, 0, 8, 0)
        sl.addStretch(1)
        sl.addWidget(kb)
        self.scan_spinner = Spinner(clickable=True)
        self.scan_spinner.clicked.connect(self.scan_menu)
        self.busy_spinner = Spinner()
        self.busy_spinner.hide()
        self.scan_spinner.hide()
        self.btn_rescan = icon_button("refresh", "Rescan (Ctrl+R)", self.rescan)
        self.btn_treemap = icon_button("treemap", "Toggle treemap (T)", self.toggle_treemap, checkable=True)
        self.btn_inspector = icon_button("inspector", "Toggle details panel (I)", self.toggle_inspector, checkable=True)
        self.btn_help = icon_button("keyboard", "Keyboard shortcuts (?)", self.show_help)
        self.btn_settings = icon_button("settings", "Settings (Ctrl+,)", self.show_settings)
        top = QFrame()
        top.setObjectName("TopBar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(10, 7, 10, 7)
        tl.setSpacing(4)
        for w in (self.btn_sidebar, self.btn_back, self.btn_fwd):
            tl.addWidget(w)
        tl.addSpacing(8)
        tl.addWidget(self.view_title)
        tl.addSpacing(8)
        tl.addWidget(self.chord_lbl)
        tl.addStretch(1)
        tl.addWidget(self.search_btn, 6)
        tl.addStretch(1)
        tl.addWidget(self.scan_spinner)
        tl.addWidget(self.busy_spinner)
        for w in (self.btn_rescan, self.btn_treemap, self.btn_inspector, self.btn_help, self.btn_settings):
            tl.addWidget(w)

        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(top)
        content = QHBoxLayout()
        content.setSpacing(0)
        content.addWidget(self.stack, 1)
        content.addWidget(self.inspector)
        cl.addLayout(content, 1)

        # let the window get narrow (tiling at half screen): pages may squeeze, the window must not overflow
        for p in self.pages:
            p.setMinimumWidth(320)
        self.setMinimumSize(560, 420)
        root = QWidget()
        rl = QHBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(self.sidebar)
        rl.addWidget(center, 1)
        self.setCentralWidget(root)

        self.toast_w = Toast(self)
        self.palette = CommandPalette(self)
        self.quicklook = QuickLook(self)
        self.help = HelpDialog(self)
        self.open_with = OpenWithDialog(self)
        self.settings_view = SettingsView(self)
        self.settings_view.changed.connect(self.apply_setting)
        self._setup_dnd()

        # restore toggles
        self.inspector_on = self.settings.value("inspector", True, type=bool)
        self.treemap_on = self.settings.value("treemap", True, type=bool)
        self.sidebar.setVisible(self.settings.value("sidebar", True, type=bool))
        self.btn_inspector.setChecked(self.inspector_on)
        self.btn_treemap.setChecked(self.treemap_on)
        self.explorer.treemap.setVisible(self.treemap_on)
        self.explorer.treemap.content_preview = self.settings.value("content_preview", True, type=bool)

        self.pile.changed.connect(self._pile_changed)
        self._pile_changed()

        self.router = KeyRouter(self)
        QApplication.instance().installEventFilter(self.router)

        # auto sorting of downloads
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self.autosort_timer.start())
        self.autosort_timer = QTimer(self, singleShot=True, interval=45_000, timeout=self._autosort)
        self.set_autosort(self.settings.value("sort/auto", False, type=bool), quiet=True)

        self.switch_view(0)
        select = None
        if start_path and os.path.exists(start_path) and not os.path.isdir(start_path):
            select = start_path
            start_path = os.path.dirname(start_path)
        start = start_path or self.settings.value("last_root", os.path.expanduser("~"))
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        QTimer.singleShot(50, lambda: self.start_scan(start, then_select=select))

    # ================================================================== scanning (one workspace per location)
    MAX_WORKSPACES = 5

    @property
    def tree(self):
        return self.ws.root if self.ws is not None else None

    @tree.setter
    def tree(self, root):
        if self.ws is not None:
            self.ws.job.root = root
            if self.ws.info is not None:
                self.ws.info.root = root

    @property
    def scan_info(self):
        if self.ws is None:
            return None
        return self.ws.info if self.ws.info is not None else self.ws.job.result()

    @property
    def search_index(self):
        return self.ws.index if self.ws is not None else None

    @search_index.setter
    def search_index(self, idx):
        if self.ws is not None:
            self.ws.index = idx

    @property
    def scan_task(self):
        return self.ws.task if self.ws is not None else None

    def scanning_workspaces(self):
        return [w for w in self.workspaces.values() if w.task is not None]

    def start_scan(self, path, then_select: str | None = None, activate=True):
        """(Re)scan a location in the background. Other running scans keep going."""
        path = os.path.abspath(os.path.expanduser(path))
        ws = self.workspaces.get(path)
        if ws is not None and ws.task is not None:
            if activate:
                self.activate(ws, then_select)
            return
        if ws is None:
            ws = Workspace(path)
            self.workspaces[path] = ws
            self._evict_workspaces()
        else:
            ws.reset()
        ws.then_select = then_select
        task = run_task(M.scan, path, job=ws.job)
        ws.task = task
        task.done.connect(lambda res, w=ws, t=task: self._scan_done(w, t, res))
        task.failed.connect(lambda msg, w=ws, t=task: self._scan_failed(w, t, msg))
        self.live_timer.start()
        self.update_scan_ui()
        if activate:
            self.activate(ws, then_select)

    def _evict_workspaces(self):
        while len(self.workspaces) > self.MAX_WORKSPACES:
            idle = [w for w in self.workspaces.values() if w.task is None and w is not self.ws]
            if not idle:
                return
            old = min(idle, key=lambda w: w.last_used)
            del self.workspaces[old.path]

    def activate(self, ws: "Workspace", select_path: str | None = None):
        """Show a workspace (finished, partial or still scanning)."""
        switching = ws is not self.ws
        self.ws = ws
        ws.last_used = time.time()
        self.settings.setValue("last_root", ws.path)
        self.sidebar.set_active_place(ws.path)
        if self.current_view != 0:
            self.switch_view(0)
        if switching:
            self.explorer.node = None
            self.explorer.back_stack.clear()
            self.explorer.fwd_stack.clear()
            self.dup_groups = []
            for p in self.pages:
                p.on_tree_changed()
        self.explorer.treemap.live = ws.task is not None
        if ws.root is None:
            self.explorer.treemap.set_message(f"Scanning {self.place_label_path(ws.path)} …", fmt.home_short(ws.path))
        else:
            self.explorer.treemap.set_message(None)
            if switching or self.explorer.node is None:
                self.explorer.on_tree_changed()
            target = ws.root.find(select_path) if select_path else None
            if target is not None:
                self.goto_node(target if target.is_dir else target.parent,
                               select=None if target.is_dir else target, switch=False)
        self.update_scan_ui()
        self.update_nav_buttons()

    def _live_tick(self):
        """While scans run: show what has been found so far and keep the scan bar current."""
        ws = self.ws
        if ws is not None and ws.task is not None and ws.root is not None:
            if self.explorer.node is None:
                self.explorer.treemap.set_message(None)
                self.explorer.on_tree_changed()
            elif self.current_view == 0:
                self.explorer.live_refresh()
        self.update_scan_ui()
        if not self.scanning_workspaces():
            self.live_timer.stop()

    def update_scan_ui(self):
        running = self.scanning_workspaces()
        if running:
            self.scan_spinner.start()
            self.scan_spinner.setToolTip("Scanning: " + ", ".join(self.place_label_path(w.path) for w in running)
                                         + "\nClick to cancel or switch")
        else:
            self.scan_spinner.stop()
        ws = self.ws
        if ws is not None and ws.task is not None:
            root = ws.root
            size = fmt.size(root.size) if root is not None else "—"
            self.explorer.show_scan_bar(f"Scanning {self.place_label_path(ws.path)} …  {fmt.num(ws.job.files)} files · "
                                        f"{size} so far", fmt.home_short(ws.job.current or ws.path))
        else:
            self.explorer.show_scan_bar(None)
        self.btn_rescan.setEnabled(ws is None or ws.task is None)

    def cancel_scan(self, ws: "Workspace | None" = None):
        ws = ws or self.ws
        if ws is not None and ws.task is not None:
            ws.task.cancel()

    def scan_menu(self):
        running = self.scanning_workspaces()
        if not running:
            return
        m = QMenu(self)
        for w in running:
            lbl = self.place_label_path(w.path)
            if w is not self.ws:
                m.addAction(icons.icon("right"), f"Show {lbl} ({fmt.num(w.job.files)} files so far)",
                            lambda w=w: self.activate(w))
            m.addAction(icons.icon("stop", theme.DANGER), f"Cancel scan of {lbl}", lambda w=w: self.cancel_scan(w))
        m.exec(self.scan_spinner.mapToGlobal(self.scan_spinner.rect().bottomLeft()))

    def _scan_failed(self, ws, task, msg):
        if ws.task is not task:
            return
        ws.task = None
        label_ = self.place_label_path(ws.path)
        if msg == "cancelled" and ws.root is not None:
            ws.info = ws.job.result()
            ws.complete = False
            self.toast(f"Scan of {label_} cancelled – showing the {fmt.num(ws.job.files)} files scanned so far",
                       "info", "Rescan", lambda: self.start_scan(ws.path), ms=6000)
        elif msg != "cancelled":
            self.toast(f"Scan of {label_} failed: {msg}", "error")
        if ws.root is None:
            self.workspaces.pop(ws.path, None)
            if ws is self.ws:
                self.ws = None
                self.explorer.treemap.set_message("Scan failed" if msg != "cancelled" else "Scan cancelled", msg)
        self._finish_ws(ws)

    def _scan_done(self, ws, task, res: M.ScanResult):
        if ws.task is not task:
            return
        ws.task = None
        ws.info = res
        ws.complete = True
        label_ = self.place_label_path(ws.path)
        if ws is self.ws:
            self.toast(f"Scan complete: {fmt.num(res.root.nfiles)} files, {fmt.size(res.root.size)} "
                       f"in {res.elapsed:.1f} s", "ok", ms=3000)
        else:
            self.toast(f"Background scan of {label_} complete ({fmt.size(res.root.size)})", "ok", "Open",
                       lambda: self.activate(ws), ms=6000)
        self._finish_ws(ws)

    def _finish_ws(self, ws):
        if ws is self.ws and ws.root is not None:
            self.explorer.treemap.live = False
            self.explorer.treemap.set_message(None)
            if self.explorer.node is None:
                self.explorer.on_tree_changed()
            else:
                self.explorer.live_refresh()
                self.explorer.update_stats()
            for p in self.pages:
                if p is not self.explorer:
                    p.on_tree_changed()
            if ws.then_select:
                t = ws.root.find(ws.then_select)
                ws.then_select = None
                if t is not None:
                    self.goto_node(t.parent if not t.is_dir else t, select=None if t.is_dir else t, switch=False)
            self.pile.prune()
        if ws.root is not None:
            run_task(M.SearchIndex, ws.root, on_done=lambda idx, w=ws: setattr(w, "index", idx) if idx.root is w.root else None)
        self.sidebar.refresh_disk()
        self.update_scan_ui()
        self.update_nav_buttons()

    def rescan(self):
        if self.ws is not None:
            self.start_scan(self.ws.path)
        else:
            self.start_scan(self.settings.value("last_root", os.path.expanduser("~")))

    # ================================================================== navigation
    def place_label_path(self, path):
        lbl = self.sidebar.place_label(path)
        if lbl:
            return lbl
        return os.path.basename(path.rstrip("/")) or "/"

    def place_label(self, node: Node):
        if node.parent is None:
            return self.place_label_path(node.name)
        return node.name

    def goto_node(self, node: Node, select: Node | None = None, switch=True):
        if node is None:
            return
        if switch and self.current_view != 0:
            self.switch_view(0)
        self.explorer.show_node(node, select=select)
        self.explorer.focus_main()
        if select is not None:
            self.explorer.select_node(select)

    def goto_path(self, path: str, prefer_root: bool = False):
        """Show a path: in the current scan, in another (finished or running) scan, or by scanning it."""
        path = os.path.abspath(os.path.expanduser(path))
        ws = self.workspaces.get(path)
        if ws is not None and ws.root is not None:
            if ws is not self.ws:
                self.activate(ws)
            else:
                self.goto_node(ws.root)
            return
        if self.tree is not None and not (prefer_root and os.path.isdir(path)):
            n = self.tree.find(path)
            if n is not None:
                self.goto_node(n if n.is_dir else n.parent, select=None if n.is_dir else n)
                return
        # another scan that contains the path (only finished ones when a location root was asked for)
        cands = [w for w in self.workspaces.values() if w.root is not None and w is not self.ws
                 and (path + "/").startswith(w.path.rstrip("/") + "/") and (w.complete or not prefer_root)]
        for w in sorted(cands, key=lambda w: -len(w.path)):
            n = w.root.find(path)
            if n is not None:
                self.activate(w)
                self.goto_node(n if n.is_dir else n.parent, select=None if n.is_dir else n)
                return
        if os.path.isdir(path):
            self.start_scan(path)
        elif os.path.exists(path):
            self.start_scan(os.path.dirname(path), then_select=path)
        else:
            self.toast(f"Not found: {path}", "error")

    def switch_view(self, idx: int):
        idx = max(0, min(idx, len(self.pages) - 1))
        self.current_view = idx
        self.stack.setCurrentIndex(idx)
        page = self.pages[idx]
        self.view_title.setText(VIEW_NAMES[idx])
        self.sidebar.set_active_view(idx)
        self._update_inspector_visibility()
        self.btn_treemap.setVisible(idx == 0)
        self.btn_back.setVisible(idx == 0)
        self.btn_fwd.setVisible(idx == 0)
        page.on_show()
        page.focus_main()
        if self.inspector.isVisible():
            nodes = page.selected_nodes()
            if nodes:
                self.inspect(nodes[0], len(nodes))
            elif idx == 0 and self.explorer.node is not None:
                self.inspect(self.explorer.node)

    def update_nav_buttons(self):
        self.btn_back.setEnabled(bool(self.explorer.back_stack))
        self.btn_fwd.setEnabled(bool(self.explorer.fwd_stack))

    def current_page(self):
        return self.pages[self.current_view]

    def inspect(self, node, count=1):
        if node is not None and self.inspector.isVisible():
            self.inspector.set_node(node, count)
        if self.quicklook.isVisible() and node is not None:
            self.quicklook.show_node(node)

    def node_for_path(self, path: str) -> Node | None:
        if self.tree is not None:
            n = self.tree.find(path)
            if n is not None:
                return n
        try:
            return M.stat_node(path)
        except OSError:
            return None

    # ================================================================== toggles
    COMPACT_INSPECTOR = 1150   # below this window width the details panel steps aside
    COMPACT_SIDEBAR = 820

    def _update_inspector_visibility(self):
        compact = self.width() < self.COMPACT_INSPECTOR and not getattr(self, "_insp_forced", False)
        self.inspector.setVisible(self.inspector_on and self.current_page().uses_inspector and not compact)

    def toggle_inspector(self):
        compact = self.width() < self.COMPACT_INSPECTOR
        if compact and not self.inspector.isVisible() and self.current_page().uses_inspector:
            self._insp_forced = True        # explicitly asked for it in a narrow window
            self.inspector_on = True
        else:
            self.inspector_on = not self.inspector_on
            self._insp_forced = self.inspector_on and compact
        self.settings.setValue("inspector", self.inspector_on)
        self.btn_inspector.setChecked(self.inspector_on)
        self._update_inspector_visibility()
        if self.inspector_on:
            nodes = self.current_page().selected_nodes()
            if nodes:
                self.inspector.set_node(nodes[0])
            elif self.explorer.node is not None:
                self.inspector.set_node(self.explorer.node)

    def toggle_treemap(self):
        self.treemap_on = not self.treemap_on
        self.settings.setValue("treemap", self.treemap_on)
        self.btn_treemap.setChecked(self.treemap_on)
        self.explorer.treemap.setVisible(self.treemap_on)
        self.explorer.treemap.content_preview = self.settings.value("content_preview", True, type=bool)

    def toggle_sidebar(self):
        on = not self.sidebar.isVisible()
        self.sidebar.setVisible(on)
        if self.width() < self.COMPACT_SIDEBAR:
            self._side_forced = on          # narrow window: temporary, don't change the saved choice
        else:
            self.settings.setValue("sidebar", on)

    def toggle_hidden(self):
        on = not self.explorer.show_hidden
        self.settings.setValue("show_hidden", on)
        self.explorer.set_show_hidden(on)
        self.toast("Showing hidden files" if on else "Hidden files are hidden", "info", ms=1800)

    def show_help(self):
        self.help.adjustSize()
        self.help.show()
        self.help.raise_()
        self.help.activateWindow()

    def set_chord_hint(self, text):
        self.chord_lbl.setText(text)
        self.chord_lbl.setVisible(bool(text))

    # ================================================================== toast / confirm
    def toast(self, text, kind="info", action_text=None, action=None, ms=4500):
        self.toast_w.show_message(text, kind, action_text, action, ms)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        if w >= self.COMPACT_INSPECTOR:
            self._insp_forced = False
        self._update_inspector_visibility()
        want_sidebar = self.settings.value("sidebar", True, type=bool)
        self.sidebar.setVisible(want_sidebar and (w >= self.COMPACT_SIDEBAR or getattr(self, "_side_forced", False)))
        self.view_title.setVisible(w >= 900)

        if self.toast_w.isVisible():
            self.toast_w._place()
        if self.palette.isVisible():
            self.palette.open(self.palette.edit.text())
        for ov in (self.open_with, self.settings_view):
            if ov.isVisible():
                ov.setGeometry(self.rect())

    def confirm(self, title, text, ok_text, permanent=False) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(f"<b>{title}</b>")
        box.setInformativeText(text)
        box.setIcon(QMessageBox.Warning if permanent else QMessageBox.Question)
        ok = box.addButton(ok_text, QMessageBox.DestructiveRole if permanent else QMessageBox.AcceptRole)
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        if permanent:
            ok.setProperty("variant", "danger")
            box.setDefaultButton(cancel)
            ok.setToolTip("Tab then Enter to confirm")
        else:
            ok.setProperty("variant", "primary")
            box.setDefaultButton(ok)
        box.exec()
        return box.clickedButton() is ok

    # ================================================================== selection helpers
    def selected(self) -> list[Node]:
        return self.current_page().selected_nodes()

    def selected_paths(self) -> list[str]:
        return [n.path() for n in self.selected()]

    def move_selection(self, delta):
        v = self.current_page().main_view()
        if v is None:
            return
        key = Qt.Key_Down if delta > 0 else Qt.Key_Up
        QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))

    # ================================================================== file actions
    def quick_look(self):
        nodes = self.selected()
        if not nodes:
            return
        if self.quicklook.isVisible():
            self.quicklook.close()
            return
        self.quicklook.show_node(nodes[0])
        self.quicklook.show()
        self.quicklook.raise_()
        self.quicklook.activateWindow()

    def open_paths(self, paths):
        for p in paths[:10]:
            fileops.open_default(p)

    def open_selected(self):
        nodes = self.selected()
        if len(nodes) == 1 and nodes[0].is_dir and self.current_view == 0:
            self.goto_node(nodes[0])
        else:
            self.open_paths([n.path() for n in nodes])

    def reveal_selected(self):
        """Show the item in its folder – inside Atlas, which is the file manager."""
        nodes = self.selected()
        if not nodes:
            return
        n = nodes[0]
        if self.tree is not None and n.root() is self.tree and n.parent is not None:
            self.goto_node(n.parent, select=n)
        else:
            self.goto_path(n.path())

    def open_with_selected(self):
        paths = self.selected_paths()
        if paths:
            self.open_with.open_for(paths)

    # ------------------------------------------------------------ drives
    def refresh_drives(self):
        from ..core import devices
        ds = devices.drives()
        sig = [(d.path, d.mountpoint, d.label) for d in ds]
        if sig != self._drive_sig:
            self._drive_sig = sig
            self.sidebar.set_drives(ds)
            if self.tree is not None:
                self.sidebar.set_active_place(self.tree.name)

    def _eject_item(self, item):
        from .sidebar import ROLE_DEV
        dev = item.data(ROLE_DEV)
        drive = next((d for d in getattr(self.sidebar, "_drives", []) if d.path == dev), None)
        self.device_action("eject" if drive is not None and drive.removable else "unmount", dev)

    def open_device(self, dev: str, mountpoint: str):
        if mountpoint:
            self.goto_path(mountpoint)
            return
        from ..core import devices
        self.toast(f"Mounting {dev} …", "info", ms=2500)
        self.busy_spinner.start()

        def work(progress=None, cancel=None):
            return devices.mount(dev)

        def done(mp):
            self.busy_spinner.stop()
            self._drive_sig = None
            self.refresh_drives()
            self.start_scan(mp)

        def fail(msg):
            self.busy_spinner.stop()
            self.toast(f"Could not mount {dev}: {msg}", "error", ms=7000)
        run_task(work, on_done=done, on_fail=fail)

    def device_action(self, action: str, dev: str):
        from ..core import devices
        drive = next((d for d in devices.drives() if d.path == dev), None)
        name = drive.title if drive is not None else dev
        if drive is not None and drive.mountpoint:
            # stop scans on the drive and forget their results, so nothing keeps the drive busy
            mp = drive.mountpoint.rstrip("/")
            on_drive = [w for w in self.workspaces.values() if (w.path + "/").startswith(mp + "/")]
            for w in on_drive:
                if w.task is not None:
                    w.task.cancel()
                    w.task.wait(3000)
                    w.task = None
                self.workspaces.pop(w.path, None)
            if self.ws in on_drive:
                self.ws = None
                home = os.path.expanduser("~")
                self.goto_path(home, prefer_root=True)
            self.update_scan_ui()
        self.toast(f"Unmounting {name} …", "info", ms=2000)

        def work(progress=None, cancel=None):
            import time as _t
            last = None
            for _ in range(3):          # the drive may still be busy for a moment after a cancelled scan
                try:
                    devices.unmount(dev, power_off=(action == "eject"))
                    return
                except OSError as e:
                    last = e
                    _t.sleep(1)
            raise last

        def done(_):
            self._drive_sig = None
            self.refresh_drives()
            self.toast(f"{name} can be unplugged safely" if action == "eject" else f"{name} unmounted", "ok")
        run_task(work, on_done=done, on_fail=lambda m: self.toast(f"Could not {action}: {m}", "error", ms=7000))

    def drive_for_path(self, path: str):
        """The mounted (non-system) drive a path lives on, if any."""
        best = None
        for d in getattr(self.sidebar, "_drives", []):
            mp = d.mountpoint
            if mp and (path + "/").startswith(mp.rstrip("/") + "/"):
                if best is None or len(mp) > len(best.mountpoint):
                    best = d
        return best

    def overlay_open(self) -> bool:
        return self.palette.isVisible() or self.open_with.isVisible() or self.settings_view.isVisible()

    def show_settings(self):
        self.settings_view.open()

    def apply_setting(self, key, on):
        s = self.settings
        if key == "content_preview":
            s.setValue(key, on)
            self.explorer.treemap.content_preview = on
            self.explorer.treemap.invalidate()
            if self.inspector.isVisible() and self.inspector.node is not None:
                self.inspector.set_node(self.inspector.node)
        elif key == "show_hidden":
            if on != self.explorer.show_hidden:
                self.toggle_hidden()
        elif key == "treemap":
            if on != self.treemap_on:
                self.toggle_treemap()
        elif key == "inspector":
            if on != self.inspector_on:
                self.toggle_inspector()

    def handle_request(self, msg: dict):
        """Another launch (Super+F, opening a folder, D-Bus "show in folder") reached this window."""
        path = msg.get("open")
        if os.environ.get("ATLAS_DEBUG"):
            print("[atlas] request", msg, flush=True)
        if path:
            self.goto_path(path)
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        ipc.focus_window()

    def copy_path(self):
        paths = self.selected_paths()
        if not paths:
            return
        QGuiApplication.clipboard().setText("\n".join(paths))
        self.toast(f"Path copied: {fmt.home_short(paths[0])}" + (f" (+{len(paths) - 1})" if len(paths) > 1 else ""),
                   "ok", ms=2200)

    def toggle_pile(self):
        nodes = self.selected()
        if not nodes:
            return
        added = self.pile.toggle([(n.path(), n.size) for n in nodes])
        if self.current_view == 0:
            self.explorer.model.refresh()
            if len(nodes) == 1 and added:
                self.move_selection(1)
        if self.inspector.isVisible() and self.inspector.node is not None:
            self.inspector.set_node(self.inspector.node)
        what = nodes[0].name if len(nodes) == 1 else f"{len(nodes)} items"
        self.toast(f"{what} {'added to' if added else 'removed from'} the discard pile · "
                   f"{len(self.pile)} items, {fmt.size(self.pile.total)}", "info", ms=2200)

    def _pile_changed(self):
        self.sidebar.set_pile(len(self.pile), self.pile.total)

    def trash_selected(self):
        paths = self.selected_paths()
        if paths:
            self.trash_paths(paths)

    def trash_paths(self, paths):
        moved = []
        failed = 0
        for p in paths:
            where = fileops.trash(p)
            if where is None:
                failed += 1
            else:
                moved.append((p, where))
        if moved:
            self.on_paths_removed([p for p, _ in moved])
            self.undo_stack.append(("trash", moved))
            self.undo_stack = self.undo_stack[-30:]
            what = os.path.basename(moved[0][0]) if len(moved) == 1 else f"{len(moved)} items"
            self.toast(f"{what} moved to trash", "ok", "Undo  Ctrl+Z", self.undo)
        if failed:
            self.toast(f"{failed} item(s) could not be moved to the trash", "error")

    def delete_paths(self, paths, confirm=True):
        if confirm:
            total = 0
            for p in paths:
                n = self.node_for_path(p)
                total += n.size if n else 0
            if not self.confirm(f"Permanently delete {len(paths)} item(s)?",
                                f"{fmt.size(total)} will be deleted permanently. This cannot be undone.",
                                "Delete permanently", permanent=True):
                return
        done = [p for p in paths if fileops.delete(p)]
        if done:
            self.on_paths_removed(done)
            self.toast(f"{len(done)} item(s) deleted permanently", "ok")
        if len(done) < len(paths):
            self.toast(f"{len(paths) - len(done)} item(s) could not be deleted (permissions?)", "error")

    def on_paths_removed(self, paths):
        pathset = set(paths)
        for w in self.workspaces.values():
            if w is self.ws or w.root is None:
                continue
            for p in paths:
                n = w.root.find(p)
                if n is not None and n.parent is not None:
                    M.detach(n)
        for p in paths:
            if self.tree is not None:
                n = self.tree.find(p)
                if n is not None:
                    if n is self.explorer.node or (self.explorer.node is not None and
                                                   any(a is n for a in self.explorer.node.ancestors())):
                        self.explorer.node = n.parent
                    M.detach(n)
        self.pile.remove([p for p in paths if self.pile.contains(p)])
        for page in self.pages:
            page.paths_removed(pathset)
        self.explorer.reload()
        self.explorer.treemap.invalidate()
        self.sidebar.refresh_disk()

    def after_external_change(self, dirs):
        """Re-scan some directories that changed outside the tree helpers."""
        if self.tree is None:
            return
        for d in sorted(set(dirs), key=len):
            n = self.tree.find(d)
            while n is None and d not in ("/", ""):
                d = os.path.dirname(d)
                n = self.tree.find(d)
            if n is None or not n.is_dir:
                continue
            self.refresh_node(n)
        self.explorer.reload()
        self.explorer.treemap.invalidate()
        self.sidebar.refresh_disk()

    def refresh_node(self, n: Node):
        path = n.path()
        try:
            fresh = M.scan(path).root
        except OSError:
            return
        if n.parent is None:
            fresh.name = n.name
            self.tree = fresh
            self.explorer.node = None
            for p in self.pages:
                p.on_tree_changed()
            return
        parent = n.parent
        fresh.name = n.name
        cur = self.explorer.node
        cur_path = cur.path() if cur is not None else None
        M.detach(n)
        M.attach(parent, fresh)
        if cur_path is not None and (cur is n or (cur is not None and any(a is n for a in cur.ancestors()))):
            self.explorer.node = self.tree.find(cur_path) or parent

    def undo(self):
        if not self.undo_stack:
            self.toast("Nothing to undo", "info", ms=1800)
            return
        kind, data = self.undo_stack.pop()
        if kind == "trash":
            restored = [orig for orig, where in data if fileops.untrash(where, orig)]
            self.after_external_change([os.path.dirname(p) for p in restored])
            self.toast(f"{len(restored)} item(s) restored from trash", "ok")
        elif kind == "rename":
            new, old = data
            try:
                os.rename(new, old)
                self.after_external_change([os.path.dirname(old)])
                self.toast("Rename undone", "ok")
            except OSError as e:
                self.toast(str(e), "error")

    def rename_node(self, node: Node, new_name: str):
        old = node.path()
        new = os.path.join(os.path.dirname(old), new_name)
        if os.path.lexists(new):
            self.toast(f"“{new_name}” already exists", "error")
            return
        try:
            os.rename(old, new)
        except OSError as e:
            self.toast(f"Rename failed: {e}", "error")
            return
        if self.pile.contains(old):
            size = self.pile.items[old]
            self.pile.remove([old])
            self.pile.add([(new, size)])
        node.name = new_name
        self.undo_stack.append(("rename", (new, old)))
        self.explorer.reload()
        self.explorer.select_node(node)
        self.explorer.treemap.invalidate()
        self.toast(f"Renamed to “{new_name}”", "ok", "Undo  Ctrl+Z", self.undo, ms=3000)

    def rename_selected(self):
        if self.current_view != 0:
            return
        ix = self.explorer.table.currentIndex()
        if ix.isValid():
            self.explorer.table.edit(ix.siblingAtColumn(0))

    def new_folder(self):
        if self.current_view != 0 or self.explorer.node is None:
            return
        parent = self.explorer.node
        path = organizer.unique_path(os.path.join(parent.path(), "New Folder"))
        try:
            os.mkdir(path)
        except OSError as e:
            self.toast(f"Could not create folder: {e}", "error")
            return
        n = M.stat_node(path, parent)
        n.size = 0
        M.attach(parent, n)
        self.explorer.reload()
        self.explorer.select_node(n)
        self.explorer.table.edit(self.explorer.table.currentIndex().siblingAtColumn(0))

    def clipboard_set(self, move: bool):
        paths = self.selected_paths()
        if not paths:
            return
        self.clipboard_paths = paths
        self.clipboard_move = move
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
        md.setText("\n".join(paths))
        md.setData("x-special/gnome-copied-files",
                   (("cut" if move else "copy") + "\n" + "\n".join(QUrl.fromLocalFile(p).toString() for p in paths)).encode())
        QGuiApplication.clipboard().setMimeData(md)
        self.toast(f"{len(paths)} item(s) {'cut' if move else 'copied'} – paste with Ctrl+V", "info", ms=2200)

    def clipboard_paste(self):
        if self.current_view != 0 or self.explorer.node is None:
            return
        paths = self.clipboard_paths
        move = self.clipboard_move
        if not paths:
            md = QGuiApplication.clipboard().mimeData()
            if md is not None and md.hasUrls():
                paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
                move = False
        paths = [p for p in paths if os.path.exists(p)]
        if not paths:
            self.toast("Clipboard is empty", "info", ms=1800)
            return
        if move:
            self.clipboard_paths = []
        self.transfer_paths(paths, self.explorer.node.path(), move)

    def transfer_paths(self, paths, dest, move):
        """Copy or move files into a folder in the background (paste, drag & drop)."""
        self.busy_spinner.start()

        def done(created):
            self.busy_spinner.stop()
            dirs = [dest]
            if move:
                dirs += [os.path.dirname(p) for p in paths]
            self.after_external_change(dirs)
            what = f"{len(created)} item(s)" if len(created) != 1 else os.path.basename(created[0])
            self.toast(f"{what} {'moved' if move else 'copied'} to {os.path.basename(dest.rstrip('/')) or dest}", "ok")

        def fail(msg):
            self.busy_spinner.stop()
            self.after_external_change([dest] + ([os.path.dirname(p) for p in paths] if move else []))
            self.toast(f"Error: {msg}", "error")

        run_task(fileops.transfer, paths, dest, move, on_done=done, on_fail=fail)

    # ================================================================== drag & drop
    def _setup_dnd(self):
        from . import dnd
        from .treemap import Others
        self._dnd = []
        for p in self.pages:
            v = p.main_view()
            if isinstance(v, QAbstractItemView):
                self._dnd.append(dnd.for_item_view(v, lambda p=p: [n.path() for n in p.selected_nodes()
                                                                   if hasattr(n, "path")]))
        ex, tm = self.explorer, self.explorer.treemap
        pressed = {}

        def tm_can_start(pos):
            it = tm.item_at(pos)
            pressed["n"] = None if it is None or isinstance(it.node, Others) else it.node
            return pressed["n"] is not None
        self._dnd.append(dnd.FileDragSource(tm, lambda: [pressed["n"].path()] if pressed.get("n") else [], tm_can_start))

        def table_dest(pos):
            ix = ex.table.indexAt(pos)
            n = ex.proxy.data(ix, Qt.UserRole + 1) if ix.isValid() else None
            if n is not None and getattr(n, "is_dir", False):
                return n.path()
            return ex.node.path() if ex.node is not None else None

        def tm_dest(pos):
            it = tm.item_at(pos)
            n = it.node if it is not None and not isinstance(it.node, Others) else None
            while n is not None and not n.is_dir:
                n = n.parent
            if n is not None:
                return n.path()
            return ex.node.path() if ex.node is not None else None
        self._dnd.append(dnd.FileDropTarget(ex.table.viewport(), table_dest, self.transfer_paths))
        self._dnd.append(dnd.FileDropTarget(tm, tm_dest, self.transfer_paths))

    # ================================================================== context menu
    def context_menu(self, nodes, pos):  # noqa: C901
        if not nodes:
            return
        from . import openwith
        from ..core import apps
        n = nodes[0]
        paths = [x.path() for x in nodes]
        many = len(nodes) > 1
        explorer = self.current_view == 0
        m = QMenu(self)
        if many:
            hdr = m.addAction(f"{len(nodes)} items · {fmt.size(sum(x.size for x in nodes))}")
            hdr.setEnabled(False)
            m.addSeparator()

        # --- open
        default = None if n.is_dir else fileops.default_app_for(paths[0])
        if n.is_dir and explorer and not many:
            m.addAction(icons.icon("zoom"), "Open Folder\tEnter", lambda: self.goto_node(n))
        elif n.is_dir:
            m.addAction(icons.icon("folder"), "Open in Atlas\tEnter", lambda: self.goto_path(paths[0]))
        else:
            ic = (openwith.app_icon(default.icon) if default else None) or icons.icon("open")
            m.addAction(ic, f"Open with {default.name}\tEnter" if default else "Open\tEnter",
                        lambda: self.open_paths(paths))
        sub = m.addMenu(icons.icon("app"), "Open With")
        chain = fileops.mime_chain(paths[0])
        shown = 0
        for a in apps.apps_for(chain):
            if a.id == ipc.APP_ID + ".desktop" or (default is not None and a.id == default.id) or not apps.visible(a):
                continue
            sub.addAction(openwith.app_icon(a.icon) or icons.icon("app"), a.name,
                          lambda a=a: apps.launch(a, paths))
            shown += 1
            if shown >= 10:
                break
        if shown:
            sub.addSeparator()
        sub.addAction(icons.icon("search"), "Other Application …\tCtrl+Enter", self.open_with_selected)
        m.addAction(icons.icon("eye"), "Quick Look\tSpace", self.quick_look)
        m.addAction(icons.icon("reveal"), "Show in Folder\tE", self.reveal_selected)
        if n.is_dir and not many:
            m.addAction(icons.icon("code"), "Open Terminal Here", lambda: self.open_terminal(paths[0]))
        m.addSeparator()

        # --- edit
        m.addAction(icons.icon("copy"), "Copy\tCtrl+C", lambda: self.clipboard_set(False))
        m.addAction(icons.icon("sort"), "Cut\tCtrl+X", lambda: self.clipboard_set(True))
        if explorer and self.explorer.node is not None and (self.clipboard_paths or self._clipboard_has_files()):
            m.addAction(icons.icon("download"), "Paste\tCtrl+V", self.clipboard_paste)
        m.addAction(icons.icon("link"), ("Copy Paths" if many else "Copy Path") + "\tY", self.copy_path)
        if explorer and not many:
            m.addAction(icons.icon("file"), "Rename\tF2", self.rename_selected)
        if explorer:
            m.addAction(icons.icon("folder"), "New Folder\tCtrl+Shift+N", self.new_folder)
        m.addSeparator()

        # --- remove
        in_pile = all(self.pile.contains(x) for x in paths)
        m.addAction(icons.icon("pile"), ("Remove from Discard Pile" if in_pile else "Add to Discard Pile") + "\tX",
                    self.toggle_pile)
        m.addAction(icons.icon("trash", theme.DANGER), "Move to Trash\tDel", self.trash_selected)
        m.addAction(icons.icon("trash", theme.DANGER), "Delete Permanently …\tShift+Del",
                    lambda: self.delete_paths(paths))
        m.exec(pos)

    def _clipboard_has_files(self):
        md = QGuiApplication.clipboard().mimeData()
        return md is not None and md.hasUrls() and any(u.isLocalFile() for u in md.urls())

    def open_terminal(self, path):
        import shutil
        import subprocess
        for term in (os.environ.get("TERMINAL"), "kitty", "foot", "alacritty", "wezterm", "konsole", "gnome-terminal"):
            if term and shutil.which(term):
                subprocess.Popen([term], cwd=path, start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
        self.toast("No terminal found (set $TERMINAL)", "error")

    # ================================================================== autosort
    def set_autosort(self, on: bool, quiet=False):
        for d in self.watcher.directories():
            self.watcher.removePath(d)
        if on:
            src = self.settings.value("sort/src", organizer.downloads_dir())
            if os.path.isdir(src):
                self.watcher.addPath(src)
                self.autosort_timer.start(3000)
            if not quiet:
                self.toast("Auto-sort enabled – new downloads are filed automatically", "ok")
        elif not quiet:
            self.toast("Auto-sort disabled", "info")

    def _autosort(self):
        if not self.settings.value("sort/auto", False, type=bool):
            return
        moves = self.org_page.current_plan(min_age=40)
        if moves:
            n = self.org_page.do_sort(quiet=True)
            if n:
                self.toast(f"Auto-sort: {n} new download(s) filed", "ok", "Undo", self.org_page.undo)
        # files that were still too young get picked up on the next round
        if organizer.plan(self.org_page.src, min_age=0):
            self.autosort_timer.start(45_000)

    # ================================================================== commands (palette)
    def commands(self) -> list[Command]:
        c = [
            Command("Overview", "treemap", lambda: self.switch_view(0), "1", "files explorer treemap map"),
            Command("Clean Up – suggestions", "sparkles", lambda: self.switch_view(1), "2", "cleanup free space"),
            Command("Find Duplicates", "copy", lambda: self.switch_view(2), "3", "duplicates identical copies"),
            Command("Large & Unused Files", "clock", lambda: self.switch_view(3), "4", "big old rarely used"),
            Command("Sort Downloads", "sort", lambda: self.switch_view(4), "5", "organize downloads"),
            Command("Sort Downloads Now", "sort", lambda: (self.switch_view(4), self.org_page.do_sort()), "",
                    "organize run"),
            Command("Virus Scan", "shield", lambda: self.switch_view(5), "6", "malware antivirus scan"),
            Command("Scan Downloads for Viruses", "shield", lambda: (self.switch_view(5), self.virus_page.start()),
                    "", "malware antivirus"),
            Command("Discard Pile", "pile", lambda: self.switch_view(6), "7", "delete marked"),
            Command("Network", "globe", lambda: self.switch_view(7), "8", "smb sftp server share connect"),
            Command("Rescan", "refresh", self.rescan, "Ctrl R", "refresh reload"),
            *([Command("Cancel Scan", "stop", self.cancel_scan, "Esc", "stop abort")]
              if self.ws is not None and self.ws.task is not None else []),
            *[Command(f"{'Eject' if d.removable else 'Unmount'} {d.title}", "eject",
                      lambda d=d: self.device_action("eject" if d.removable else "unmount", d.path), "",
                      "unmount eject remove drive usb")
              for d in getattr(self.sidebar, "_drives", []) if d.mountpoint],
            Command("Toggle Treemap", "treemap", self.toggle_treemap, "T", "map"),
            Command("Toggle Details Panel", "inspector", self.toggle_inspector, "I", "inspector"),
            Command("Toggle Sidebar", "sidebar", self.toggle_sidebar, "Ctrl B"),
            Command("Show/Hide Hidden Files", "eye", self.toggle_hidden, "."),
            Command("New Folder", "plus", self.new_folder, "Ctrl Shift N"),
            Command("Undo", "undo", self.undo, "Ctrl Z"),
            Command("Keyboard Shortcuts", "keyboard", self.show_help, "?", "help keys"),
            Command("Settings", "settings", self.show_settings, "Ctrl ,", "preferences options preview default"),
            Command("Open With …", "app", self.open_with_selected, "Ctrl Enter", "application program"),
            Command("Toggle Content Preview", "eye",
                    lambda: self.apply_setting("content_preview",
                                               not self.settings.value("content_preview", True, type=bool)),
                    "", "preview snippets thumbnails"),
        ]
        for i in range(self.sidebar.places.count()):
            it = self.sidebar.places.item(i)
            path = it.data(Qt.UserRole)
            c.append(Command(f"Go to {it.text()}", it.data(Qt.UserRole + 2), lambda p=path: self.goto_path(p),
                             it.data(Qt.UserRole + 3) or "", fmt.home_short(path)))
        return c

    # ================================================================== keyboard
    def handle_key(self, e: QKeyEvent, fw) -> bool:
        key = e.key()
        mods = e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier | Qt.MetaModifier)
        ctrl = bool(mods & Qt.ControlModifier)
        alt = bool(mods & Qt.AltModifier)
        shift = bool(mods & Qt.ShiftModifier)
        text = e.text()
        page = self.current_page()
        typing = is_text_input(fw)
        editing = isinstance(fw, QLineEdit) and isinstance(fw.parent(), QWidget) and \
            isinstance(fw.parentWidget().parentWidget(), QAbstractItemView)

        # --- shortcuts that work everywhere (even while typing in a filter)
        if ctrl and not alt:
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.open_with_selected()
                return True
            if key == Qt.Key_Comma:
                self.show_settings()
                return True
            if key in (Qt.Key_K, Qt.Key_P) and not shift:
                self.palette.open()
                return True
            if key == Qt.Key_L:
                cur = self.explorer.node.path() if self.explorer.node is not None else os.path.expanduser("~")
                self.palette.open(fmt.home_short(cur) + "/")
                return True
            if key == Qt.Key_R:
                self.rescan()
                return True
            if key == Qt.Key_B:
                self.toggle_sidebar()
                return True
            if key == Qt.Key_I:
                self.toggle_inspector()
                return True
            if key == Qt.Key_F:
                page.focus_filter() if page is not self.explorer else self.explorer.focus_filter()
                return True
            if key == Qt.Key_Q:
                self.close()
                return True
            if Qt.Key_1 <= key <= Qt.Key_8:
                self.switch_view(key - Qt.Key_1)
                return True
        if key == Qt.Key_F5:
            self.rescan()
            return True
        if key == Qt.Key_F1:
            self.show_help()
            return True
        if alt and not ctrl:
            if key == Qt.Key_Left:
                self.explorer.go_back()
                return True
            if key == Qt.Key_Right:
                self.explorer.go_forward()
                return True
            if key == Qt.Key_Up:
                self.explorer.go_up()
                return True

        if typing or editing:
            return False  # let the text field have everything else

        # --- page-specific keys first
        if page.handle_key(key, mods, text):
            return True

        # --- ctrl shortcuts on items
        if ctrl:
            if key == Qt.Key_Z:
                self.undo()
                return True
            if key == Qt.Key_C and shift:
                self.copy_path()
                return True
            if key == Qt.Key_N and shift:
                self.new_folder()
                return True
            if key == Qt.Key_C:
                self.clipboard_set(False)
                return True
            if key == Qt.Key_X:
                self.clipboard_set(True)
                return True
            if key == Qt.Key_V:
                self.clipboard_paste()
                return True
            return False

        if key == Qt.Key_Delete:
            if shift:
                paths = self.selected_paths()
                if paths:
                    self.delete_paths(paths)
            else:
                self.trash_selected()
            return True
        if key == Qt.Key_F2:
            self.rename_selected()
            return True
        if key == Qt.Key_Escape:
            if self.quicklook.isVisible():
                self.quicklook.close()
                return True
            return False

        # --- chords (g …)
        if self.chord == "g":
            self._clear_chord_state()
            dests = {"h": os.path.expanduser("~"), "d": organizer.downloads_dir(), "s": "/",
                     "o": organizer.xdg_dirs().get("XDG_DOCUMENTS_DIR"),
                     "b": organizer.xdg_dirs().get("XDG_PICTURES_DIR"),
                     "m": organizer.xdg_dirs().get("XDG_MUSIC_DIR"),
                     "v": organizer.xdg_dirs().get("XDG_VIDEOS_DIR")}
            if text == "g":
                self._jump(top=True)
            elif text == "p":
                for extra in ("Projects", "Projekte", "code", "dev"):
                    p = os.path.join(os.path.expanduser("~"), extra)
                    if os.path.isdir(p):
                        self.goto_path(p)
                        break
            elif text in dests and dests[text]:
                self.goto_path(dests[text])
            return True
        if text == "g":
            self.chord = "g"
            self.set_chord_hint("g …")
            self.router.chord_timer.start()
            return True

        if text and text in "12345678" and not mods & ~Qt.ShiftModifier:
            self.switch_view(int(text) - 1)
            return True
        if text == "G":
            self._jump(top=False)
            return True
        if text == "?":
            self.show_help()
            return True
        if text == "/":
            page.focus_filter()
            return True
        if key == Qt.Key_Space:
            self.quick_look()
            return True
        if text == "x":
            self.toggle_pile()
            return True
        if text == "y":
            self.copy_path()
            return True
        if text == "o":
            self.open_selected()
            return True
        if text == "e":
            self.reveal_selected()
            return True
        if text == "i":
            self.toggle_inspector()
            return True
        if text == "t" and self.current_view == 0:
            self.toggle_treemap()
            return True
        if text == ".":
            self.toggle_hidden()
            return True
        if text == "[":
            self.explorer.go_back()
            return True
        if text == "]":
            self.explorer.go_forward()
            return True
        if text in ("j", "k", "J", "K"):
            v = page.main_view()
            if v is not None:
                k = Qt.Key_Down if text.lower() == "j" else Qt.Key_Up
                m = Qt.ShiftModifier if text.isupper() else Qt.NoModifier
                if not v.hasFocus():
                    v.setFocus()
                QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, k, m))
            return True
        if text in ("h", "l") and isinstance(fw, QAbstractItemView):
            k = Qt.Key_Left if text == "h" else Qt.Key_Right
            QApplication.sendEvent(fw, QKeyEvent(QEvent.KeyPress, k, Qt.NoModifier))
            return True
        if key == Qt.Key_Tab and not isinstance(fw, QAbstractItemView):
            page.focus_main()
            return True
        # swallow other printable keys on item views (no type-ahead jumping around)
        if isinstance(fw, QAbstractItemView) and text and text.isprintable() and not ctrl:
            return True
        return False

    def _clear_chord_state(self):
        self.chord = None
        self.router.chord_timer.stop()
        self.set_chord_hint("")

    def _jump(self, top=True):
        v = self.current_page().main_view()
        if v is None:
            return
        v.setFocus()
        m = v.model()
        if m is None or not m.rowCount():
            return
        ix = m.index(0 if top else m.rowCount() - 1, 0)
        v.setCurrentIndex(ix)
        v.scrollTo(ix)

    def closeEvent(self, e):
        for w in self.scanning_workspaces():
            w.task.cancel()
        super().closeEvent(e)
