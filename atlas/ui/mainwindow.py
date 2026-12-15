"""Main window: layout, navigation, file actions and the global keyboard router."""
from __future__ import annotations

import os
import time
from html import escape as html_escape

from PySide6.QtCore import QItemSelectionModel, QPoint, QEvent, QFileSystemWatcher, QMimeData, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (QSizePolicy, QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QAbstractSlider)

from ..core import archives, codegraph, fileops, fmt, model as M, organizer, scancache
from ..core.model import Node
from . import icons, theme
from .dialogs import Command, CommandPalette, HelpDialog, QuickLook
from .openwith import OpenWithDialog
from .settings_view import SettingsView
from . import ipc
from .explorer import ExplorerPage
from .filetable import FileTable
from .models import NodeTableModel
from .inspector import Inspector
from .pages import (CleanupPage, DuplicatesPage, LargeOldPage, NetworkPage, OrganizerPage, PilePage, ShelfPage,
                    VirusPage)
from .sidebar import Sidebar
from .tabs import Tab, TabStrip
from .state import history, settings, shared_pile, shared_shelf
from .widgets import Toast, button, icon_button, label, run_task, Spinner

VIEW_NAMES = ["Overview", "Clean Up", "Duplicates", "Large & Unused", "Sort Downloads", "Virus Scan", "Discard Pile",
              "Network", "Shelf"]


class Workspace:
    """One scanned location: its live scan job, finished result and search index."""

    def __init__(self, path: str, archive: bool = False):
        self.path = path
        self.archive = archive        # a zip/tar/… shown as a read-only virtual folder
        self.reset()
        self.last_used = time.time()

    def reset(self):
        self.job = M.ScanJob(self.path)
        self.task = None
        self.info: M.ScanResult | None = None
        self.index = None
        self.complete = False
        self.then_select = None
        self.then_pick = None         # item to select (not open) once the tree is there
        self.loading = False          # reading the saved scan from disk
        self.from_cache = False       # showing a saved scan that has not been refreshed yet
        self.refresh_task = None      # background rescan that will replace the shown tree
        self.refresh_job = None
        self.refresh_loud = False
        self.changes: list = []       # file operations made while the refresh was running
        self.load_task = None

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


NAV_KEYS = {Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End,
            Qt.Key_Return, Qt.Key_Enter}

WINDOWS: list = []   # every open Atlas window (they all live in one process)


def active_window():
    """The window that was used last (for requests from other apps)."""
    act = QApplication.activeWindow()
    for w in WINDOWS:
        if w is act:
            return w
    return WINDOWS[-1] if WINDOWS else None


class MainWindow(QMainWindow):
    def __init__(self, start_path=None, restore=True):
        super().__init__()
        self.setWindowTitle("Atlas")
        self.resize(1440, 900)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.primary = not WINDOWS   # the first window keeps the saved tabs and runs auto-sort
        WINDOWS.append(self)
        self.settings = settings()
        self.pile = shared_pile()
        self.shelf = shared_shelf()
        self.workspaces: dict[str, Workspace] = {}
        self.session_refreshed: set[str] = set()   # locations rescanned since Atlas started
        self.ws: Workspace | None = None
        self.live_timer = QTimer(self, interval=600, timeout=self._live_tick)
        self.dup_groups = []
        self.clipboard_paths: list[str] = []
        self.clipboard_move = False
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard_changed)
        self.undo_stack: list = []
        self.current_view = 0
        self.chord = None
        self.tabs: list[Tab] = []
        self.tab_i = 0
        self.closed_tabs: list[Tab] = []
        self._pending_new = None   # (node, path) of a just-created file whose name is being typed

        # ---------------------------------------------------------------- layout
        self.sidebar = Sidebar()
        self.sidebar.placeActivated.connect(lambda p: self.goto_path(p, prefer_root=True))
        self.sidebar.viewActivated.connect(self.switch_view)
        self.sidebar.deviceActivated.connect(self.open_device)
        self.sidebar.deviceAction.connect(self.device_action)
        self.sidebar.devices.ejectClicked.connect(self._eject_item)
        self.sidebar.placeOpen.connect(lambda p, how: self.new_tab(p) if how == "tab" else self.new_window(p))
        self.sidebar.filesDropped.connect(self.transfer_paths)
        self.sidebar.addCurrentRequested.connect(self.toggle_sidebar_place)
        self.sidebar.connectRequested.connect(self.connect_to_server_prompt)
        self.sidebar.serverConnect.connect(self.connect_server)
        self.sidebar.networkDisconnect.connect(self.disconnect_network)
        self._net_sig = None
        self._visit_timer = QTimer(self, singleShot=True, interval=2000, timeout=self._count_visit)
        self._drive_sig = None
        self.refresh_drives()
        self.drive_timer = QTimer(self, interval=4000, timeout=self.refresh_drives)
        self.drive_timer.start()

        self.inspector = Inspector(self)

        self.explorer = ExplorerPage(self)
        self.pages = [self.explorer, CleanupPage(self), DuplicatesPage(self), LargeOldPage(self),
                      OrganizerPage(self), VirusPage(self), PilePage(self), NetworkPage(self), ShelfPage(self)]
        (self.cleanup_page, self.dup_page, self.large_page, self.org_page, self.virus_page, self.pile_page,
         self.network_page, self.shelf_page) = self.pages[1:]
        self.sidebar.cloudConnect.connect(self.network_page.mount_cloud)
        self.sidebar.addCloudRequested.connect(self.add_google_drive)
        QTimer.singleShot(0, self.network_page.automount)   # once the window is built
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
        self.tabstrip = TabStrip(lambda: self.new_tab())
        self.tabbar = self.tabstrip.bar
        self.tabbar.currentChanged.connect(self._tab_clicked)
        self.tabbar.tabMoved.connect(self._tab_moved)
        self.tabbar.closeClicked.connect(self.close_tab)
        self.tabbar.middleClicked.connect(self.close_tab)
        self.tabbar.emptyDoubleClicked.connect(lambda: self.new_tab())
        self.tabbar.menuRequested.connect(self._tab_menu)
        self.tabstrip.hide()
        cl.addWidget(self.tabstrip)
        from PySide6.QtWidgets import QSplitter
        from .pane import SidePane
        self.active_side = "left"
        self.pane = SidePane(self)
        self.pane.hide()
        self.pane.navigated.connect(lambda _p: self.update_live_watch())
        self.center_split = QSplitter(Qt.Horizontal)
        self.center_split.setChildrenCollapsible(False)
        self.center_split.setHandleWidth(1)
        self.center_split.addWidget(self.stack)
        self.center_split.addWidget(self.pane)
        self.center_split.setStretchFactor(0, 1)
        self.center_split.setStretchFactor(1, 1)
        content = QHBoxLayout()
        content.setSpacing(0)
        content.addWidget(self.center_split, 1)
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
        from .ops import OpsPanel
        self.ops = OpsPanel(self)
        self.palette = CommandPalette(self)
        self.quicklook = QuickLook(self)
        self.help = HelpDialog(self)
        self.open_with = OpenWithDialog(self)
        self.settings_view = SettingsView(self)
        from .rename import BatchRename
        self.batch_rename = BatchRename(self)
        from .gitpanel import GitPanel
        self.git_panel = GitPanel(self)
        self.settings_view.changed.connect(self.apply_setting)
        self._setup_dnd()
        self._setup_pane()
        self.explorer.table.itemDelegateForColumn(0).closeEditor.connect(self._name_editor_closed)

        # restore toggles
        self.inspector_on = self.settings.value("inspector", True, type=bool)
        self.treemap_on = self.settings.value("treemap", True, type=bool)
        self.sidebar.setVisible(self.settings.value("sidebar", True, type=bool))
        self.btn_inspector.setChecked(self.inspector_on)
        self.btn_treemap.setChecked(self.treemap_on)
        self.explorer.treemap.setVisible(self.treemap_on)
        self.explorer.treemap.content_preview = self.settings.value("content_preview", True, type=bool)
        self.explorer.update_top()

        self.pile.changed.connect(self._pile_changed)
        self._pile_changed()
        self.shelf.changed.connect(self._shelf_changed)
        self._shelf_changed()

        self.router = KeyRouter(self)
        QApplication.instance().installEventFilter(self.router)

        # auto sorting of downloads
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self.autosort_timer.start())
        # the folders on screen: changes by other programs show up right away
        self.live_watch = QFileSystemWatcher(self)
        self.live_watch.directoryChanged.connect(self._dir_changed_outside)
        self._changed_dirs: set[str] = set()
        self._syncing = False
        self.sync_timer = QTimer(self, singleShot=True, interval=200, timeout=self._sync_changed_dirs)
        self.autosort_timer = QTimer(self, singleShot=True, interval=45_000, timeout=self._autosort)
        self.set_autosort(self.settings.value("sort/auto", False, type=bool), quiet=True)

        self.switch_view(0)
        self._restore_tabs(start_path, restore)
        if self.primary:
            run_task(lambda **_: archives.clear_cache())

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

    # ================================================================== archives
    def open_archive(self, path, then_select: str | None = None):
        """Browse a zip/tar/7z/… inside Atlas, like a (read-only) folder."""
        path = os.path.abspath(path)
        ws = self.workspaces.get(path)
        if ws is not None and ws.archive:
            self.activate(ws, then_select)
            if ws.root is None:
                ws.then_select = then_select
            return
        ws = Workspace(path, archive=True)
        ws.loading = True
        ws.then_select = then_select
        self.workspaces[path] = ws
        self._evict_workspaces()
        task = run_task(archives.list_tree, path)
        ws.load_task = task
        task.done.connect(lambda res, w=ws: self._archive_loaded(w, res))
        task.failed.connect(lambda msg, w=ws: self._archive_failed(w, msg))
        self.activate(ws, then_select)

    def _archive_loaded(self, ws, res):
        ws.loading = False
        ws.load_task = None
        if self.workspaces.get(ws.path) is not ws:
            return
        ws.info = res
        ws.job.root = res.root
        ws.complete = True
        self._finish_ws(ws)

    def _archive_failed(self, ws, msg):
        ws.loading = False
        ws.load_task = None
        self.workspaces.pop(ws.path, None)
        self.toast(f"Cannot open {os.path.basename(ws.path)}: {msg}", "error", "Open in Ark",
                   lambda: archives.open_in_ark(ws.path), ms=7000)
        if ws is self.ws:
            self.ws = None
            self.goto_path(ws.path)

    def archive_of(self, path: str):
        """(archive workspace, member) when `path` is inside an archive being browsed, else None."""
        for w in self.workspaces.values():
            if w.archive and path != w.path and path.startswith(w.path.rstrip("/") + "/"):
                return w, path[len(w.path):].strip("/")
        return None

    def is_virtual(self, paths) -> bool:
        return any(self.archive_of(p) is not None for p in paths)

    def _read_only(self) -> bool:
        self.toast("Archives are read-only here – extract first (Ctrl+E)", "info", ms=3000)
        return True

    def real_path(self, path: str, max_size: int | None = None) -> str | None:
        """A real file for a path – archive members are extracted once into the cache."""
        a = self.archive_of(path)
        if a is None:
            return path
        ws, member = a
        if max_size is not None:
            n = ws.root.find(path) if ws.root is not None else None
            if n is not None and n.size > max_size:
                return None
        try:
            return archives.materialize(ws.path, member)
        except (OSError, archives.Cancelled) as e:
            self.toast(f"Could not extract {os.path.basename(path)}: {e}", "error")
            return None

    def real_paths(self, paths):
        out = []
        for p in paths:
            r = self.real_path(p)
            if r:
                out.append(r)
        return out

    def leave_archive(self):
        """Up from the top of an archive: back to its folder, with the archive selected."""
        if self.ws is not None and self.ws.archive:
            self._show_file_in_folder(self.ws.path)

    def _show_file_in_folder(self, path):
        """Select a real file in its folder – using a (non-archive) scan that contains it, or opening the folder."""
        folder = os.path.dirname(path)
        for w in sorted(self.workspaces.values(), key=lambda w: -len(w.path)):
            if w.archive or w.root is None or not (path + "/").startswith(w.path.rstrip("/") + "/"):
                continue
            n = w.root.find(path)
            if n is not None:
                if w is not self.ws:
                    self.activate(w)
                self.goto_node(n.parent, select=n)
                return
        self.open_location(folder, then_select=path)

    def extract_replace(self, paths=None):
        """Ctrl+Shift+E – extract into a folder named after the archive, then put the archive on the discard pile."""
        self.extract_here(paths, replace=True)

    def extract_here(self, paths=None, replace=False):
        """Ctrl+E – archives go into a new folder named exactly like the archive (name.zip → name/).
        replace: afterwards the archive goes on the discard pile.
        Inside an archive: the selected items go next to the archive."""
        paths = paths or self.selected_paths()
        if not paths:
            return
        inside = [p for p in paths if self.archive_of(p) is not None]
        if inside:
            ws, _ = self.archive_of(inside[0])
            self.extract_members(inside, os.path.dirname(ws.path))
            return
        arcs = [p for p in paths if os.path.isfile(p) and archives.is_archive(os.path.basename(p))]
        if not arcs:
            self.toast("Select an archive (zip, tar.gz, 7z …) to extract", "info", ms=2200)
            return
        self.busy_spinner.start()

        def work(progress=None, cancel=None):
            return [archives.extract_to_folder(a, cancel=cancel) for a in arcs]

        def done(made):
            self.busy_spinner.stop()
            if replace:
                # the archive is gone after this: leave it if we are browsing it
                for a in arcs:
                    w = self.workspaces.get(a)
                    if w is not None and w.archive:
                        if w is self.ws:
                            self._show_file_in_folder(a)
                        self.workspaces.pop(a, None)
            self.after_external_change([os.path.dirname(a) for a in arcs])
            if replace:
                self.pile.add([(a, os.path.getsize(a)) for a in arcs if os.path.exists(a)])
            self.record("extract", list(made), "Extract " + (os.path.basename(arcs[0]) if len(arcs) == 1
                                                             else f"{len(arcs)} archives"),
                        archives=list(arcs) if replace else [])
            what = os.path.basename(made[0]) if len(made) == 1 else f"{len(made)} archives"
            self.toast(f"Extracted to {what}" + (" – the archive is on the discard pile" if replace else ""), "ok",
                       "Show", lambda: self.goto_path(made[0]), ms=5000)

        def fail(msg):
            self.busy_spinner.stop()
            self.after_external_change([os.path.dirname(a) for a in arcs])
            if msg != "cancelled":
                self.toast(f"Extraction failed: {msg}", "error", "Open in Ark", lambda: archives.open_in_ark(arcs[0]),
                           ms=7000)
        task = run_task(work, on_done=done, on_fail=fail)
        self.ops.add(f"Extracting {os.path.basename(arcs[0]) if len(arcs) == 1 else f'{len(arcs)} archives'}",
                     task, "download", determinate=False)

    def extract_members(self, paths, dest):
        """Copy items out of an archive into a real folder (paste, drop, "Extract Selected")."""
        groups: dict[str, list[str]] = {}
        for p in paths:
            a = self.archive_of(p)
            if a is not None:
                groups.setdefault(a[0].path, []).append(a[1])
        if not groups:
            return
        self.busy_spinner.start()

        def work(progress=None, cancel=None):
            out = []
            for arc, members in groups.items():
                out += archives.extract_members(arc, members, dest, cancel=cancel)
            return out

        def done(made):
            self.busy_spinner.stop()
            self.after_external_change([dest])
            self.toast(f"Extracted {len(made)} item(s) to {os.path.basename(dest.rstrip('/')) or dest}", "ok",
                       "Show", lambda: self.goto_path(made[0]) if made else None, ms=4000)

        def fail(msg):
            self.busy_spinner.stop()
            if msg != "cancelled":
                self.toast(f"Extraction failed: {msg}", "error")
        task = run_task(work, on_done=done, on_fail=fail)
        self.ops.add(f"Extracting {sum(len(v) for v in groups.values())} item(s)", task, "download", determinate=False)

    def compress_with_ark(self, paths=None):
        paths = paths or self.selected_paths()
        if not paths or self.is_virtual(paths):
            return
        archives.ark_compress_dialog(paths)
        if not archives.has_7z():
            self.toast("Split (multi-volume) archives and .7z need 7-Zip:  sudo pacman -S 7zip", "info",
                       "Copy command", lambda: QGuiApplication.clipboard().setText("sudo pacman -S 7zip"), ms=7000)

    def compress(self, ext: str, paths=None):
        """Pack the selection into name.zip / name.tar.gz next to it."""
        paths = paths or self.selected_paths()
        if not paths or self.is_virtual(paths):
            return
        out = archives.default_name(paths, ext)
        self.busy_spinner.start()
        self.toast(f"Compressing into {os.path.basename(out)} …", "info", ms=2000)

        def done(res):
            self.busy_spinner.stop()
            self.after_external_change([os.path.dirname(out)])
            self.toast(f"Created {os.path.basename(res)} ({fmt.size(os.path.getsize(res))})", "ok", "Show",
                       lambda: self.goto_path(res), ms=4000)

        def fail(msg):
            self.busy_spinner.stop()
            if msg != "cancelled":
                self.toast(f"Compressing failed: {msg}", "error")
        task = run_task(archives.compress, paths, out, on_done=done, on_fail=fail)
        self.ops.add(f"Compressing into {os.path.basename(out)}", task, "archive", determinate=False, unit="items")

    # ================================================================== code graph (graphify)
    def build_code_graph(self, path=None):
        """Build the code graph of a folder (graphify, source code only, no LLM) into Atlas's cache."""
        if path is None:
            n = self.explorer.node
            path = n.path() if n is not None else None
        if not path or not os.path.isdir(path) or self.is_virtual([path]):
            self.toast("Open a folder to build its code graph", "info", ms=2200)
            return
        if not codegraph.available():
            self.toast("The code graph needs graphify:  uv tool install graphifyy", "info", ms=6000)
            return
        name = os.path.basename(path.rstrip("/")) or path
        self.busy_spinner.start()

        def done(r):
            self.busy_spinner.stop()
            skipped = f" · {fmt.num(r['skipped'])} other files skipped (code only)" if r["skipped"] else ""
            if not r["code"]:
                self.toast(f"No source code in {name} – nothing to graph{skipped}", "warn", ms=5000)
                return
            self.toast(f"Code graph of {name}: {fmt.num(r['code'])} code files, {fmt.num(r['nodes'])} nodes"
                       + skipped, "ok", "Open in Browser", lambda: self.open_code_graph(path), ms=7000)
            self.refresh_code_graph()

        def fail(msg):
            self.busy_spinner.stop()
            if msg != "cancelled":
                self.toast(f"Code graph failed: {msg}", "error", ms=7000)
        task = run_task(codegraph.build, path, on_done=done, on_fail=fail)
        self.ops.add(f"Building code graph of {name}", task, "graph", determinate=False)

    def _code_graph_root(self, path=None) -> str | None:
        n = self.explorer.node
        path = path or (n.path() if n is not None else None)
        return codegraph.find_root(path) if path else None

    def open_code_graph(self, path=None):
        """The interactive graph (graphify's graph.html) in the browser."""
        root = self._code_graph_root(path)
        if root is None or not os.path.isfile(codegraph.html_file(root)):
            self.toast("No code graph here yet – Ctrl+K → Build Code Graph", "info", ms=3000)
            return
        fileops.open_default(codegraph.html_file(root))

    def code_graph_report(self):
        """graphify's report (god nodes, communities …) in Quick Look."""
        root = self._code_graph_root()
        node = self.node_for_path(codegraph.report_file(root)) if root else None
        if node is None:
            self.toast("No code graph here yet – Ctrl+K → Build Code Graph", "info", ms=3000)
            return
        self.quicklook.show_node(node)
        self.quicklook.show()
        self.quicklook.raise_()
        self.quicklook.activateWindow()

    def refresh_code_graph(self):
        """After a build: show the new graph for what is selected now."""
        nodes = self.current_page().selected_nodes() if self.current_view == 0 else []
        node = nodes[0] if nodes else self.explorer.node
        if node is not None:
            self.inspect(node)

    def open_location(self, path, then_select: str | None = None):
        """Show a location: from memory, else instantly from its saved scan (then refreshed in the
        background), else by scanning it."""
        path = os.path.abspath(os.path.expanduser(path))
        ws = self.workspaces.get(path)
        if ws is not None:
            self.activate(ws, then_select)
            if ws.then_select is None and ws.root is None:
                ws.then_select = then_select
            return
        if not scancache.exists(path):
            self.start_scan(path, then_select)
            return
        ws = Workspace(path)
        ws.loading = True
        ws.then_select = then_select
        self.workspaces[path] = ws
        self._evict_workspaces()
        task = run_task(scancache.load, path)
        ws.task = None
        ws.load_task = task
        task.done.connect(lambda res, w=ws: self._cache_loaded(w, res))
        task.failed.connect(lambda _msg, w=ws: self._cache_loaded(w, None))
        self.activate(ws, then_select)

    def _cache_loaded(self, ws, res):
        ws.loading = False
        ws.load_task = None
        if self.workspaces.get(ws.path) is not ws:
            return
        if res is None or not os.path.isdir(ws.path):
            self.start_scan(ws.path, ws.then_select, activate=ws is self.ws)
            return
        ws.info = res
        ws.job.root = res.root
        ws.complete = True
        ws.from_cache = True
        self._finish_ws(ws)
        if ws.path not in self.session_refreshed:
            self.refresh_ws(ws)  # once per app start: bring the saved scan up to date

    # ---------------------------------------------------------------- background refresh
    def refresh_ws(self, ws, loud=False):
        """Rescan a location in the background while its current tree stays usable; swap when done."""
        if ws.refresh_task is not None or ws.task is not None or ws.root is None:
            if loud and ws.refresh_task is not None:
                ws.refresh_loud = True
            return
        ws.refresh_job = M.ScanJob(ws.path)
        ws.refresh_loud = loud
        ws.changes = []
        task = run_task(M.scan, ws.path, job=ws.refresh_job)
        ws.refresh_task = task
        task.done.connect(lambda res, w=ws, t=task: self._refresh_done(w, t, res))
        task.failed.connect(lambda msg, w=ws, t=task: self._refresh_failed(w, t, msg))
        self.live_timer.start()
        self.update_scan_ui()
        self.explorer.update_stats() if ws is self.ws else None

    def refreshing_workspaces(self):
        return [w for w in self.workspaces.values() if w.refresh_task is not None]

    def _refresh_failed(self, ws, task, msg):
        if ws.refresh_task is not task:
            return
        ws.refresh_task = None
        ws.refresh_job = None
        if msg != "cancelled" and ws.refresh_loud:
            self.toast(f"Updating {self.place_label_path(ws.path)} failed: {msg}", "error")
        self.update_scan_ui()
        if ws is self.ws:
            self.explorer.update_stats()

    def _refresh_done(self, ws, task, res):
        if ws.refresh_task is not task:
            return
        ws.refresh_task = None
        ws.refresh_job = None
        self.session_refreshed.add(ws.path)
        run_task(scancache.save, res)
        if self.workspaces.get(ws.path) is not ws:
            return
        self._apply_changes(res.root, ws.changes)
        ws.changes = []
        old = ws.root
        ws.info = res
        ws.job.root = res.root
        ws.complete = True
        ws.from_cache = False
        ws.index = None
        if ws is self.ws and old is not None:
            self.explorer.swap_tree(res.root)
            for p in self.pages:
                if p is not self.explorer and p is not self.current_page():
                    p.on_tree_changed()
            self.pile.prune()
        run_task(M.SearchIndex, res.root,
                 on_done=lambda idx, w=ws: setattr(w, "index", idx) if idx.root is w.root else None)
        if ws.refresh_loud:
            self.toast(f"{self.place_label_path(ws.path)} is up to date ({fmt.num(res.root.nfiles)} files, "
                       f"{fmt.size(res.root.size)})", "ok", ms=2500)
        self.sidebar.refresh_disk()
        self.update_scan_ui()

    def _note_change(self, kind, paths):
        """Remember file operations made while a background refresh runs, to re-apply them afterwards."""
        for w in self.workspaces.values():
            if w.refresh_task is not None:
                w.changes.append((kind, list(paths)))

    def _apply_changes(self, root, changes):
        for kind, paths in changes:
            for p in paths:
                if kind == "removed":
                    if not os.path.lexists(p):
                        n = root.find(p)
                        if n is not None and n.parent is not None:
                            M.detach(n)
                    continue
                d = p
                n = root.find(d)
                while n is None and d not in ("/", ""):
                    d = os.path.dirname(d)
                    n = root.find(d)
                if n is None or not n.is_dir or n.parent is None:
                    continue
                try:
                    fresh = M.scan(d).root
                except OSError:
                    continue
                parent = n.parent
                fresh.name = n.name
                M.detach(n)
                M.attach(parent, fresh)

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
            used = {t.ws_path for t in self.tabs}
            idle = [w for w in self.workspaces.values() if w.task is None and w.load_task is None
                    and w.refresh_task is None and w is not self.ws and w.path not in used]
            if not idle:
                return
            old = min(idle, key=lambda w: w.last_used)
            del self.workspaces[old.path]

    def activate(self, ws: "Workspace", select_path: str | None = None):
        """Show a workspace (finished, partial or still scanning)."""
        switching = ws is not self.ws
        self.ws = ws
        ws.last_used = time.time()
        if not ws.archive:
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
        if ws.root is None and ws.loading:
            self.explorer.treemap.set_message(f"Opening {self.place_label_path(ws.path)} …",
                                              "Reading the archive" if ws.archive else "Loading the saved scan")
        elif ws.root is None:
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
        if not self.scanning_workspaces() and not self.refreshing_workspaces():
            self.live_timer.stop()

    def update_scan_ui(self):
        running = self.scanning_workspaces()
        updating = self.refreshing_workspaces()
        if running or updating:
            self.scan_spinner.start()
            tip = []
            if running:
                tip.append("Scanning: " + ", ".join(self.place_label_path(w.path) for w in running))
            if updating:
                tip.append("Updating in the background: " + ", ".join(self.place_label_path(w.path) for w in updating))
            self.scan_spinner.setToolTip("\n".join(tip) + "\nClick to cancel or switch")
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
        updating = self.refreshing_workspaces()
        if not running and not updating:
            return
        m = QMenu(self)
        for w in updating:
            lbl = self.place_label_path(w.path)
            m.addAction(icons.icon("refresh"), f"Updating {lbl} ({fmt.num(w.refresh_job.files)} files so far)")\
                .setEnabled(False)
            m.addAction(icons.icon("stop", theme.DANGER), f"Stop updating {lbl}", lambda w=w: w.refresh_task.cancel())
        if updating and running:
            m.addSeparator()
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
        ws.from_cache = False
        self.session_refreshed.add(ws.path)
        run_task(scancache.save, res)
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
            if ws.then_pick:
                t = ws.root.find(ws.then_pick)
                ws.then_pick = None
                if t is not None and t.parent is self.explorer.node:
                    self.explorer.select_node(t)
            self.pile.prune()
        if ws.root is not None:
            run_task(M.SearchIndex, ws.root, on_done=lambda idx, w=ws: setattr(w, "index", idx) if idx.root is w.root else None)
        self.sidebar.refresh_disk()
        self.update_scan_ui()
        self.update_nav_buttons()

    def rescan(self):
        ws = self.ws
        if ws is not None and ws.archive:
            here = self.explorer.node.path() if self.explorer.node is not None else None
            self.workspaces.pop(ws.path, None)
            self.ws = None
            self.open_archive(ws.path, then_select=here if here != ws.path else None)
            return
        if ws is not None and ws.root is not None and ws.task is None and ws.complete:
            self.refresh_ws(ws, loud=True)
            self.toast(f"Updating {self.place_label_path(ws.path)} in the background …", "info", ms=1800)
        elif ws is not None:
            self.start_scan(ws.path)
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
        aw = self.workspaces.get(path)
        if aw is not None and aw.archive and os.path.isfile(path):
            self._show_file_in_folder(path)     # the archive file itself: show it in its folder
            return
        if not os.path.exists(path):
            inside = self.archive_of(path)
            sp = (inside[0].path, inside[1]) if inside else archives.split(path)
            if sp and sp[1]:
                ws = self.workspaces.get(sp[0])
                if ws is not None and ws.root is not None:
                    n = ws.root.find(path)
                    if ws is not self.ws:
                        self.activate(ws)
                    if n is not None:
                        self.goto_node(n if n.is_dir else n.parent, select=None if n.is_dir else n)
                    return
                self.open_archive(sp[0], then_select=path)
                return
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
            self.open_location(path)
        elif os.path.exists(path):
            self.open_location(os.path.dirname(path), then_select=path)
        else:
            self.toast(f"Not found: {path}", "error")

    def switch_view(self, idx: int):
        idx = max(0, min(idx, len(self.pages) - 1))
        self.current_view = idx
        self.stack.setCurrentIndex(idx)
        if hasattr(self, "pane"):
            self.pane.setVisible(idx == 0 and self.settings.value("dual", False, type=bool))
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
        self._update_tab_labels()

    def current_page(self):
        return self.pages[self.current_view]

    def inspect(self, node, count=1):
        if node is not None and self.current_view == 0:
            self.explorer.update_graph(node)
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
    DUAL_INSPECTOR = 1700      # in the dual view it needs this much
    COMPACT_SIDEBAR = 820

    def _update_inspector_visibility(self):
        compact = self.width() < self.COMPACT_INSPECTOR and not getattr(self, "_insp_forced", False)
        dual = hasattr(self, "pane") and self.pane.isVisible() and self.width() < self.DUAL_INSPECTOR
        self.inspector.setVisible(self.inspector_on and self.current_page().uses_inspector and not compact and not dual)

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
        self.explorer.treemap.setVisible(self.treemap_on and not self.explorer.graph_filled)
        self.explorer.treemap.content_preview = self.settings.value("content_preview", True, type=bool)
        self.explorer.update_top()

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
        if self.dual_on() and self.pane.path:
            self.pane.load(self.pane.path, push=False)
        self.settings_view.sync()
        self.toast("Showing hidden files" if on else "Hidden files are hidden", "info", ms=1800)

    def hidden_last(self) -> bool:
        return self.settings.value("hidden_last", False, type=bool)

    def toggle_hidden_last(self):
        on = not self.hidden_last()
        self.settings.setValue("hidden_last", on)
        for proxy in (self.explorer.proxy, self.pane.proxy):
            proxy.set_hidden_last(on)
        self.settings_view.sync()
        if on and not self.explorer.show_hidden:
            self.toggle_hidden()   # nothing to collect while they're not shown
        else:
            self.toast("Hidden files are collected at the bottom" if on else "Hidden files are sorted in normally",
                       "info", ms=1800)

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
        if self.ops.isVisible():
            self.ops.place()
        if self.palette.isVisible():
            self.palette.open(self.palette.edit.text())
        for ov in (self.open_with, self.settings_view, self.batch_rename):
            if ov.isVisible():
                ov.setGeometry(self.rect())
        if self.git_panel.isVisible():
            self.git_panel.place()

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
        if self.current_view == 0 and self.dual_on() and self.active_side == "right":
            return self.pane.selected_nodes()
        return self.current_page().selected_nodes()

    def selected_paths(self) -> list[str]:
        return [n.path() for n in self.selected()]

    def open_typed_path(self, text: str):
        """A path typed into the path bar: go to the folder, or to the file's folder with the file selected."""
        p = os.path.abspath(os.path.expanduser(os.path.expandvars(text.strip().strip("'\""))))
        if text.startswith("file://"):
            p = QUrl(text).toLocalFile()
        if os.path.isdir(p):
            self.goto_path(p)
        elif os.path.lexists(p):
            self.open_location(os.path.dirname(p), then_select=p)
        else:
            self.toast(f"{fmt.home_short(p)} doesn't exist", "warn", ms=2600)
            return
        self.restore_key_focus(force=True)

    # ------------------------------------------------------------ live updates
    def update_live_watch(self):
        """Watch the folder(s) on screen: the list and, in dual view, the other side."""
        want = set()
        n = self.explorer.node
        if n is not None and self.ws is not None and not self.ws.archive:
            want.add(n.path())
        if self.dual_on() and self.pane.path:
            want.add(self.pane.path)
        have = set(self.live_watch.directories())
        if have - want:
            self.live_watch.removePaths(list(have - want))
        add = [d for d in want - have if os.path.isdir(d)]
        if add:
            self.live_watch.addPaths(add)

    def _dir_changed_outside(self, path):
        self._changed_dirs.add(path)
        if not self.sync_timer.isActive():
            self.sync_timer.start()     # gather a burst of changes, but never wait longer than this

    def _sync_changed_dirs(self):
        if self._syncing:
            self.sync_timer.start()
            return
        dirs, self._changed_dirs = self._changed_dirs, set()
        if self.dual_on() and self.pane.path in dirs:
            self.pane.reload()
        self.sync_dirs(dirs)
        self.update_live_watch()        # a watched folder that was deleted drops out

    def sync_dirs(self, dirs):
        """Bring folders of the scanned tree up to date with the disk, cheaply: only their own entries are
        read again; new items are scanned, removed ones dropped, changed files re-read. Runs in the
        background and doesn't touch a tree that is still being scanned."""
        tree, ws = self.tree, self.ws
        if tree is None or ws is None or ws.archive or ws.task is not None:
            return
        jobs = []
        for d in dirs:
            n = tree.find(d)
            if n is not None and n.is_dir:
                jobs.append((d, n, {c.name: (c.is_dir, c.lsize, c.mtime) for c in (n.children or [])}))
        if not jobs:
            return

        def work(progress=None, cancel=None):
            plans = []
            for d, n, known in jobs:
                try:
                    names = set(os.listdir(d))
                except OSError:
                    plans.append((n, None, [], []))         # the folder itself is gone
                    continue
                removed = [k for k in known if k not in names]
                fresh = []
                for name in names:
                    p = os.path.join(d, name)
                    old = known.get(name)
                    try:
                        if old is None:
                            fresh.append(M.scan_item(p, n))
                        elif not old[0]:
                            st = os.lstat(p)
                            if st.st_size != old[1] or st.st_mtime != old[2]:
                                fresh.append(M.stat_node(p, n))
                    except OSError:
                        continue
                plans.append((n, d, removed, fresh))
            return plans

        def done(plans):
            self._syncing = False
            if self.tree is not tree:
                return
            changed = False
            for n, d, removed, fresh in plans:
                if not n.is_attached_to(tree):
                    continue
                if d is None:                           # deleted: drop it, step out if we were inside
                    cur = self.explorer.node
                    inside = cur is not None and (cur is n or any(a is n for a in cur.ancestors()))
                    parent = n.parent
                    if parent is not None:
                        M.detach(n)
                        changed = True
                        if inside:
                            self.goto_node(parent)
                    continue
                for name in removed:
                    c = n.child(name)
                    if c is not None:
                        M.detach(c)
                        changed = True
                for c in fresh:
                    M.attach(n, c)
                    changed = True
            if changed:
                self.explorer.reload()
                self.explorer.treemap.invalidate()
                self.sidebar.refresh_disk()
                self._git_changed()
        self._syncing = True
        run_task(work, on_done=done, on_fail=lambda *_: setattr(self, "_syncing", False))

    def key_view(self):
        """The list the keyboard works on: the active side in dual view, else the current view's list."""
        if self.current_view == 0 and self.dual_on() and self.active_side == "right":
            return self.pane.table
        return self.current_page().main_view()

    def restore_key_focus(self, force=False):
        """Give the keyboard back to the list, unless you're typing somewhere or another list has it."""
        fw = QApplication.focusWidget()
        if not force and fw is not None and fw.window() is self and fw.isVisible() and \
                (is_text_input(fw) or isinstance(fw, (QAbstractItemView, QAbstractSlider))):
            return
        if self.overlay_open() or QApplication.activeModalWidget() is not None:
            return
        v = self.key_view()
        if v is None or not v.isVisible():
            return
        v.setFocus(Qt.ActiveWindowFocusReason)
        m = v.model()
        if m is not None and m.rowCount() and not v.currentIndex().isValid():
            v.selectionModel().setCurrentIndex(m.index(0, 0), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            # coming back to Atlas: focus may be on nothing or on a button that was clicked last
            QTimer.singleShot(0, self.restore_key_focus)

    def move_selection(self, delta):
        v = self.current_page().main_view()
        if self.current_view == 0 and self.dual_on() and self.active_side == "right":
            v = self.pane.table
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
        virtual = [p for p in paths if self.archive_of(p) is not None]
        for d in {os.path.dirname(p) for p in paths if p not in virtual}:
            if os.path.isdir(d):
                history().record(d, 1.0)   # opening something here makes the folder count more
        for p in [p for p in paths if p not in virtual][:10]:
            if not (p.endswith(".desktop") and self.launch_desktop(p)):
                fileops.open_default(p)
        if virtual:
            self.busy_spinner.start()

            def work(progress=None, cancel=None):
                return [archives.materialize(self.archive_of(p)[0].path, self.archive_of(p)[1]) for p in virtual[:10]]

            def done(real):
                self.busy_spinner.stop()
                for r in real:
                    fileops.open_default(r)

            def fail(msg):
                self.busy_spinner.stop()
                self.toast(f"Could not open from the archive: {msg}", "error")
            run_task(work, on_done=done, on_fail=fail)

    def launch_desktop(self, path: str) -> bool:
        """Start the program a .desktop file describes. False if it isn't an application (then it opens normally)."""
        from ..core import apps, terminal
        app = apps.from_file(path)
        if app is None:
            return False
        if app.terminal:      # gio needs a terminal it knows; ours honours $TERMINAL
            args = apps.exec_args(app, [])
            ok = bool(args) and terminal.open_in(os.path.expanduser("~"), args)
        else:
            ok = apps.launch(app, [])
        self.toast(f"Started {app.name}" if ok else f"Could not start {app.name}", "ok" if ok else "error", ms=2000)
        return True

    def activate_file(self, path: str):
        """Enter on a file: archives open inside Atlas, everything else with its default app."""
        if archives.is_archive(os.path.basename(path)):
            real = self.real_path(path, max_size=4_000_000_000)
            if real and os.path.isfile(real):
                self.open_archive(real)
                return
        self.open_paths([path])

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
        if paths and self.is_virtual(paths):
            paths = self.real_paths(paths)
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
        mounts = devices.network_mounts()
        if mounts != self._net_sig:
            self._net_sig = mounts
            self.sidebar.set_network(mounts)
            if getattr(self, "network_page", None) is not None and self.network_page.isVisible():
                self.network_page._fill()

    # ------------------------------------------------------------ sidebar places & network
    def _place_target(self) -> str | None:
        """The folder Ctrl+D is about: a single selected folder, else the folder you're in."""
        if self.current_view == 0 and self.explorer.node is not None and not self.is_virtual([self.explorer.node.path()]):
            sel = self.selected()
            if len(sel) == 1 and sel[0].is_dir and not self.is_virtual([sel[0].path()]):
                return sel[0].path()
            return self.explorer.node.path()
        return None

    def toggle_sidebar_place(self, path: str | None = None):
        from .state import places_store
        path = path or self._place_target()
        if not path or not os.path.isdir(path):
            self.toast("Open a folder first, then add it to the sidebar", "info", ms=2200)
            return
        store = places_store()
        name = os.path.basename(path.rstrip("/")) or path
        if store.contains(path):
            store.remove(path)
            self.toast(f"Removed {name} from the sidebar", "info", ms=2000)
        else:
            store.add(path)
            self.sidebar.places_sec.set_collapsed(False)
            self.toast(f"Added {name} to the sidebar – drag it to reorder, right-click to rename", "ok", ms=2600)

    def connect_to_server_prompt(self):
        self.switch_view(7)
        self.network_page.focus_filter()

    def add_google_drive(self):
        self.switch_view(7)
        self.network_page.add_gdrive()

    def connect_server(self, url: str):
        from ..core import devices
        from .state import places_store
        self.toast(f"Connecting to {url} …", "info", ms=2500)
        self.busy_spinner.start()

        def work(progress=None, cancel=None):
            return devices.connect(url)

        def done(path):
            self.busy_spinner.stop()
            places_store().add_server(url)
            self.refresh_drives()
            self.goto_path(path)

        def fail(msg):
            self.busy_spinner.stop()
            self.toast(f"Could not connect: {msg}", "error", ms=7000)
        run_task(work, on_done=done, on_fail=fail)

    def _release_path(self, mp: str):
        """Stop scans below a mount point and forget their results, so nothing keeps it busy."""
        mp = mp.rstrip("/")
        on_it = [w for w in self.workspaces.values() if (w.path + "/").startswith(mp + "/")]
        for w in on_it:
            if w.task is not None:
                w.task.cancel()
                w.task.wait(3000)
                w.task = None
            self.workspaces.pop(w.path, None)
        if self.ws in on_it:
            self.ws = None
            self.goto_path(os.path.expanduser("~"), prefer_root=True)
        self.update_scan_ui()

    def disconnect_network(self, mp: str, fs: str):
        from ..core import devices
        name = devices.describe_mount(mp, fs, os.path.basename(mp))[0] if fs == "gvfs" else os.path.basename(mp)
        self._release_path(mp)
        self.toast(f"Disconnecting {name} …", "info", ms=2000)

        def done(_):
            self.refresh_drives()
            self.toast(f"{name} disconnected", "ok")
        run_task(lambda **_: devices.unmount_network(mp, fs), on_done=done,
                 on_fail=lambda m: self.toast(f"Could not disconnect: {m}", "error", ms=7000))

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
            self.open_location(mp)

        def fail(msg):
            self.busy_spinner.stop()
            self.toast(f"Could not mount {dev}: {msg}", "error", ms=7000)
        run_task(work, on_done=done, on_fail=fail)

    def device_action(self, action: str, dev: str):
        from ..core import devices
        drive = next((d for d in devices.drives() if d.path == dev), None)
        name = drive.title if drive is not None else dev
        if drive is not None and drive.mountpoint:
            self._release_path(drive.mountpoint)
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
        return (self.sidebar.tools_open() or self.palette.isVisible() or self.open_with.isVisible() or self.settings_view.isVisible()
                or self.batch_rename.isVisible() or self.git_panel.isVisible())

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
        elif key == "hidden_last":
            if on != self.hidden_last():
                self.toggle_hidden_last()
        elif key == "treemap":
            if on != self.treemap_on:
                self.toggle_treemap()
        elif key == "inspector":
            if on != self.inspector_on:
                self.toggle_inspector()
        else:
            s.setValue(key, on)

    def handle_request(self, msg: dict):
        """Another launch (Super+F, opening a folder, D-Bus "show in folder") reached this window."""
        path = msg.get("open")
        if os.environ.get("ATLAS_DEBUG"):
            print("[atlas] request", msg, flush=True)
        if path:
            self.open_in_tab(path)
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
        if self.is_virtual([n.path() for n in nodes]):
            self._read_only()
            return
        entries = [(n.path(), n.size) for n in nodes]
        added = self.pile.toggle(entries)
        what_ = nodes[0].name if len(nodes) == 1 else f"{len(nodes)} items"
        if added:
            self.record("pile_add", [p for p, _s in entries], f"Put {what_} on the discard pile")
        else:
            self.record("pile_remove", entries, f"Take {what_} off the discard pile")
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

    def pile_selected(self):
        """Del: put the selection on the discard pile (it only adds – X toggles)."""
        nodes = self.selected()
        if not nodes:
            return
        if self.is_virtual([n.path() for n in nodes]):
            self._read_only()
            return
        self.add_to_pile([n.path() for n in nodes])
        if self.current_view == 0 and len(nodes) == 1:
            self.move_selection(1)

    def add_to_pile(self, paths):
        entries = []
        for p in paths:
            n = self.node_for_path(p)
            if n is not None:
                entries.append((p, n.size))
            else:
                try:
                    entries.append((p, os.lstat(p).st_size))
                except OSError:
                    continue
        if not entries:
            return
        new = [(p, sz) for p, sz in entries if not self.pile.contains(p)]
        self.pile.add(entries)
        if new:
            self.record("pile_add", [p for p, _s in new], "Put " + (os.path.basename(new[0][0]) if len(new) == 1
                                                                  else f"{len(new)} items") + " on the discard pile")
        if self.current_view == 0:
            self.explorer.model.refresh()
        if self.inspector.isVisible() and self.inspector.node is not None:
            self.inspector.set_node(self.inspector.node)
        what = os.path.basename(entries[0][0]) if len(entries) == 1 else f"{len(entries)} items"
        self.toast(f"{what} on the discard pile · {len(self.pile)} items, {fmt.size(self.pile.total)}  "
                   f"(delete them there)", "info", "Show", lambda: self.switch_view(6))

    def delete_paths(self, paths, confirm=True):
        if self.is_virtual(paths):
            self._read_only()
            return
        if confirm:
            total = 0
            for p in paths:
                n = self.node_for_path(p)
                total += n.size if n else 0
            if not self.confirm(f"Permanently delete {len(paths)} item(s)?",
                                f"{fmt.size(total)} will be deleted permanently. This cannot be undone.",
                                "Delete permanently", permanent=True):
                return
        self.busy_spinner.start()

        def finished(done):     # in the background: on a network drive every file is a request
            self.busy_spinner.stop()
            if done:
                self.on_paths_removed(done)
                self.toast(f"{len(done)} item(s) deleted permanently", "ok")
            if len(done) < len(paths):
                self.toast(f"{len(paths) - len(done)} item(s) could not be deleted (permissions?)", "error")
        run_task(lambda **_: [p for p in paths if fileops.delete(p)], on_done=finished,
                 on_fail=lambda m: (self.busy_spinner.stop(), self.toast(f"Could not delete: {m}", "error")))

    def on_paths_removed(self, paths):
        self._note_change("removed", paths)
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
        if self.dual_on():
            self.pane.reload()
        self._git_changed()

    def after_external_change(self, dirs):
        """Re-scan some directories that changed outside the tree helpers."""
        self._note_change("dirs", dirs)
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
        if self.dual_on():
            self.pane.reload()
        self._git_changed()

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

    # ------------------------------------------------------------ undo
    UNDO_KEEP = 60

    def record(self, kind: str, data, label: str, **extra):
        """Remember an operation so it can be undone (Ctrl+Z: the last one; U: pick from the list)."""
        import time as _time
        self.undo_stack.append({"kind": kind, "data": data, "label": label, "time": _time.time(), **extra})
        del self.undo_stack[:-self.UNDO_KEEP]

    def undo(self):
        if not self.undo_stack:
            self.toast("Nothing to undo", "info", ms=1800)
            return
        self.undo_entry(len(self.undo_stack) - 1)

    def undo_entry(self, i: int):
        """Undo one recorded operation (not necessarily the last). Nothing is ever deleted permanently: copies
        and new files go on the discard pile."""
        e = self.undo_stack.pop(i)
        kind, data = e["kind"], e["data"]
        if kind == "renames":
            try:
                temps = []
                for k, (new, old) in enumerate(data):
                    tmp = os.path.join(os.path.dirname(new), f".atlas-undo-{os.getpid()}-{k}")
                    os.rename(new, tmp)
                    temps.append((tmp, old))
                for tmp, old in temps:
                    os.rename(tmp, old)
                for new, old in data:
                    self.shelf.replace(new, old)
                self.toast(f"Undone: {e['label']}", "ok")
            except OSError as err:
                self.toast(str(err), "error")
            self.after_external_change(list({os.path.dirname(o) for _, o in data}))
        elif kind == "move":
            self._undo_move(e)
        elif kind in ("copy", "new", "extract"):
            there = [p for p in data if os.path.lexists(p)]
            empty_new = [p for p in there if kind == "new" and self._is_empty(p)]
            for p in empty_new:
                try:
                    os.rmdir(p) if os.path.isdir(p) else os.remove(p)
                except OSError:
                    pass
            rest = [p for p in there if os.path.lexists(p)]
            if rest:
                self.pile.add([(p, (self.node_for_path(p).size if self.node_for_path(p) else 0)) for p in rest])
            if kind == "extract" and e.get("archives"):
                self.pile.remove([a for a in e["archives"] if self.pile.contains(a)])
            self.after_external_change(list({os.path.dirname(p) for p in data}))
            self.toast(f"Undone: {e['label']}" + (f" – {len(rest)} item(s) put on the discard pile" if rest else ""),
                       "ok", "Show pile" if rest else None, (lambda: self.switch_view(6)) if rest else None)
        elif kind == "pile_add":
            self.pile.remove([p for p in data if self.pile.contains(p)])
            self._refresh_marks()
            self.toast(f"Undone: {e['label']}", "ok", ms=2200)
        elif kind == "pile_remove":
            self.pile.add([(p, s) for p, s in data if os.path.lexists(p)])
            self._refresh_marks()
            self.toast(f"Undone: {e['label']}", "ok", ms=2200)
        elif kind == "shelf_add":
            self.shelf.remove(data)
            self.toast(f"Undone: {e['label']}", "ok", ms=2200)
        elif kind == "shelf_remove":
            self.shelf.add([p for p in data if os.path.lexists(p)])
            self.toast(f"Undone: {e['label']}", "ok", ms=2200)

    @staticmethod
    def _is_empty(p):
        try:
            return (os.path.isdir(p) and not os.listdir(p)) or (os.path.isfile(p) and os.path.getsize(p) == 0)
        except OSError:
            return False

    def _refresh_marks(self):
        if self.current_view == 0:
            self.explorer.model.refresh()
        self.pane.model.refresh() if hasattr(self, "pane") else None

    def _undo_move(self, e):
        """Move things back where they came from (in the background; across drives it copies)."""
        pairs = [(src, dst) for src, dst in e["data"] if os.path.lexists(dst)]
        if not pairs:
            self.toast("Nothing to move back – the items are gone", "info")
            return
        blocked = [src for src, _dst in pairs if os.path.lexists(src)]
        if blocked:
            self.toast(f"Can't move back: {os.path.basename(blocked[0])} exists again at the old place", "error")
            self.undo_stack.append(e)
            return
        moved = []

        def work(progress=None, cancel=None):
            from ..core import fileops as fo
            for src, dst in pairs:
                if cancel is not None and cancel.is_set():
                    break
                fo.transfer([dst], os.path.dirname(src), True, cancel=cancel)
                cur = os.path.join(os.path.dirname(src), os.path.basename(dst))
                if cur != src and os.path.lexists(cur):
                    os.rename(cur, src)
                moved.append((dst, src))
            return moved

        def done(_res):
            for old, new in moved:
                self.shelf.replace(old, new)
            self.after_external_change(list({os.path.dirname(p) for pr in pairs for p in pr}))
            self.toast(f"Undone: {e['label']}", "ok")

        def fail(msg):
            self.after_external_change(list({os.path.dirname(p) for pr in pairs for p in pr}))
            self.toast(f"Undo failed: {msg}", "error")
        task = run_task(work, on_done=done, on_fail=fail)
        self.ops.add(f"Moving back {len(pairs)} item(s)", task, "undo", determinate=False)

    def show_undo_history(self):
        from .dialogs import UndoHistory
        UndoHistory(self).exec()

    def rename_node(self, node: Node, new_name: str):
        old = node.path()
        if self.archive_of(old) is not None:
            self._read_only()
            return
        new = os.path.join(os.path.dirname(old), new_name)
        creating = self._pending_new is not None and self._pending_new[0] is node
        if os.path.lexists(new):
            self.toast(f"“{new_name}” already exists", "error")
            if creating:
                pend = self._pending_new
                # reopen once the old editor is gone; keep it a pending new file so Esc still cancels
                QTimer.singleShot(60, lambda: (setattr(self, "_pending_new", pend),
                                               self._edit_name(node, new_name, select_all=True)))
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
        self._note_change("dirs", [os.path.dirname(old)])
        self.explorer.reload()
        self.explorer.select_node(node)
        self.explorer.treemap.invalidate()
        if creating:
            self._pending_new = None
            for e in reversed(self.undo_stack):
                if e["kind"] == "new" and e["data"] == [old]:
                    e["data"], e["label"] = [new], f"New file “{new_name}”"
                    break
            self.toast(f"Created “{new_name}”", "ok", ms=2200)
            return
        self.shelf.replace(old, new)
        self.record("renames", [(new, old)], f"Rename “{os.path.basename(old)}” → “{new_name}”")
        self.toast(f"Renamed to “{new_name}”", "ok", "Undo  Ctrl+Z", self.undo, ms=3000)

    def rename_selected(self):
        """F2: one item → rename in place; several → batch rename with pattern and preview."""
        nodes = self.selected()
        if not nodes:
            return
        paths = [n.path() for n in nodes]
        if self.is_virtual(paths):
            self._read_only()
            return
        if len(nodes) > 1:
            self.batch_rename.open_for(nodes)
            return
        if self.current_view == 0 and self.dual_on() and self.active_side == "right":
            t = self.pane.table
        elif self.current_view == 0:
            t = self.explorer.table
        else:
            t = self.current_page().main_view()
            if not hasattr(t, "edit"):
                return
        ix = t.currentIndex()
        if ix.isValid() and self.current_view == 0:
            t.edit(ix.siblingAtColumn(0))

    def batch_renamed(self, done):
        """After a batch rename: refresh, keep the renamed items selected, offer undo."""
        if not done:
            return
        self.record("renames", done, f"Rename {len(done)} items")
        for new, old in done:
            self.shelf.replace(old, new)
            if self.pile.contains(old):
                size = self.pile.items[old]
                self.pile.remove([old])
                self.pile.add([(new, size)])
        self._note_change("dirs", list({os.path.dirname(n) for n, _ in done}))
        self.after_external_change(list({os.path.dirname(n) for n, _ in done}))
        self.toast(f"Renamed {len(done)} item(s)", "ok", "Undo  Ctrl+Z", self.undo, ms=4000)

    def new_folder(self):
        if self.current_view != 0 or self.explorer.node is None:
            return
        if self.ws is not None and self.ws.archive:
            self._read_only()
            return
        parent = self.explorer.node
        path = organizer.unique_path(os.path.join(parent.path(), "New Folder"))
        try:
            os.mkdir(path)
        except OSError as e:
            self.toast(f"Could not create folder: {e}", "error")
            return
        self._created(parent, path)

    def new_file(self, starter=None, template: str | None = None, blank: bool = False):
        """Create a file in the current folder and start naming it.

        blank (Ctrl+N): an empty file whose whole name is selected – type name and extension, Enter
        creates it, Esc cancels. From a starter/template only the part before the extension is selected."""
        from ..core import newfile
        if self.explorer.node is None:
            return
        if self.ws is not None and self.ws.archive:
            self._read_only()
            return
        if self.current_view != 0:
            self.switch_view(0)
        parent = self.explorer.node
        try:
            if blank:
                path = organizer.unique_path(os.path.join(parent.path(), "New File"))
                open(path, "x").close()
            else:
                path = newfile.create(parent.path(), starter, template)
        except OSError as e:
            self.toast(f"Could not create file: {e}", "error")
            return
        n = self._created(parent, path, select_all=blank)
        if blank:
            self._pending_new = (n, path)

    def _created(self, parent, path, select_all=False):
        self.record("new", [path], f"New {'folder' if os.path.isdir(path) else 'file'} “{os.path.basename(path)}”")
        n = M.stat_node(path, parent)
        if n.is_dir:
            n.size = 0
        M.attach(parent, n)
        self.explorer.reload()
        self._edit_name(n, n.name, select_all=select_all)
        return n

    def _edit_name(self, n, text, select_all=False):
        """Open the inline name editor for a node (whole name, or only the part before the extension)."""
        self.explorer.select_node(n)
        t = self.explorer.table
        t.setFocus()
        t.edit(t.currentIndex().siblingAtColumn(0))
        stem = len(text) if select_all or n.is_dir or n.name.startswith(".") else len(os.path.splitext(text)[0])

        def select():
            from .nameedit import NameEdit
            ed = QApplication.focusWidget()
            if isinstance(ed, QLineEdit) and isinstance(ed.parent(), NameEdit):     # extension sits apart
                ne = ed.parent()
                if ne.text() != text:
                    ne.setText(text)
                ne.select_stem()
            elif isinstance(ed, QLineEdit) and ed.parent() is not None:
                if ed.text() != text:
                    ed.setText(text)
                ed.setSelection(0, stem)
        QTimer.singleShot(0, select)
        QTimer.singleShot(40, select)

    def _name_editor_closed(self, _editor, hint):
        """Esc while naming a new file (Ctrl+N) cancels it: the still-empty file is removed again."""
        from PySide6.QtWidgets import QAbstractItemDelegate
        QTimer.singleShot(0, self._refocus_list)
        pend = self._pending_new
        if pend is None:
            return
        node, path = pend
        if hint != QAbstractItemDelegate.RevertModelCache:
            QTimer.singleShot(0, lambda: setattr(self, "_pending_new", None)
                              if self._pending_new is pend and not self._name_editing() else None)
            return
        self._pending_new = None
        try:
            if node.name == os.path.basename(path) and os.path.getsize(path) == 0:
                os.remove(path)
                if node.parent is not None:
                    M.detach(node)
                self.explorer.reload()
        except OSError:
            pass

    def _refocus_list(self):
        """After renaming (F2, new file/folder) keep the keyboard in the list, not wherever Qt put it."""
        if self.current_view == 0 and not self._name_editing():
            self.explorer.table.setFocus()

    def _name_editing(self):
        return isinstance(QApplication.focusWidget(), QLineEdit) and \
            self.explorer.table.isAncestorOf(QApplication.focusWidget())

    def fill_create_menu(self, m: QMenu):
        """Folder, file starters and ~/Templates – each with a letter, so Ctrl+N, T makes a text file."""
        from ..core import newfile
        m.addAction(icons.icon("folder"), "&Folder\tCtrl+Shift+N", self.new_folder)
        m.addAction(icons.icon("file"), "&New File …\tCtrl+N", lambda: self.new_file(blank=True))
        m.addSeparator()
        for st in newfile.STARTERS:
            title = st.title.replace(st.key, "&" + st.key, 1) if st.key in st.title else f"{st.title} (&{st.key})"
            m.addAction(icons.icon(st.icon), f"{title}\t{os.path.splitext(st.name)[1] or 'no ext.'}",
                        lambda st=st: self.new_file(st))
        tpl = newfile.user_templates()
        if tpl:
            m.addSeparator()
            for i, t in enumerate(tpl):
                acc = f"&{i + 1} " if i < 9 else ""
                m.addAction(icons.icon("file"), f"{acc}{os.path.basename(t).replace('&', '&&')}",
                            lambda t=t: self.new_file(template=t))
        m.addSeparator()
        m.addAction(icons.icon("folder"), "Open Templates Folder",
                    lambda: (os.makedirs(newfile.templates_dir(), exist_ok=True), self.new_tab(newfile.templates_dir())))

    def create_menu(self, pos=None):
        """Ctrl+N: the Create New menu, next to the current row."""
        if self.explorer.node is None:
            return
        if self.current_view != 0:
            self.switch_view(0)
        m = QMenu(self)
        m.setTitle("Create New")
        self.fill_create_menu(m)
        if pos is None:
            t = self.explorer.table
            ix = t.currentIndex()
            r = t.visualRect(ix) if ix.isValid() else t.viewport().rect().adjusted(0, 0, 0, -t.viewport().height() + 4)
            pos = t.viewport().mapToGlobal(r.bottomLeft() + QPoint(24, 2))
        m.exec(pos)

    def background_menu(self, pos):
        """Right-click on empty space in the list: create things here, paste, terminal."""
        node = self.explorer.node
        if node is None:
            return
        m = QMenu(self)
        sub = m.addMenu(icons.icon("plus"), "Create New")
        self.fill_create_menu(sub)
        m.addAction(icons.icon("folder"), "New Folder\tCtrl+Shift+N", self.new_folder)
        m.addAction(icons.icon("file"), "New File …\tCtrl+N", lambda: self.new_file(blank=True))
        m.addSeparator()
        if self.clipboard_paths or self._clipboard_has_files():
            m.addAction(icons.icon("download"), "Paste\tCtrl+V", self.clipboard_paste)
        m.addAction(icons.icon("link"), "Copy Folder Path", lambda: QGuiApplication.clipboard().setText(node.path()))
        m.addAction(icons.icon("code"), "Open Terminal Here", lambda: self.open_terminal(node.path()))
        m.addAction(icons.icon("refresh"), "Update\tCtrl+R", self.rescan)
        m.exec(pos)

    def clipboard_set(self, move: bool):
        paths = self.selected_paths()
        if not paths:
            return
        if self.is_virtual(paths):
            if move:
                self._read_only()
                return
            # copying out of an archive: Ctrl+V in a folder extracts these items there
            self.clipboard_paths = paths
            self.clipboard_move = False
            QGuiApplication.clipboard().setText("\n".join(paths))
            self.toast(f"{len(paths)} item(s) copied from the archive – paste with Ctrl+V to extract", "info", ms=2600)
            return
        self.clipboard_paths = paths
        self.clipboard_move = move
        self.set_cut(paths if move else [])
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
        md.setText("\n".join(paths))
        md.setData("x-special/gnome-copied-files",
                   (("cut" if move else "copy") + "\n" + "\n".join(QUrl.fromLocalFile(p).toString() for p in paths)).encode())
        QGuiApplication.clipboard().setMimeData(md)
        if move:
            self.toast(f"{len(paths)} item(s) cut – paste with Ctrl+V, Esc cancels", "info", ms=2600)
        else:
            self.toast(f"{len(paths)} item(s) copied – paste with Ctrl+V", "info", ms=2200)

    def set_cut(self, paths):
        """Grey out cut items in every list until they're pasted somewhere or the cut is cancelled."""
        NodeTableModel.cut = set(paths)
        for t in (self.explorer.table, self.pane.table):
            t.viewport().update()

    def cancel_cut(self) -> bool:
        if not NodeTableModel.cut:
            return False
        self.set_cut([])
        if self.clipboard_move:
            self.clipboard_paths = []
            self.clipboard_move = False
            QGuiApplication.clipboard().clear()   # so no other app pastes it as a move either
        self.toast("Cut cancelled", "info", ms=1600)
        return True

    def _clipboard_changed(self):
        """Something else was copied (here or in another app), or another app pasted the cut files:
        the items are no longer cut."""
        if not NodeTableModel.cut:
            return
        md = QGuiApplication.clipboard().mimeData()
        data = bytes(md.data("x-special/gnome-copied-files")) if md is not None else b""
        urls = {u.toLocalFile() for u in md.urls()} if md is not None and md.hasUrls() else set()
        if not data.startswith(b"cut") or urls != NodeTableModel.cut:
            self.clipboard_paths = []
            self.clipboard_move = False
            self.set_cut([])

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
        if self.ws is not None and self.ws.archive:
            self._read_only()
            return
        inside = [p for p in paths if self.archive_of(p) is not None]
        if inside:
            self.extract_members(inside, self.explorer.node.path())
            return
        paths = [p for p in paths if os.path.exists(p)]
        if not paths:
            self.toast("Clipboard is empty", "info", ms=1800)
            return
        if self.transfer_paths(paths, self.explorer.node.path(), move) and move:
            self.clipboard_paths = []
            self.clipboard_move = False
            self.set_cut([])

    def transfer_paths(self, paths, dest, move):
        """Copy or move files into a folder in the background (paste, drag & drop)."""
        if self.archive_of(dest) is not None or (self.ws is not None and self.ws.archive and dest == self.ws.path):
            self._read_only()
            return False
        clash = fileops.conflicts(paths, dest)
        policy = "keep_both"
        if clash:
            policy = self.ask_conflicts(clash, dest, move)
            if policy is None:
                return False
        self.busy_spinner.start()
        target = os.path.basename(dest.rstrip("/")) or dest
        aside: list[str] = []       # replaced items, renamed "… (replaced)" – they go on the discard pile
        pairs: list = []            # (source, destination) of everything done – for undo

        def done(created):
            self.busy_spinner.stop()
            if pairs:
                what_ = os.path.basename(pairs[0][1]) if len(pairs) == 1 else f"{len(pairs)} items"
                if move:
                    self.record("move", list(pairs), f"Move {what_} to {target}")
                    for src, dst in pairs:
                        self.shelf.replace(src, dst)
                else:
                    self.record("copy", [d for _s, d in pairs], f"Copy {what_} to {target}")
            dirs = [dest]
            if move:
                dirs += [os.path.dirname(p) for p in paths]
            self.after_external_change(dirs)
            if aside:
                self.add_to_pile(aside)
            what = f"{len(created)} item(s)" if len(created) != 1 else os.path.basename(created[0])
            self.toast(f"{what} {'moved' if move else 'copied'} to {target}", "ok")

        def fail(msg):
            self.busy_spinner.stop()
            self.after_external_change([dest] + ([os.path.dirname(p) for p in paths] if move else []))
            self.toast("Cancelled – nothing half-copied was left behind" if msg == "cancelled" else f"Error: {msg}",
                       "info" if msg == "cancelled" else "error")

        task = run_task(fileops.transfer, paths, dest, move, policy=policy, displaced=aside, pairs=pairs,
                        on_done=done, on_fail=fail)
        n = len(paths)
        self.ops.add(f"{'Moving' if move else 'Copying'} {os.path.basename(paths[0]) if n == 1 else f'{n} items'} "
                     f"to {target}", task, "sort" if move else "copy")
        return True

    def ask_conflicts(self, clash, dest, move):
        """Some names already exist in the target folder: replace, keep both or skip? (None = cancel)"""
        names = [os.path.basename(p.rstrip("/")) for p in clash]
        box = QMessageBox(self)
        box.setWindowTitle("Already exists")
        box.setIcon(QMessageBox.Question)
        what = f"“{names[0]}” already exists" if len(names) == 1 else f"{len(names)} items already exist"
        box.setText(f"<b>{what} in {html_escape(os.path.basename(dest.rstrip('/')) or dest)}</b>")
        listing = "\n".join(names[:8]) + (f"\n… and {len(names) - 8} more" if len(names) > 8 else "")
        box.setInformativeText(f"{listing}\n\nReplace renames the existing ones to “… (replaced)” and puts them on the discard pile.")
        keep = box.addButton("&Keep Both", QMessageBox.AcceptRole)
        repl = box.addButton("&Replace", QMessageBox.DestructiveRole)
        skip = box.addButton("&Skip", QMessageBox.RejectRole)
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        keep.setProperty("variant", "primary")
        box.setDefaultButton(keep)
        box.setEscapeButton(cancel)
        box.exec()
        b = box.clickedButton()
        return {keep: "keep_both", repl: "replace", skip: "skip"}.get(b)

    # ================================================================== tabs
    def _restore_tabs(self, start_path=None, restore=True):
        import json
        tabs = []
        if restore and self.settings.value("restore_tabs", True, type=bool):
            try:
                tabs = [Tab.from_dict(d) for d in json.loads(self.settings.value("tabs", "[]") or "[]")]
            except (ValueError, TypeError, AttributeError):
                tabs = []
        idx = self.settings.value("tab_index", 0, type=int)
        if not tabs and start_path:
            tabs, idx = [], 0
        elif not tabs:
            last = self.settings.value("last_root", os.path.expanduser("~"))
            tabs = [Tab(last, last)]
            idx = 0
        self.tabs = tabs
        self.tab_i = max(0, min(idx, len(tabs) - 1))
        self.tabbar.blockSignals(True)  # adding the first tab would emit currentChanged(0)
        for i, t in enumerate(tabs):
            self.tabbar.add(self._tab_title(t), i)
        if start_path:
            folder = start_path if os.path.isdir(start_path) else os.path.dirname(start_path)
            sel = None if os.path.isdir(start_path) else start_path
            hit = next((i for i, t in enumerate(self.tabs) if t.path == folder), None)
            if hit is None:
                self.tabs.append(Tab(folder, None, sel))
                self.tabbar.add(self._tab_title(self.tabs[-1]), len(self.tabs) - 1)
                hit = len(self.tabs) - 1
            else:
                self.tabs[hit].select = sel or self.tabs[hit].select
            self.tab_i = hit
        self.tabbar.setCurrentIndex(self.tab_i)
        self.tabbar.blockSignals(False)
        self._tabs_changed()
        QTimer.singleShot(50, lambda: self._load_tab(self.tabs[self.tab_i]))

    def _save_tabs(self):
        import json
        self._save_tab()
        if not self.primary:
            return   # only the first window's tabs come back on the next start
        self.settings.setValue("tabs", json.dumps([t.to_dict() for t in self.tabs]))
        self.settings.setValue("tab_index", self.tab_i)

    @property
    def tab(self) -> Tab | None:
        return self.tabs[self.tab_i] if 0 <= self.tab_i < len(self.tabs) else None

    def _save_tab(self):
        """Remember where the current tab is (the explorer view is shared by all tabs)."""
        t = self.tab
        if t is None or self.ws is None:
            return
        t.ws_path = self.ws.path
        ex = self.explorer
        if ex.node is not None and self.ws.root is not None and ex.node.root() is self.ws.root:
            t.path = ex.node.path()
            sel = ex.selected_nodes()
            t.select = sel[0].path() if sel else None
            t.back, t.fwd = list(ex.back_stack), list(ex.fwd_stack)
        elif t.path is None or not (t.path + "/").startswith(self.ws.path.rstrip("/") + "/"):
            t.path = self.ws.path

    def _load_tab(self, t: Tab):
        """Show a tab: reuse its scan if it is still in memory, otherwise scan its location."""
        sp = archives.split(t.path or "") if t.path and not os.path.exists(t.path) else None
        if sp is None and t.path and os.path.isfile(t.path) and archives.is_archive(os.path.basename(t.path)):
            sp = (t.path, "")
        if sp is not None:
            t.ws_path = sp[0]
            if sp[0] not in self.workspaces:
                if self.current_view != 0:
                    self.switch_view(0)
                self.open_archive(sp[0], then_select=t.path if sp[1] else None)
                self.update_nav_buttons()
                return
            self._tab_loading = True
            try:
                self._load_tab_inner(t, t.path, t.select, list(t.back), list(t.fwd))
            finally:
                self._tab_loading = False
            self.update_nav_buttons()
            return
        path = os.path.expanduser(t.path or "~")
        while path and path != "/" and not os.path.exists(path):
            path = os.path.dirname(path)
        t.path = path or os.path.expanduser("~")
        if not t.ws_path or not (t.path + "/").startswith(t.ws_path.rstrip("/") + "/") or not os.path.isdir(t.ws_path):
            t.ws_path = t.path
        self._tab_loading = True
        try:
            self._load_tab_inner(t, t.path, t.select, list(t.back), list(t.fwd))
        finally:
            self._tab_loading = False
        self.update_nav_buttons()

    def _load_tab_inner(self, t: Tab, path, select, back, fwd):
        if self.current_view != 0:
            self.switch_view(0)
        ws = self.workspaces.get(t.ws_path)
        if ws is None:
            ws = next((w for w in self.workspaces.values() if w.root is not None
                       and (t.path + "/").startswith(w.path.rstrip("/") + "/") and w.root.find(t.path) is not None), None)
            if ws is not None:
                t.ws_path = ws.path
        if ws is None:
            self.open_location(t.ws_path, then_select=path if path != t.ws_path else None)
            ws = self.workspaces.get(t.ws_path)
            if ws is not None and select and os.path.dirname(select) == path:
                ws.then_pick = select
            return
        self.activate(ws)
        if ws.root is not None:
            node = ws.root.find(path) or ws.root
            sel = ws.root.find(select) if select else None
            self.explorer.show_node(node, select=sel if sel is not None and sel.parent is node else None,
                                    push_history=False)
            root = ws.root

            def remap(lst):
                out = [n if n.root() is root else root.find(n.path()) for n in lst]
                return [n for n in out if n is not None]
            self.explorer.back_stack = remap(back)
            self.explorer.fwd_stack = remap(fwd)
            self.explorer.focus_main()
        elif path != ws.path:
            ws.then_select = select or path
        t.path, t.select = path, select

    def _tab_title(self, t: Tab) -> str:
        p = (t.path or "~").rstrip("/") or "/"
        lbl = self.sidebar.place_label(p)
        return lbl or os.path.basename(p) or "/"

    def _update_tab_labels(self):
        if not self.tabs or not hasattr(self, "tabbar"):
            return
        t = self.tab
        ex = self.explorer
        if t is not None and self.current_view == 0 and not getattr(self, "_tab_loading", False):
            if ex.node is not None and self.ws is not None and ex.node.root() is self.ws.root:
                t.path = ex.node.path()
                t.ws_path = self.ws.path
            elif self.ws is not None and not (t.path + "/").startswith(self.ws.path.rstrip("/") + "/"):
                t.path, t.ws_path = self.ws.path, self.ws.path
        for i, tab in enumerate(self.tabs):
            title = self._tab_title(tab)
            w = self.workspaces.get(tab.ws_path or "")
            if w is not None and w.task is not None:
                title += "  …"
            if self.tabbar.tabText(i) != title:
                self.tabbar.setTabText(i, title)
            self.tabbar.setTabToolTip(i, fmt.home_short(tab.path or ""))

    def _tabs_changed(self):
        self.tabstrip.setVisible(len(self.tabs) > 1)
        self._update_tab_labels()
        self._save_tabs_later()

    def _save_tabs_later(self):
        if not hasattr(self, "_tab_save_timer"):
            self._tab_save_timer = QTimer(self, singleShot=True, interval=800, timeout=self._save_tabs)
        self._tab_save_timer.start()

    def switch_tab(self, i: int):
        if not self.tabs:
            return
        i %= len(self.tabs)
        if i == self.tab_i:
            if self.current_view != 0:
                self.switch_view(0)
            return
        self._save_tab()
        self.tab_i = i
        self.tabbar.blockSignals(True)
        self.tabbar.setCurrentIndex(i)
        self.tabbar.blockSignals(False)
        self._load_tab(self.tabs[i])
        self._tabs_changed()

    def _tab_clicked(self, i):
        if 0 <= i < len(self.tabs) and i != self.tab_i:
            self.switch_tab(i)

    def _tab_moved(self, frm, to):
        t = self.tabs.pop(frm)
        self.tabs.insert(to, t)
        if self.tab_i == frm:
            self.tab_i = to
        elif frm < self.tab_i <= to:
            self.tab_i -= 1
        elif to <= self.tab_i < frm:
            self.tab_i += 1
        self._save_tabs_later()

    def new_tab(self, path: str | None = None, switch: bool = True, select: str | None = None):
        """Open a tab next to the current one – at `path`, or a copy of the current location."""
        self._save_tab()
        cur = self.tab
        if path is None:
            t = Tab(cur.path if cur else os.path.expanduser("~"), cur.ws_path if cur else None,
                    cur.select if cur else None)
        else:
            path = os.path.abspath(os.path.expanduser(path))
            ws_path = None
            for w in sorted(self.workspaces.values(), key=lambda w: -len(w.path)):
                if w.root is not None and (path + "/").startswith(w.path.rstrip("/") + "/") and w.root.find(path):
                    ws_path = w.path
                    break
            t = Tab(path, ws_path, select)
        i = self.tab_i + 1
        self.tabs.insert(i, t)
        self.tabbar.blockSignals(True)
        self.tabbar.add(self._tab_title(t), i)
        if not switch:
            self.tabbar.setCurrentIndex(self.tab_i)
        self.tabbar.blockSignals(False)
        if switch:
            self._switch_to_new(i)
        else:
            self._tabs_changed()
            self.toast(f"Opened {self._tab_title(t)} in a new tab", "info", "Show", lambda t=t: self._show_tab(t), ms=2500)
        return t

    def _switch_to_new(self, i):
        # the current tab was already saved in new_tab; move without saving it again
        self.tab_i = i
        self.tabbar.blockSignals(True)
        self.tabbar.setCurrentIndex(i)
        self.tabbar.blockSignals(False)
        self._load_tab(self.tabs[i])
        self._tabs_changed()

    def _show_tab(self, t):
        if t in self.tabs:
            self.switch_tab(self.tabs.index(t))

    def close_tab(self, i: int | None = None):
        if i is None:
            i = self.tab_i
        if not (0 <= i < len(self.tabs)):
            return
        if len(self.tabs) == 1:
            self.toast("This is the last tab", "info", ms=1800)
            return
        self._save_tab()
        t = self.tabs.pop(i)
        self.closed_tabs.append(t)
        self.closed_tabs = self.closed_tabs[-20:]
        self.tabbar.blockSignals(True)
        self.tabbar.removeTab(i)
        if i < self.tab_i:
            self.tab_i -= 1
            self.tabbar.setCurrentIndex(self.tab_i)
            self.tabbar.blockSignals(False)
        elif i == self.tab_i:
            self.tab_i = min(i, len(self.tabs) - 1)
            self.tabbar.setCurrentIndex(self.tab_i)
            self.tabbar.blockSignals(False)
            self._load_tab(self.tabs[self.tab_i])
        else:
            self.tabbar.setCurrentIndex(self.tab_i)
            self.tabbar.blockSignals(False)
        self._tabs_changed()

    def close_other_tabs(self, keep: int):
        for i in reversed(range(len(self.tabs))):
            if i != keep and len(self.tabs) > 1:
                self.close_tab(i if i < len(self.tabs) else len(self.tabs) - 1)

    def reopen_closed_tab(self):
        if not self.closed_tabs:
            self.toast("No closed tabs", "info", ms=1500)
            return
        t = self.closed_tabs.pop()
        self._save_tab()
        i = self.tab_i + 1
        self.tabs.insert(i, t)
        self.tabbar.blockSignals(True)
        self.tabbar.add(self._tab_title(t), i)
        self.tabbar.blockSignals(False)
        self._switch_to_new(i)

    def open_in_tab(self, path: str):
        """External request (another app, D-Bus): reuse a tab already showing the folder, else open a new tab."""
        path = os.path.abspath(os.path.expanduser(path))
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        self._save_tab()
        for i, t in enumerate(self.tabs):
            if t.path == folder:
                self.switch_tab(i)
                if folder != path:
                    self.goto_path(path)
                return
        cur = self.tab
        if cur is not None and self.ws is None:
            self.goto_path(path)  # nothing shown yet – use the current tab
            return
        self.new_tab(folder, select=None if folder == path else path)
        if folder != path and self.tree is not None:
            self.goto_path(path)

    def _tab_menu(self, i, pos):
        m = QMenu(self)
        m.addAction(icons.icon("plus"), "New Tab\tCtrl+T", lambda: self.new_tab())
        if i >= 0:
            m.addAction(icons.icon("copy"), "Duplicate Tab", lambda: (self.switch_tab(i), self.new_tab()))
            m.addSeparator()
            m.addAction(icons.icon("x"), "Close Tab\tCtrl+W", lambda: self.close_tab(i))
            if len(self.tabs) > 1:
                m.addAction("Close Other Tabs", lambda: self.close_other_tabs(i))
        if self.closed_tabs:
            m.addAction(icons.icon("left"), "Reopen Closed Tab\tCtrl+Shift+T", self.reopen_closed_tab)
        m.exec(pos)

    # ================================================================== git
    def request_git(self, node, force=False):
        """Show Git status for the folder (in the background; cached for a few seconds)."""
        from ..core import gitstatus
        ex = self.explorer
        if node is None or (self.ws is not None and self.ws.archive) or not gitstatus.available():
            ex.set_git(None)
            return
        path = node.path()
        root = gitstatus.repo_root(path) if os.path.isdir(path) else None
        if root is None:
            ex.set_git(None)
            return
        cache = self.__dict__.setdefault("git_cache", {})
        st = cache.get(root)
        if st is not None:
            ex.set_git(st)
            if not force and time.time() - st.at < 5:
                return
        elif ex.model.git is not None and ex.model.git.root != root:
            ex.set_git(None)
        if root in self.__dict__.setdefault("_git_busy", set()):
            return
        self._git_busy.add(root)

        def done(res, root=root):
            self._git_busy.discard(root)
            cache[root] = res
            cur = ex.node
            if cur is not None and (cur.path() + "/").startswith(root.rstrip("/") + "/"):
                ex.set_git(res)

        def fail(_msg, root=root):
            self._git_busy.discard(root)
        run_task(gitstatus.status, root, on_done=done, on_fail=fail,
                 untracked=self.settings.value("git/untracked", True, type=bool))

    def git_root_here(self):
        from ..core import gitstatus
        st = self.explorer.model.git
        if st is not None:
            return st.root
        n = self.explorer.node
        if n is None or (self.ws is not None and self.ws.archive) or not gitstatus.available():
            return None
        return gitstatus.repo_root(n.path()) if os.path.isdir(n.path()) else None

    def open_git(self, tab=None):
        """The Git panel for the repository of the folder shown (Ctrl+G or a click on the branch chip)."""
        root = self.git_root_here()
        if root is None:
            self.toast("This folder is not inside a Git repository", "info")
            return
        folder = self.explorer.node.path() if self.explorer.node is not None else root
        self.git_panel.open(root, folder, tab)

    def git_net(self, what):
        from ..core import gitrepo
        root = self.git_root_here()
        if root is None:
            return
        self.git_panel.root = root
        try:
            self.git_panel.remote_map = gitrepo.remotes(root)
        except gitrepo.GitError:
            self.git_panel.remote_map = {}
        if not self.git_panel.remote_map:
            self.toast("This repository has no remote", "info")
            return
        self.git_panel.net(what)

    def _git_changed(self):
        self.__dict__.setdefault("git_cache", {}).clear()
        if self.explorer.node is not None:
            self.request_git(self.explorer.node, force=True)

    # ================================================================== dual pane (F3)
    def _setup_pane(self):
        from . import dnd
        pn = self.pane
        self.explorer.table.installEventFilter(pn._focus)
        self._dnd.append(dnd.for_item_view(pn.table, lambda: [n.path() for n in pn.selected_nodes()]))

        def dest(pos):
            ix = pn.table.indexAt(pos)
            n = ix.data(Qt.UserRole + 1) if ix.isValid() else None
            return n.path() if n is not None and n.is_dir else pn.path
        self._dnd.append(dnd.FileDropTarget(pn.table.viewport(), dest, self.transfer_paths))

        def pane_folder(pos):
            ix = pn.table.indexAt(pos)
            n = ix.data(Qt.UserRole + 1) if ix.isValid() else None
            return (ix, n.path()) if n is not None and n.is_dir else None
        self._dnd.append(dnd.SpringLoad(pn.table, pane_folder, lambda p: pn.load(p)))
        if self.settings.value("dual", False, type=bool):
            QTimer.singleShot(0, lambda: self.toggle_dual(True))

    def dual_on(self) -> bool:
        return self.pane.isVisible()

    def set_active_side(self, side: str):
        self.active_side = side
        self.pane.set_active(side == "right" and self.dual_on())

    def toggle_dual(self, on: bool | None = None):
        """F3: a second folder next to the current one (F5 copy / F6 move to the other side, Tab switches)."""
        on = (not self.dual_on()) if on is None else on
        if on and self.current_view != 0:
            self.switch_view(0)
        self.pane.setVisible(on)
        self.settings.setValue("dual", on)
        if on:
            start = self.settings.value("pane_path", "") or ""
            if not os.path.isdir(start):
                start = self.explorer.node.path() if self.explorer.node is not None else os.path.expanduser("~")
                start = start if os.path.isdir(start) else os.path.expanduser("~")
            self.pane.load(start, push=False)
            w = self.center_split.width()
            self.center_split.setSizes([w // 2, w - w // 2])
        else:
            self.set_active_side("left")
            self.explorer.focus_main()
        self._update_inspector_visibility()

    def other_side_folder(self) -> str | None:
        if self.active_side == "right":
            n = self.explorer.node
            return n.path() if n is not None else None
        return self.pane.path

    def copy_to_other_side(self, move=False):
        """F5 / F6 in the dual view."""
        if not self.dual_on():
            return
        paths = self.selected_paths()
        dest = self.other_side_folder()
        if not paths or not dest:
            return
        if self.is_virtual(paths):
            if move:
                self._read_only()
            else:
                self.extract_members(paths, dest)
            return
        self.transfer_paths(paths, dest, move)

    def switch_side(self):
        if self.active_side == "left":
            self.pane.table.setFocus()
        else:
            self.explorer.focus_main()

    # ================================================================== drag & drop
    def _setup_dnd(self):
        from . import dnd
        from .treemap import Others
        self._dnd = []
        for p in self.pages:
            v = p.main_view()
            if isinstance(v, QAbstractItemView):
                self._dnd.append(dnd.for_item_view(v, lambda p=p: self.real_paths(
                    [n.path() for n in p.selected_nodes() if hasattr(n, "path")])))
        ex, tm = self.explorer, self.explorer.treemap
        pressed = {}

        def tm_can_start(pos):
            it = tm.item_at(pos)
            pressed["n"] = None if it is None or isinstance(it.node, Others) else it.node
            return pressed["n"] is not None
        self._dnd.append(dnd.FileDragSource(tm, lambda: self.real_paths([pressed["n"].path()]) if pressed.get("n") else [],
                                            tm_can_start))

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

        def table_folder(pos):
            ix = ex.table.indexAt(pos)
            n = ex.proxy.data(ix, Qt.UserRole + 1) if ix.isValid() else None
            return (ix, n.path()) if n is not None and getattr(n, "is_dir", False) else None
        # hover a folder while dragging and it opens (installed after the drop target, so it sees events first)
        self._dnd.append(dnd.SpringLoad(ex.table, table_folder, lambda p: self.goto_path(p)))
        # files dropped on a tab go into that tab's folder
        self._dnd.append(dnd.FileDropTarget(
            self.tabbar, lambda pos: (self.tabs[self.tabbar.tabAt(pos)].path if self.tabbar.tabAt(pos) >= 0 else None),
            self.transfer_paths))

        # middle-click opens folders in a new background tab (like Dolphin)
        from .tabs import MiddleClick
        from .sidebar import ROLE_PATH

        def table_path(pos):
            ix = ex.table.indexAt(pos)
            n = ex.proxy.data(ix, Qt.UserRole + 1) if ix.isValid() else None
            return n.path() if n is not None and n.is_dir else None

        def tm_path(pos):
            it = tm.item_at(pos)
            n = it.node if it is not None and not isinstance(it.node, Others) else None
            return n.path() if n is not None and n.is_dir else None

        def side_path(lst):
            def f(pos):
                it = lst.itemAt(pos)
                p = it.data(ROLE_PATH) if it is not None else None
                return p if isinstance(p, str) and p and os.path.isdir(p) else None
            return f
        bg = lambda p: self.new_tab(p, switch=False)  # noqa: E731
        self._dnd += [MiddleClick(ex.table.viewport(), table_path, bg), MiddleClick(tm, tm_path, bg),
                      MiddleClick(self.sidebar.places.viewport(), side_path(self.sidebar.places), bg),
                      MiddleClick(self.sidebar.devices.viewport(), side_path(self.sidebar.devices), bg),
                      MiddleClick(self.sidebar.network.viewport(), side_path(self.sidebar.network), bg)]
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

        if self.is_virtual(paths):
            # inside an archive: read-only – open, look, copy out
            if n.is_dir and not many:
                m.addAction(icons.icon("zoom"), "Open Folder\tEnter", lambda: self.goto_node(n))
            else:
                m.addAction(icons.icon("open"), "Open\tEnter", lambda: self.open_paths(paths))
                m.addAction(icons.icon("app"), "Open With …\tCtrl+Enter", self.open_with_selected)
            m.addAction(icons.icon("eye"), "Quick Look\tSpace", self.quick_look)
            m.addSeparator()
            arc = self.archive_of(paths[0])[0].path
            m.addAction(icons.icon("download"), f"Extract to “{os.path.basename(os.path.dirname(arc))}”\tCtrl+E",
                        lambda: self.extract_members(paths, os.path.dirname(arc)))
            m.addAction(icons.icon("copy"), "Copy (paste extracts)\tCtrl+C", lambda: self.clipboard_set(False))
            m.addAction(icons.icon("link"), "Copy Path\tY", self.copy_path)
            m.exec(pos)
            return

        # --- open
        default = None if n.is_dir else fileops.default_app_for(paths[0])
        is_arc = not many and not n.is_dir and archives.is_archive(n.name)
        if is_arc:
            m.addAction(icons.icon("archive"), "Browse Archive\tEnter", lambda: self.activate_file(paths[0]))
        if n.is_dir and explorer and not many:
            m.addAction(icons.icon("zoom"), "Open Folder\tEnter", lambda: self.goto_node(n))
            m.addAction(icons.icon("plus"), "Open in New Tab\tMiddle-click", lambda: self.new_tab(paths[0]))
            m.addAction(icons.icon("sidebar"), "Open in New Window", lambda: self.new_window(paths[0]))
        elif n.is_dir:
            m.addAction(icons.icon("folder"), "Open in Atlas\tEnter", lambda: self.goto_path(paths[0]))
            m.addAction(icons.icon("plus"), "Open in New Tab", lambda: self.new_tab(paths[0]))
            m.addAction(icons.icon("sidebar"), "Open in New Window", lambda: self.new_window(paths[0]))
        else:
            launch = apps.from_file(paths[0]) if not many and n.name.endswith(".desktop") else None
            if launch is not None:
                m.addAction(openwith.app_icon(launch.icon) or icons.icon("app"), f"Launch {launch.name}\tEnter",
                            lambda: self.launch_desktop(paths[0]))
            ic = (openwith.app_icon(default.icon) if default else None) or icons.icon("open")
            key = "O" if is_arc else "" if launch else "Enter"
            m.addAction(ic, f"Open with {default.name}\t{key}" if default else f"Open\t{key}",
                        (lambda: fileops.open_default(paths[0])) if launch else (lambda: self.open_paths(paths)))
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
        if not n.is_dir and not many:
            m.addAction(icons.icon("plus"), "Show in New Tab", lambda: self.new_tab(os.path.dirname(paths[0]),
                                                                                     select=paths[0]))
        if n.is_dir and not many:
            m.addAction(icons.icon("terminal"), "Open Terminal Here\tT", lambda: self.open_terminal(paths[0]))
            if codegraph.available():
                m.addAction(icons.icon("graph"), "Build Code Graph", lambda: self.build_code_graph(paths[0]))
        if explorer:
            m.addAction(icons.icon("command"), "Run Command …\t!", self.run_command)
        m.addSeparator()

        # --- archives (Ark-style)
        arcs = [p for p, x in zip(paths, nodes) if not x.is_dir and archives.is_archive(x.name)]
        if arcs:
            name = archives.stem(os.path.basename(arcs[0])) if len(arcs) == 1 else None
            m.addAction(icons.icon("download"), (f"Extract Here  → “{name}/”" if name else "Extract Here") + "\tCtrl+E",
                        lambda: self.extract_here(arcs))
            m.addAction(icons.icon("pile"), "Extract and Replace  (archive → discard pile)\tCtrl+Shift+E",
                        lambda: self.extract_replace(arcs))
        comp = m.addMenu(icons.icon("archive"), "Compress")
        zname = os.path.basename(archives.default_name(paths, ".zip"))
        tname = os.path.basename(archives.default_name(paths, ".tar.gz"))
        comp.addAction(icons.icon("archive"), f"to “{zname}”", lambda: self.compress(".zip", paths))
        comp.addAction(icons.icon("archive"), f"to “{tname}”", lambda: self.compress(".tar.gz", paths))
        if archives.has_ark():
            comp.addSeparator()
            comp.addAction(icons.icon("app"), "With Ark … (method, password, split)",
                           lambda: self.compress_with_ark(paths))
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
            sub = m.addMenu(icons.icon("plus"), "Create New")
            self.fill_create_menu(sub)
        m.addSeparator()

        if n.is_dir and not many:
            from .state import places_store
            on_side = places_store().contains(paths[0])
            m.addAction(icons.icon("sidebar"), ("Remove from Sidebar" if on_side else "Add to Sidebar") + "\tCtrl+D",
                        lambda: self.toggle_sidebar_place(paths[0]))
        m.addSeparator()

        on_shelf = all(self.shelf.contains(x) for x in paths)
        m.addAction(icons.icon("shelf"), ("Take off the Shelf" if on_shelf else "Put on the Shelf") + "\tS",
                    self.toggle_shelf)

        # --- remove
        in_pile = all(self.pile.contains(x) for x in paths)
        m.addAction(icons.icon("pile"), ("Remove from Discard Pile" if in_pile else "Add to Discard Pile") + "\tX / Del",
                    self.toggle_pile)
        m.addAction(icons.icon("trash", theme.DANGER), "Delete Permanently …\tShift+Del",
                    lambda: self.delete_paths(paths))
        m.exec(pos)

    def _clipboard_has_files(self):
        md = QGuiApplication.clipboard().mimeData()
        return md is not None and md.hasUrls() and any(u.isLocalFile() for u in md.urls())

    def open_terminal(self, path=None):
        """T: a terminal in the current folder (or the given one)."""
        from ..core import terminal
        path = path or self.shelf_target() or os.path.expanduser("~")
        if not terminal.open_in(path):
            self.toast("No terminal found – set $TERMINAL", "error")

    def run_command(self):
        """!: run a shell command in the current folder, on the selection ({} = selected paths)."""
        from .dialogs import RunCommandDialog
        folder = self.shelf_target()
        if folder is None:
            self.toast("Open a folder first", "info", ms=2000)
            return
        paths = [p for p in self.selected_paths() if self.archive_of(p) is None]
        RunCommandDialog(self, folder, paths).exec()

    # ------------------------------------------------------------ shelf
    def _shelf_changed(self):
        self.sidebar.set_shelf(len(self.shelf))

    def shelf_target(self) -> str | None:
        """The folder "Here" means: the one shown in the Overview (not inside an archive)."""
        n = self.explorer.node
        if n is None or (self.ws is not None and self.ws.archive):
            return None
        p = n.path()
        return p if os.path.isdir(p) else None

    def toggle_shelf(self):
        """S: put the selection on the shelf, or take it off again."""
        nodes = self.selected()
        if not nodes:
            return
        paths = [n.path() for n in nodes]
        if self.is_virtual(paths):
            self._read_only()
            return
        added = self.shelf.toggle(paths)
        what = nodes[0].name if len(nodes) == 1 else f"{len(nodes)} items"
        self.record("shelf_add" if added else "shelf_remove", paths,
                    f"{'Put' if added else 'Take'} {what} {'on' if added else 'off'} the shelf")
        if len(nodes) == 1 and added and self.current_view == 0:
            self.move_selection(1)
        self.toast(f"{what} {'on' if added else 'off'} the shelf · {len(self.shelf)} items  (Ctrl+Shift+V copies "
                   f"them here)", "info", "Show", lambda: self.switch_view(8), ms=2600)

    def shelf_here(self, move: bool):
        """Copy (or move) everything on the shelf into the current folder."""
        self.shelf.prune()
        dest = self.shelf_target()
        if not self.shelf.items:
            self.toast("The shelf is empty – put files on it with S", "info", ms=2200)
            return
        if dest is None:
            self.toast("Open the folder to put them in first", "info", ms=2200)
            return
        paths = [p for p in self.shelf.items if os.path.dirname(p.rstrip("/")) != dest or not move]
        if not paths:
            self.toast("They are all here already", "info", ms=2000)
            return
        self.transfer_paths(paths, dest, move)    # a move updates the shelf to the new places when it is done

    def shelf_zip(self):
        self.shelf.prune()
        dest = self.shelf_target()
        if not self.shelf.items or dest is None:
            return
        from ..core import archives as arcs
        out = arcs.default_name([os.path.join(dest, "Shelf")], ".zip")
        self.busy_spinner.start()
        items = list(self.shelf.items)

        def done(res):
            self.busy_spinner.stop()
            self.record("copy", [res], f"Zip the shelf into {os.path.basename(res)}")
            self.after_external_change([dest])
            self.toast(f"Created {os.path.basename(res)} ({fmt.size(os.path.getsize(res))})", "ok", "Show",
                       lambda: self.goto_path(res), ms=4000)

        def fail(msg):
            self.busy_spinner.stop()
            if msg != "cancelled":
                self.toast(f"Could not zip: {msg}", "error")
        task = run_task(arcs.compress, items, out, on_done=done, on_fail=fail)
        self.ops.add(f"Zipping {len(items)} item(s) from the shelf", task, "archive", determinate=False)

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
        if not self.primary or not self.settings.value("sort/auto", False, type=bool):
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
            Command("Tools …", "grid", self.sidebar.toggle_tools, "", "tools menu clean duplicates virus popup"),
            Command("Network", "globe", lambda: self.switch_view(7), "8", "smb sftp server share connect"),
            Command("Add Google Drive …", "cloud", self.add_google_drive, "", "google drive cloud rclone mount"),
            Command("Shelf", "shelf", lambda: self.switch_view(8), "9", "collect gather basket clipboard"),
            Command("Put on / Take off the Shelf", "shelf", self.toggle_shelf, "S", "collect gather add"),
            Command("Copy Shelf Here", "copy", lambda: self.shelf_here(False), "Ctrl Shift V", "shelf paste"),
            Command("Move Shelf Here", "sort", lambda: self.shelf_here(True), "", "shelf paste move"),
            Command("Zip the Shelf Here", "archive", self.shelf_zip, "", "shelf compress pack"),
            Command("Search Inside Files …", "search", lambda: QTimer.singleShot(0, lambda: self.palette.open("?")),
                    "?", "grep ripgrep content text find in files"),
            Command("Open Terminal Here", "terminal", lambda: self.open_terminal(), "T", "shell console kitty"),
            *([Command("Build Code Graph", "graph", lambda: self.build_code_graph(), "",
                       "graphify knowledge graph code structure imports calls"),
               Command("Open Code Graph in Browser", "graph", lambda: self.open_code_graph(), "",
                       "graphify knowledge graph html"),
               Command("Code Graph Report", "doc", self.code_graph_report, "",
                       "graphify god nodes communities report")]
              if codegraph.available() else []),
            Command("Run Command on Selection …", "command", self.run_command, "!", "shell execute script"),
            Command("Undo History …", "history", self.show_undo_history, "U", "undo list revert operations"),
            Command("Connect to Server …", "link", self.connect_to_server_prompt, "", "smb sftp ssh nas share mount"),
            Command("Add / Remove Folder in Sidebar", "sidebar", self.toggle_sidebar_place, "Ctrl D",
                    "favorite bookmark pin place location"),
            Command("Rescan", "refresh", self.rescan, "Ctrl R", "refresh reload"),
            Command("New Tab", "plus", lambda: self.new_tab(), "Ctrl T", "tab open duplicate"),
            Command("New Window", "sidebar", lambda: self.new_window(), "Ctrl Alt N", "window another second"),
            *([Command("Clear Recent Folders", "trash", self.clear_recent, "", "history forget")]
              if history().items else []),
            *[Command(os.path.basename(p.rstrip("/")) or p, "clock", lambda p=p: self.goto_path(p, prefer_root=True),
                      fmt.home_short(os.path.dirname(p)), "recent history last visited " + p, "Recent")
              for p in history().recent(12)],
            *([Command("Close Tab", "x", self.close_tab, "Ctrl W", "tab")] if len(self.tabs) > 1 else []),
            *([Command("Reopen Closed Tab", "left", self.reopen_closed_tab, "Ctrl Shift T", "tab undo")]
              if self.closed_tabs else []),
            *[Command(f"Tab: {self.tabbar.tabText(i).rstrip(' …')}", "folder", lambda i=i: self.switch_tab(i),
                      f"Alt {i + 1}" if i < 8 else "", "tab switch " + fmt.home_short(t.path or ""), "Tabs")
              for i, t in enumerate(self.tabs) if len(self.tabs) > 1 and i != self.tab_i],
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
            Command("Hidden Files at the Bottom" + ("  ✓" if self.hidden_last() else ""), "eye",
                    self.toggle_hidden_last, "", "dot files last collect sort"),
            *([Command("Cancel Cut", "x", self.cancel_cut, "Esc", "clipboard")] if NodeTableModel.cut else []),
            Command("Dual View – two folders side by side" if not self.dual_on() else "Close Dual View", "sidebar",
                    lambda: self.toggle_dual(), "F3", "split pane commander two panels side"),
            *([Command("Git …  (overview, changes, graph, branches)", "git", self.open_git, "Ctrl G",
                       "git repository commit branch history graph log status"),
               Command("Git: Commit …", "git", lambda: self.open_git(1), "", "git commit stage diff changes"),
               Command("Git: History & Graph", "git", lambda: self.open_git(2), "", "git log graph commits history"),
               Command("Git: Last Change per File", "git", lambda: self.open_git(3), "", "git blame last commit files folders"),
               Command("Git: Branches", "git", lambda: self.open_git(4), "", "git branch switch checkout merge"),
               Command("Git: Pull", "download", lambda: self.git_net("pull"), "", "git pull remote update"),
               Command("Git: Push", "up", lambda: self.git_net("push"), "", "git push remote upload"),
               Command("Git: Fetch", "refresh", lambda: self.git_net("fetch"), "", "git fetch remote")]
              if self.explorer.model.git is not None else []),
            Command("Rename … (several items: pattern, numbering)", "file", self.rename_selected, "F2",
                    "batch rename bulk multiple replace numbering"),
            Command("New Folder", "plus", self.new_folder, "Ctrl Shift N"),
            Command("Extract Here", "download", self.extract_here, "Ctrl E", "unzip untar archive unpack ark"),
            Command("Extract and Replace (archive to discard pile)", "download", self.extract_replace, "Ctrl Shift E",
                    "unzip untar archive unpack remove"),
            Command("Compress to ZIP", "archive", lambda: self.compress(".zip"), "", "zip archive pack"),
            Command("Compress to tar.gz", "archive", lambda: self.compress(".tar.gz"), "", "tar gzip archive pack"),
            *([Command("Compress with Ark …", "app", self.compress_with_ark, "", "archive 7z password split volume")]
              if archives.has_ark() else []),
            Command("New File", "plus", lambda: self.new_file(blank=True), "Ctrl N", "create file touch"),
            Command("New File from Template …", "doc", self.create_menu, "", "create text markdown script template"),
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
            if not isinstance(path, str) or not os.path.isdir(path):
                continue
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
        if ctrl and alt and not shift and key == Qt.Key_N:
            self.new_window()
            return True
        if ctrl and not alt:
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.open_with_selected()
                return True
            if key == Qt.Key_T:
                self.reopen_closed_tab() if shift else self.new_tab()
                return True
            if key == Qt.Key_W and not shift:
                self.close_tab()
                return True
            if key in (Qt.Key_Tab, Qt.Key_Backtab):
                self.switch_tab(self.tab_i + (-1 if shift or key == Qt.Key_Backtab else 1))
                return True
            if key in (Qt.Key_PageDown, Qt.Key_PageUp) and not shift:
                self.switch_tab(self.tab_i + (1 if key == Qt.Key_PageDown else -1))
                return True
            if key == Qt.Key_Comma:
                self.show_settings()
                return True
            if key == Qt.Key_D and not shift and not typing:
                self.toggle_sidebar_place()
                return True
            if key in (Qt.Key_K, Qt.Key_P) and not shift:
                self.palette.open()
                return True
            if key == Qt.Key_L and shift:
                if self.current_view != 0:
                    self.switch_view(0)
                self.explorer.crumbs.start_edit()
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
            if key == Qt.Key_G and not shift:
                self.open_git()
                return True
            if Qt.Key_1 <= key <= Qt.Key_9:
                self.switch_view(key - Qt.Key_1)
                return True
        if key == Qt.Key_F3 and self.current_view == 0:
            self.toggle_dual()
            return True
        if key in (Qt.Key_F5, Qt.Key_F6) and self.dual_on() and not typing:
            self.copy_to_other_side(move=key == Qt.Key_F6)
            return True
        if key == Qt.Key_F5:
            self.rescan()
            return True
        if key == Qt.Key_F1:
            self.show_help()
            return True
        if alt and not ctrl:
            if Qt.Key_1 <= key <= Qt.Key_9:
                n = key - Qt.Key_1
                self.switch_tab(len(self.tabs) - 1 if key == Qt.Key_9 else min(n, len(self.tabs) - 1))
                return True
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

        # --- dual view: the right pane and Tab between the sides
        if self.dual_on() and self.current_view == 0:
            if key == Qt.Key_Tab and isinstance(fw, QAbstractItemView):
                self.switch_side()
                return True
            if fw is self.pane.table and self.pane.handle_key(key, mods, text):
                return True
            if fw is self.pane.table and key == Qt.Key_Escape:
                if self.pane.table.marking():
                    self.pane.table.clear_marks()
                else:
                    self.cancel_cut()
                return True
            if fw is self.pane.table and text in ("h", "l", "c", "t", "v"):
                return True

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
            if key == Qt.Key_E:
                self.extract_replace() if shift else self.extract_here()
                return True
            if key == Qt.Key_N:
                self.new_file(blank=True)
                return True
            if key == Qt.Key_C:
                self.clipboard_set(False)
                return True
            if key == Qt.Key_X:
                self.clipboard_set(True)
                return True
            if key == Qt.Key_V and shift:
                self.shelf_here(False)
                return True
            if key == Qt.Key_V:
                self.clipboard_paste()
                return True
            return False

        if key == Qt.Key_Delete:
            if shift:
                paths = self.selected_paths()
                if paths:
                    self.delete_paths(paths, confirm=False)
            else:
                self.pile_selected()
            return True
        if key == Qt.Key_F2:
            self.rename_selected()
            return True
        if key == Qt.Key_Escape:
            if self.quicklook.isVisible():
                self.quicklook.close()
                return True
            if NodeTableModel.cut and not (isinstance(fw, FileTable) and fw.marking()):
                return self.cancel_cut()   # marks are cleared first (by the table), then the cut
            return False

        # --- navigation keys while the focus is stuck elsewhere (a clicked button, or nothing after switching
        #     back to Atlas): the list gets the focus back and handles the key
        if key in NAV_KEYS and not typing and not ctrl and not alt and \
                not isinstance(fw, (QAbstractItemView, QAbstractSlider)):
            v = self.key_view()
            if v is not None and v.isVisible():
                self.restore_key_focus(force=True)
                QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, key, e.modifiers(), e.text()))
                return True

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

        if text and text in "123456789" and not mods & ~Qt.ShiftModifier:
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
        if text == "s":
            self.toggle_shelf()
            return True
        if text == "T":
            self.open_terminal()
            return True
        if text == "!":
            self.run_command()
            return True
        if text == "U":
            self.show_undo_history()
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
        others = [w for w in WINDOWS if w is not self]
        if self.ops.running() and not others and not self.confirm("Operations still running",
                                                   f"{self.ops.running()} copy/extract operation(s) are still running. "
                                                   "Quit and cancel them? Unfinished files are removed.", "Quit"):
            e.ignore()
            return
        self._save_tabs()
        for w in self.scanning_workspaces():
            w.task.cancel()
        for w in self.refreshing_workspaces():
            w.refresh_task.cancel()
        if self in WINDOWS:
            WINDOWS.remove(self)
        if self.primary and others:
            others[0].primary = True          # it keeps the tabs and auto-sort from now on
            others[0]._save_tabs()
            others[0].set_autosort(others[0].settings.value("sort/auto", False, type=bool), quiet=True)
        super().closeEvent(e)

    # ================================================================== windows
    def new_window(self, path: str | None = None):
        """Another Atlas window (Ctrl+Alt+N) – at `path`, or where this one is."""
        if path is None and self.explorer.node is not None and self.current_view == 0:
            path = self.explorer.node.path()
        w = MainWindow(path or os.path.expanduser("~"), restore=False)
        w.resize(self.size())
        w.show()
        return w

    # ================================================================== visit history
    def note_visit(self, node):
        """A folder is shown: it counts as visited if you stay a moment (passing through doesn't count)."""
        if node is None or (self.ws is not None and self.ws.archive):
            return
        self._visit_path = node.path()
        self._visit_timer.start()
        self.update_live_watch()

    def _count_visit(self):
        p = getattr(self, "_visit_path", None)
        if p and self.explorer.node is not None and self.explorer.node.path() == p and os.path.isdir(p):
            history().record(p)

    def clear_recent(self):
        history().clear()
        self.toast("Recent folders cleared", "info", ms=1800)
