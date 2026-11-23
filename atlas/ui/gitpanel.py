"""Git panel (click the ⎇ branch chip or Ctrl+G): overview, changes with staging and commit, history with the
commit graph, last change per file and folder, branches, remotes (fetch, pull, push, open in the browser)
and Git settings."""
from __future__ import annotations

import os
import subprocess
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen, QSyntaxHighlighter, QTextCharFormat,
                           QKeySequence)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFrame, QHeaderView, QInputDialog,
                               QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter,
                               QStackedWidget, QStyle, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..core import fmt, gitrepo
from . import icons, theme
from .models import GIT_COLORS
from .widgets import button, hbox, label, run_task, vbox

LANE_COLORS = ["#0a84ff", "#30d158", "#ff9f0a", "#bf5af2", "#ff453a", "#64d2ff", "#ffd60a", "#ff6482"]
COMMIT_ROLE = Qt.UserRole + 10
SORT_ROLE = Qt.UserRole + 11
LW = 14   # lane width


def _ago(ts):
    return fmt.ago(ts) if ts else "—"


class _Item(QTableWidgetItem):
    def __lt__(self, other):
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                pass
        return super().__lt__(other)


def _item(text, color=None, sort=None, tip=None, bold=False):
    it = _Item(text)
    if color:
        it.setForeground(QColor(color))
    if sort is not None:
        it.setData(SORT_ROLE, sort)
    if tip:
        it.setToolTip(tip)
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    return it


def _table(headers, stretch=0):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(28)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setWordWrap(False)
    h = t.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    h.setHighlightSections(False)
    for i in range(len(headers)):
        h.setSectionResizeMode(i, QHeaderView.Stretch if i == stretch else QHeaderView.ResizeToContents)
    return t


def _card(title, *rows):
    f = QFrame()
    f.setObjectName("GCard")
    f.setStyleSheet(f"QFrame#GCard {{ background: {theme.CARD}; border: 1px solid {theme.BORDER2}; border-radius: 10px; }}"
                    f"QFrame#GCard QLabel {{ background: transparent; }}")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 10, 14, 12)
    lay.setSpacing(3)
    cap = label(title.upper(), "Faint")
    cap.setStyleSheet("font-size: 11px; font-weight: 700; letter-spacing: 0.5px;")
    lay.addWidget(cap)
    for r in rows:
        lay.addWidget(r) if isinstance(r, QWidget) else lay.addLayout(r)
    lay.addStretch(1)
    return f


class DiffHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.f_add = QTextCharFormat()
        self.f_add.setForeground(QColor("#5fd97a"))
        self.f_del = QTextCharFormat()
        self.f_del.setForeground(QColor("#ff6b61"))
        self.f_hunk = QTextCharFormat()
        self.f_hunk.setForeground(QColor("#64d2ff"))
        self.f_meta = QTextCharFormat()
        self.f_meta.setForeground(QColor(theme.TEXT3))
        self.f_meta.setFontWeight(QFont.Bold)

    def highlightBlock(self, text):
        if text.startswith(("+++", "---", "diff ", "index ", "new file", "deleted file", "commit ")):
            self.setFormat(0, len(text), self.f_meta)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.f_add)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.f_del)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.f_hunk)
        elif "|" in text and (text.rstrip().endswith(("+", "-")) or "Bin " in text):
            i = text.index("|")
            self.setFormat(i, len(text) - i, self.f_hunk)


def _code_view():
    v = QPlainTextEdit()
    v.setReadOnly(True)
    v.setLineWrapMode(QPlainTextEdit.NoWrap)
    f = QFont(theme.MONO)
    f.setPixelSize(12)
    v.setFont(f)
    v.setStyleSheet(f"QPlainTextEdit {{ background: {theme.BG}; border: 1px solid {theme.BORDER}; border-radius: 8px; "
                    f"padding: 6px; }}")
    v._hl = DiffHighlighter(v.document())
    return v


# ====================================================================== graph
class GraphDelegate(QStyledItemDelegate):
    """Commit graph lanes, ref chips and the subject in one column."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel

    def paint(self, p: QPainter, opt, index):
        c: gitrepo.Commit = index.data(COMMIT_ROLE)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        if c is None:
            return
        selected = bool(opt.state & QStyle.State_Selected)
        r = opt.rect
        x0 = r.left() + 8
        yc = r.center().y() + 0.5
        top, bot = r.top(), r.bottom() + 1

        def X(i):
            return x0 + i * LW + LW / 2

        def col(i):
            return QColor(LANE_COLORS[i % len(LANE_COLORS)])

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(Qt.NoBrush)

        def seg(xa, ya, xb, yb, color):
            p.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap))
            if xa == xb:
                p.drawLine(QPointF(xa, ya), QPointF(xb, yb))
            else:
                path = QPainterPath(QPointF(xa, ya))
                my = (ya + yb) / 2
                path.cubicTo(QPointF(xa, my), QPointF(xb, my), QPointF(xb, yb))
                p.drawPath(path)

        for i, h in enumerate(c.top):
            if h is None:
                continue
            if h == c.hash:
                seg(X(i), top, X(c.col), yc, col(i))
            else:
                seg(X(i), top, X(i), yc, col(i))
        for i, h in enumerate(c.bottom):
            if h is None:
                continue
            passing = i != c.col and i < len(c.top) and c.top[i] == h and c.top[i] != c.hash
            if passing:
                seg(X(i), yc, X(i), bot, col(i))
            if i == c.col or i in c.merges:
                seg(X(c.col), yc, X(i), bot, col(i))
        # the dot
        head = any(ref.startswith("HEAD") for ref in c.refs)
        dot = QPointF(X(c.col), yc)
        p.setPen(QPen(col(c.col), 2))
        if len(c.parents) > 1:
            p.setBrush(QColor(theme.PANEL))
            p.drawEllipse(dot, 4, 4)
        else:
            p.setBrush(col(c.col))
            p.drawEllipse(dot, 4, 4)
        if head:
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(dot, 7, 7)
        lanes = max(len(c.top), len(c.bottom), c.col + 1)
        x = int(x0 + lanes * LW + 8)
        # ref chips
        f = QFont(opt.font)
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        for ref in c.refs:
            text, bg = ref, "#2d5a3c"
            if ref.startswith("HEAD -> "):
                text, bg = ref[8:], "#1f6f3f"
            elif ref == "HEAD":
                text, bg = "HEAD", "#6b4f1d"
            elif ref.startswith("tag: "):
                text, bg = "🏷 " + ref[5:], "#6b5d1d"
            elif "/" in ref:
                bg = "#1f4c7d"
            w = fm.horizontalAdvance(text) + 12
            if x + w > r.right() - 60:
                break
            rr = QRectF(x, yc - 9, w, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(rr, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(rr, Qt.AlignCenter, text)
            x += w + 5
        p.setFont(opt.font)
        p.setPen(QColor("#ffffff") if selected else QColor(theme.TEXT))
        tr = QRect(x + 2, r.top(), max(0, r.right() - x - 6), r.height())
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(c.subject, Qt.ElideRight, tr.width()))
        p.restore()


# ====================================================================== panel
class GitPanel(QWidget):
    TABS = ["Overview", "Changes", "History", "Files", "Branches", "Settings"]

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.root: str | None = None
        self.folder: str | None = None
        self.commits: list[gitrepo.Commit] = []
        self.changes: list[gitrepo.Change] = []
        self.branch_list: list[gitrepo.Branch] = []
        self.remote_map: dict = {}
        self._tasks = []
        self._prev_focus = None
        self.hide()
        self.setFocusPolicy(Qt.StrongFocus)
        self.frame = QFrame(self)
        self.frame.setObjectName("gp")
        self.frame.setStyleSheet(f"QFrame#gp {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER2}; "
                                 f"border-radius: 12px; }}")

        # header ------------------------------------------------------
        ic = QLabel()
        ic.setPixmap(icons.pixmap("git", theme.ACCENT, 22, 1.8))
        ic.setFixedSize(24, 24)
        self.title = label("Git", "Title")
        self.sub = label("", "Faint")
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.branch_btn = button("main", "git", tip="Switch branch")
        self.branch_btn.clicked.connect(self._branch_menu)
        self.sync_lbl = label("", "Muted")
        self.b_fetch = button("Fetch", "refresh", tip="Get the latest from all remotes (does not change your files)",
                              on_click=lambda: self.net("fetch"))
        self.b_pull = button("Pull", "download", tip="Bring in new commits from the remote (fast-forward only)",
                             on_click=lambda: self.net("pull"))
        self.b_push = button("Push", "up", "primary", tip="Upload your commits to the remote",
                             on_click=lambda: self.net("push"))
        self.b_web = button("Remote", "open", tip="Open the repository in the browser", on_click=self.open_remote)
        self.b_close = QPushButton()
        self.b_close.setProperty("variant", "ghost")
        self.b_close.setIcon(icons.icon("x", theme.TEXT2, 16))
        self.b_close.setToolTip("Close (Esc)")
        self.b_close.setFixedSize(30, 28)
        self.b_close.clicked.connect(self.close)
        titles = vbox(self.title, self.sub, spacing=0)
        head = hbox(ic, spacing=10)
        head.addLayout(titles, 1)
        for w in (self.branch_btn, self.sync_lbl, 8, self.b_fetch, self.b_pull, self.b_push, self.b_web, self.b_close):
            head.addSpacing(w) if isinstance(w, int) else head.addWidget(w)

        # tabs --------------------------------------------------------
        self.tab_btns = []
        tabs = hbox(spacing=2)
        for i, name in enumerate(self.TABS):
            b = QPushButton(name)
            b.setProperty("variant", "segment")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"{name}  ({i + 1})")
            b.clicked.connect(lambda _=False, i=i: self.show_tab(i))
            self.tab_btns.append(b)
            tabs.addWidget(b)
        tabs.addStretch(1)
        self.hint = label("1–6 tabs · Esc close", "Faint")
        tabs.addWidget(self.hint)
        self.stack = QStackedWidget()
        for build in (self._build_overview, self._build_changes, self._build_history, self._build_files,
                      self._build_branches, self._build_settings):
            self.stack.addWidget(build())

        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addLayout(head)
        lay.addLayout(tabs)
        lay.addWidget(self.stack, 1)

    # ------------------------------------------------------------ pages
    def _build_overview(self):
        w = QWidget()
        self.ov_branch = label("", None)
        self.ov_branch.setStyleSheet("font-size: 17px; font-weight: 700;")
        self.ov_branch_sub = label("", "Muted", wrap=True)
        self.ov_tree = label("", None)
        self.ov_tree.setStyleSheet("font-size: 17px; font-weight: 700;")
        self.ov_tree_sub = label("", "Muted", wrap=True)
        self.ov_last = label("", None, wrap=True)
        self.ov_last.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.ov_last_sub = label("", "Muted", wrap=True)
        self.ov_remote = label("", None, wrap=True)
        self.ov_remote.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.ov_remote.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ov_remote_sub = label("", "Muted", wrap=True)
        cards = hbox(_card("Branch", self.ov_branch, self.ov_branch_sub),
                     _card("Working tree", self.ov_tree, self.ov_tree_sub),
                     _card("Last commit", self.ov_last, self.ov_last_sub),
                     _card("Remote", self.ov_remote, self.ov_remote_sub), spacing=10)
        self.ov_commits = _table(["Recent commits", "Author", "When"])
        self.ov_commits.itemDoubleClicked.connect(lambda it: self._goto_commit(self.ov_commits.item(it.row(), 0).data(COMMIT_ROLE)))
        self.ov_files = _table(["Recently changed files", "Commit", "When"])
        self.ov_files.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
        self.ov_files.horizontalHeader().resizeSection(1, 220)
        self.ov_files.itemDoubleClicked.connect(lambda it: self._reveal(self.ov_files.item(it.row(), 0).data(SORT_ROLE)))
        self.ov_files.setToolTip("Double-click to show the file in Atlas")
        self.ov_commits.setToolTip("Double-click to open it in History")
        self.ov_commits.setItemDelegateForColumn(0, GraphDelegate(self))
        sp = QSplitter(Qt.Horizontal)
        sp.addWidget(self.ov_commits)
        sp.addWidget(self.ov_files)
        sp.setSizes([500, 500])
        cards_w = QWidget()
        cards_w.setLayout(cards)
        cards_w.setFixedHeight(118)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(cards_w)
        lay.addWidget(sp, 1)
        return w

    def _build_changes(self):
        w = QWidget()
        self.ch_table = _table(["", "File", "State"], stretch=1)
        self.ch_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.ch_table.itemSelectionChanged.connect(self._show_diff)
        self.ch_table.itemDoubleClicked.connect(lambda *_: self._toggle_stage())
        self.ch_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.ch_table.customContextMenuRequested.connect(self._changes_menu)
        self.ch_table.setToolTip("Double-click or Space: stage / unstage")
        self.ch_table.installEventFilter(self)
        self.b_stage = button("Stage", "plus", tip="Add to the next commit (Space)", on_click=lambda: self._stage(True))
        self.b_unstage = button("Unstage", "undo", tip="Take out of the next commit", on_click=lambda: self._stage(False))
        self.b_stage_all = button("Stage All", "check", on_click=self._stage_all)
        self.b_discard = button("Discard …", "trash", "danger", tip="Throw away the changes of the selected files",
                                on_click=self._discard)
        self.b_stash = button("Stash", "archive", tip="Put all changes aside (git stash -u)", on_click=self._stash)
        self.b_pop = button("Pop Stash", "download", tip="Bring the last stashed changes back", on_click=self._pop)
        left = QWidget()
        left.setLayout(vbox(self.ch_table, hbox(self.b_stage, self.b_unstage, self.b_stage_all, None, spacing=6),
                            hbox(self.b_discard, None, self.b_stash, self.b_pop, spacing=6), spacing=6))
        self.diff = _code_view()
        sp = QSplitter(Qt.Horizontal)
        sp.addWidget(left)
        sp.addWidget(self.diff)
        sp.setSizes([420, 600])
        self.msg = QPlainTextEdit()
        self.msg.setPlaceholderText("Commit message  (Ctrl+Enter to commit)")
        self.msg.setFixedHeight(64)
        self.msg.installEventFilter(self)
        self.amend = QCheckBox("Amend last commit")
        self.b_commit = button("Commit", "check", "primary", "Ctrl Enter", on_click=lambda: self.do_commit(False))
        self.b_commit_push = button("Commit && Push", "up", on_click=lambda: self.do_commit(True))
        bottom = hbox(self.msg, 1, vbox(self.b_commit, self.b_commit_push, self.amend, spacing=4), spacing=10)
        w.setLayout(vbox(sp, bottom, spacing=10))
        return w

    def _build_history(self):
        w = QWidget()
        self.h_all = QCheckBox("All branches")
        self.h_all.setChecked(self.main.settings.value("git/all_branches", True, type=bool))
        self.h_all.toggled.connect(lambda on: (self.main.settings.setValue("git/all_branches", on), self.load_history()))
        self.h_here = QCheckBox("Only this folder")
        self.h_here.setToolTip("Show only commits that touched the folder open in Atlas")
        self.h_here.toggled.connect(lambda *_: self.load_history())
        self.h_count = label("", "Faint")
        self.h_table = _table(["Graph & message", "Author", "When", "Commit"])
        self.h_table.setItemDelegateForColumn(0, GraphDelegate(self))
        self.h_table.itemSelectionChanged.connect(self._show_commit)
        self.h_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.h_table.customContextMenuRequested.connect(self._commit_menu)
        self.h_table.setMouseTracking(False)
        self.h_detail = _code_view()
        sp = QSplitter(Qt.Vertical)
        sp.addWidget(self.h_table)
        sp.addWidget(self.h_detail)
        sp.setSizes([420, 200])
        w.setLayout(vbox(hbox(self.h_all, 14, self.h_here, None, self.h_count), sp, spacing=8))
        return w

    def _build_files(self):
        w = QWidget()
        self.f_head = label("", "Muted")
        self.f_head.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.f_up = button("Up", "up", tip="Parent folder (Backspace)", on_click=self._files_up)
        self.f_table = _table(["Name", "Last change", "Author", "When"], stretch=1)
        self.f_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.f_table.horizontalHeader().resizeSection(0, 260)
        self.f_table.setSortingEnabled(True)
        self.f_table.itemDoubleClicked.connect(self._files_open)
        self.f_table.setToolTip("Double-click: open the folder / show the file in Atlas")
        self.f_table.installEventFilter(self)
        w.setLayout(vbox(hbox(self.f_up, self.f_head, 1, spacing=10), self.f_table, spacing=8))
        return w

    def _files_up(self):
        if self.folder and self.root and os.path.normpath(self.folder) != os.path.normpath(self.root):
            self.folder = os.path.dirname(self.folder)
            self.load_files()

    def _build_branches(self):
        w = QWidget()
        self.br_table = _table(["", "Branch", "Tracks", "Last commit", "When"], stretch=3)
        self.br_table.itemDoubleClicked.connect(lambda *_: self._switch_selected())
        self.br_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.br_table.customContextMenuRequested.connect(self._branch_ctx)
        b_switch = button("Switch To", "check", "primary", "Enter", on_click=self._switch_selected)
        b_new = button("New Branch …", "plus", on_click=lambda: self._new_branch())
        b_merge = button("Merge Into Current …", "sort", on_click=self._merge_selected)
        b_del = button("Delete …", "trash", "danger", on_click=self._delete_selected)
        self.rm_table = _table(["Remote", "URL", ""], stretch=1)
        self.rm_table.setMaximumHeight(140)
        self.rm_table.itemDoubleClicked.connect(lambda it: self._open_url(self.rm_table.item(it.row(), 1).text()))
        self.rm_table.setToolTip("Double-click to open in the browser")
        w.setLayout(vbox(self.br_table, hbox(b_switch, b_new, b_merge, None, b_del, spacing=6),
                         label("Remotes", "Muted"), self.rm_table, spacing=8))
        return w

    def _build_settings(self):
        from .settings_view import SettingRow, Switch
        w = QWidget()
        s = self.main.settings
        rows = []

        def sw(key, default, title, desc, after=None):
            x = Switch()
            x.setChecked(s.value(key, default, type=bool))

            def changed(on):
                s.setValue(key, on)
                if after:
                    after(on)
            x.toggled.connect(changed)
            rows.append(SettingRow(title, desc, x))
            return x
        self.s_col = sw("git/column", True, "Git column in file lists",
                        "Show M / A / U / D / R / C and • for folders with changes next to each item.",
                        lambda on: self.main.explorer.set_git(self.main.explorer.model.git))
        self.s_untracked = sw("git/untracked", True, "Count untracked files",
                              "New files that are not in Git yet are marked U and counted as changes.",
                              lambda on: self.main._git_changed())
        self.s_fetch = sw("git/autofetch", False, "Fetch when opening this panel",
                          "Quietly fetch from the remotes each time the Git panel opens, so ↑ ↓ stays current.")
        self.s_rebase = sw("git/pull_rebase", False, "Pull with rebase",
                           "Put your local commits on top of the remote ones instead of stopping when both have "
                           "new commits (git pull --rebase).")
        box = QWidget()
        box.setMaximumWidth(720)
        box.setLayout(vbox(*rows, None, spacing=4))
        w.setLayout(vbox(box, None))
        return w

    # ------------------------------------------------------------ open / close
    def open(self, root: str, folder: str | None = None, tab: int | None = None):
        self._prev_focus = QApplication.focusWidget()
        self.root = root
        self.folder = folder if folder and (folder + "/").startswith(root.rstrip("/") + "/") else root
        self.place()
        self.title.setText(os.path.basename(root.rstrip("/")) or root)
        self.sub.setText(fmt.home_short(root))
        self.show()
        self.raise_()
        self.reload()
        self.show_tab(tab if tab is not None else int(self.main.settings.value("git/tab", 0) or 0))
        self.setFocus()
        if self.s_fetch.isChecked() and self.remote_map:
            self.net("fetch", quiet=True)

    def place(self):
        self.setGeometry(self.main.rect())
        w = min(1240, self.width() - 40)
        h = self.height() - 48
        self.frame.setGeometry((self.width() - w) // 2, 24, w, h)

    def close(self):
        self.hide()
        if self._prev_focus is not None:
            try:
                self._prev_focus.setFocus()
            except RuntimeError:
                pass
        return True

    def show_tab(self, i):
        i = max(0, min(i, len(self.TABS) - 1))
        for j, b in enumerate(self.tab_btns):
            b.setChecked(j == i)
        self.stack.setCurrentIndex(i)
        self.main.settings.setValue("git/tab", i)
        if i == 2 and not self.commits:
            self.load_history()
        if i == 3:
            self.load_files()
        if i == 1:
            self.ch_table.setFocus()
        elif i == 2:
            self.h_table.setFocus()
        elif i == 4:
            self.br_table.setFocus()

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 130))

    def mousePressEvent(self, e):
        if not self.frame.geometry().contains(e.position().toPoint()):
            self.close()

    def keyPressEvent(self, e):
        k = e.key()
        fw = QApplication.focusWidget()
        typing = isinstance(fw, (QPlainTextEdit,)) and not fw.isReadOnly()
        if k == Qt.Key_Escape:
            self.close()
            return
        if not typing and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier) and Qt.Key_1 <= k <= Qt.Key_6:
            self.show_tab(k - Qt.Key_1)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter) and fw is self.br_table:
            self._switch_selected()
            return
        super().keyPressEvent(e)

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.KeyPress:
            if obj is self.msg and e.key() in (Qt.Key_Return, Qt.Key_Enter) and e.modifiers() & Qt.ControlModifier:
                self.do_commit(False)
                return True
            if obj is self.msg and e.key() == Qt.Key_Escape:
                self.close()
                return True
            if obj is self.f_table and e.key() in (Qt.Key_Backspace,):
                self._files_up()
                return True
            if obj is self.f_table and e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.f_table.currentItem():
                self._files_open(self.f_table.currentItem())
                return True
            if obj is self.ch_table and e.key() == Qt.Key_Space:
                self._toggle_stage()
                return True
        return False

    # ------------------------------------------------------------ data
    def _git(self, fn, *args, ok=None, refresh_files=False, **kw):
        """Run a quick local git action; errors become a toast."""
        try:
            out = fn(self.root, *args, **kw)
        except (gitrepo.GitError, subprocess.TimeoutExpired, OSError) as e:
            self.main.toast(self._short(str(e)), "error", ms=7000)
            return None
        if ok:
            self.main.toast(ok, "ok")
        self.reload()
        if refresh_files:
            self.main.after_external_change([self.root])
        else:
            self.main._git_changed()
        return out if out is not None else True

    @staticmethod
    def _short(msg):
        lines = [l for l in msg.strip().splitlines() if l.strip() and not l.startswith("hint:")]
        return "\n".join(lines[-3:])[:400] or "Git failed"

    def reload(self):
        root = self.root
        if not root:
            return
        untracked = self.main.settings.value("git/untracked", True, type=bool)
        try:
            self.changes = gitrepo.changes(root, untracked)
            self.branch_list = gitrepo.branches(root)
            self.remote_map = gitrepo.remotes(root)
        except (gitrepo.GitError, subprocess.TimeoutExpired, OSError) as e:
            self.main.toast(self._short(str(e)), "error")
            return
        from ..core import gitstatus
        st = gitstatus.status(root, untracked=untracked)
        self.status = st
        cur = st.branch or "detached HEAD"
        self.branch_btn.setText(cur)
        ab = []
        if st.ahead:
            ab.append(f"↑{st.ahead} to push")
        if st.behind:
            ab.append(f"↓{st.behind} to pull")
        local = next((b for b in self.branch_list if b.current), None)
        self.sync_lbl.setText("  ".join(ab) if ab else ("in sync" if local and local.upstream else
                                                         ("no upstream" if self.remote_map else "local only")))
        has_remote = bool(self.remote_map)
        for b in (self.b_fetch, self.b_pull, self.b_push, self.b_web):
            b.setEnabled(has_remote)
        self.b_web.setEnabled(has_remote and any(gitrepo.web_url(u) for u in self.remote_map.values()))
        self._fill_overview(st, local)
        self._fill_changes()
        self._fill_branches()
        self.tab_btns[1].setText(f"Changes ({len(self.changes)})" if self.changes else "Changes")
        if self.stack.currentIndex() == 2 or self.commits:
            self.load_history()

    def _fill_overview(self, st, local):
        self.ov_branch.setText(st.branch or "detached HEAD")
        if local and local.upstream:
            sync = []
            if st.ahead:
                sync.append(f"{st.ahead} commit{'s' if st.ahead != 1 else ''} to push")
            if st.behind:
                sync.append(f"{st.behind} to pull")
            self.ov_branch_sub.setText(f"tracks {local.upstream}\n" + (", ".join(sync) if sync else "up to date with it"))
        else:
            self.ov_branch_sub.setText("no upstream branch yet – Push sets it up" if self.remote_map else
                                       "no remote configured")
        staged = sum(1 for c in self.changes if c.staged)
        untracked = sum(1 for c in self.changes if c.untracked)
        modified = len(self.changes) - untracked
        if not self.changes:
            self.ov_tree.setText("Clean")
            self.ov_tree_sub.setText("nothing to commit")
        else:
            self.ov_tree.setText(f"{len(self.changes)} changed")
            self.ov_tree_sub.setText(f"{modified} changed · {untracked} new · {staged} staged")
        try:
            last = gitrepo.log(self.root, 1, all_refs=False)
        except gitrepo.GitError:
            last = []
        if last:
            c = last[0]
            self.ov_last.setText(c.subject)
            self.ov_last_sub.setText(f"{c.author} · {_ago(c.time)} · {c.short}")
        else:
            self.ov_last.setText("No commits yet")
            self.ov_last_sub.setText("")
        if self.remote_map:
            name, url = next(iter(self.remote_map.items()))
            web = gitrepo.web_url(url)
            self.ov_remote.setText(web.split("://", 1)[1] if web else url)
            more = f" · +{len(self.remote_map) - 1} more" if len(self.remote_map) > 1 else ""
            self.ov_remote_sub.setText(f"{name}{more} · Fetch, Pull and Push are at the top")
        else:
            self.ov_remote.setText("None")
            self.ov_remote_sub.setText("git remote add origin <url> to connect one")
        # recent commits + files
        try:
            recent = gitrepo.log(self.root, 12, all_refs=False)
            files = gitrepo.recent_files(self.root, 30)[:40]
        except gitrepo.GitError:
            recent, files = [], []
        t = self.ov_commits
        t.setRowCount(len(recent))
        for r, c in enumerate(recent):
            a = _item(c.subject, tip=f"{c.hash}\n{c.subject}")
            a.setData(COMMIT_ROLE, c)
            t.setItem(r, 0, a)
            t.setItem(r, 1, _item(c.author, theme.TEXT2))
            t.setItem(r, 2, _item(_ago(c.time), theme.TEXT2))
        t = self.ov_files
        t.setRowCount(len(files))
        for r, (path, ts, subj) in enumerate(files):
            exists = os.path.exists(os.path.join(self.root, path))
            a = _item(path, theme.TEXT if exists else theme.TEXT3, tip=path + ("" if exists else "\n(deleted since)"))
            a.setData(SORT_ROLE, os.path.join(self.root, path))
            a.setIcon(icons.node_icon(False, fmt.category(path)))
            t.setItem(r, 0, a)
            t.setItem(r, 1, _item(subj, theme.TEXT2))
            t.setItem(r, 2, _item(_ago(ts), theme.TEXT2))

    def _fill_changes(self):
        t = self.ch_table
        keep = {t.item(r, 1).text() for r in range(t.rowCount()) if t.item(r, 1) and t.item(r, 1).isSelected()}
        t.blockSignals(True)
        t.setRowCount(len(self.changes))
        names = {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied", "U": "conflict",
                 "?": "new"}
        for r, ch in enumerate(sorted(self.changes, key=lambda c: (not c.staged, c.path.lower()))):
            code = "U" if ch.untracked else ("C" if "U" in (ch.x + ch.y) else
                                              ("D" if "D" in (ch.x + ch.y) else ("A" if ch.x == "A" else
                                                                               ("R" if ch.x == "R" else "M"))))
            c = _item(code, GIT_COLORS.get(code, theme.TEXT2), bold=True)
            c.setTextAlignment(Qt.AlignCenter)
            c.setData(COMMIT_ROLE, ch)
            t.setItem(r, 0, c)
            t.setItem(r, 1, _item(ch.path, tip=ch.path))
            state = []
            if ch.staged:
                state.append("✓ staged " + names.get(ch.x, ""))
            if ch.unstaged and not ch.untracked:
                state.append(names.get(ch.y, "changed"))
            if ch.untracked:
                state.append("new, not staged")
            t.setItem(r, 2, _item(" · ".join(state), theme.OK if ch.staged and not ch.unstaged else theme.TEXT2))
        for r in range(t.rowCount()):
            if t.item(r, 1).text() in keep:
                t.selectRow(r)
        t.blockSignals(False)
        staged = any(c.staged for c in self.changes)
        self.b_commit.setText("Commit" if staged else (f"Commit All ({len(self.changes)})" if self.changes else "Commit"))
        self.b_commit.setEnabled(bool(self.changes) or self.amend.isChecked())
        self.b_commit_push.setEnabled(bool(self.changes) and bool(self.remote_map))
        self.b_pop.setEnabled(bool(gitrepo.stash_list(self.root)))
        self.b_stash.setEnabled(bool(self.changes))
        if not self.changes:
            self.diff.setPlainText("Nothing to commit – the working tree is clean.")
        else:
            self._show_diff()

    def _fill_branches(self):
        t = self.br_table
        bl = sorted(self.branch_list, key=lambda b: (b.remote, not b.current, -b.time))
        t.setRowCount(len(bl))
        for r, b in enumerate(bl):
            mark = _item("●" if b.current else "", theme.OK)
            mark.setData(COMMIT_ROLE, b)
            t.setItem(r, 0, mark)
            t.setItem(r, 1, _item(b.name, theme.TEXT if not b.remote else "#8ab8ff", bold=b.current))
            track = b.upstream + (f"  [{b.track}]" if b.track else "")
            t.setItem(r, 2, _item(track, theme.TEXT2))
            t.setItem(r, 3, _item(b.subject, theme.TEXT2))
            t.setItem(r, 4, _item(_ago(b.time), theme.TEXT2))
        rt = self.rm_table
        rt.setRowCount(len(self.remote_map))
        for r, (name, url) in enumerate(self.remote_map.items()):
            rt.setItem(r, 0, _item(name, bold=True))
            rt.setItem(r, 1, _item(url, theme.TEXT2))
            web = gitrepo.web_url(url)
            rt.setItem(r, 2, _item("Open ↗" if web else "", theme.ACCENT))

    # ------------------------------------------------------------ history
    def load_history(self):
        if not self.root:
            return
        path = None
        if self.h_here.isChecked() and self.folder and self.folder != self.root:
            path = os.path.relpath(self.folder, self.root)
        try:
            self.commits = gitrepo.log(self.root, 600, all_refs=self.h_all.isChecked(), path=path)
        except gitrepo.GitError as e:
            self.commits = []
            self.h_detail.setPlainText(str(e))
        t = self.h_table
        t.blockSignals(True)
        t.setRowCount(len(self.commits))
        for r, c in enumerate(self.commits):
            a = _item("", tip=f"{c.subject}\n{', '.join(c.refs)}".strip())
            a.setData(COMMIT_ROLE, c)
            t.setItem(r, 0, a)
            t.setItem(r, 1, _item(c.author, theme.TEXT2, tip=c.email))
            t.setItem(r, 2, _item(_ago(c.time), theme.TEXT2, tip=fmt.date(c.time)))
            h = _item(c.short, theme.TEXT3)
            f = QFont(theme.MONO)
            f.setPixelSize(12)
            h.setFont(f)
            t.setItem(r, 3, h)
        t.blockSignals(False)
        where = f" in {fmt.home_short(self.folder)}" if path else ""
        self.h_count.setText(f"{len(self.commits)} commits{where}" + (" (newest 600)" if len(self.commits) >= 600 else ""))
        if self.commits and not t.selectedItems():
            t.selectRow(0)

    def _sel_commit(self):
        items = self.h_table.selectedItems()
        if not items:
            return None
        return self.h_table.item(items[0].row(), 0).data(COMMIT_ROLE)

    def _show_commit(self):
        c = self._sel_commit()
        if c is None:
            return
        try:
            self.h_detail.setPlainText(gitrepo.show(self.root, c.hash))
        except gitrepo.GitError as e:
            self.h_detail.setPlainText(str(e))

    def _goto_commit(self, c):
        if c is None:
            return
        self.show_tab(2)
        for r in range(self.h_table.rowCount()):
            x = self.h_table.item(r, 0).data(COMMIT_ROLE)
            if x is not None and x.hash == c.hash:
                self.h_table.selectRow(r)
                self.h_table.scrollToItem(self.h_table.item(r, 0))
                return

    def _commit_menu(self, pos):
        c = self._sel_commit()
        if c is None:
            return
        m = QMenu(self)
        m.addAction(icons.icon("copy"), "Copy Commit Hash", lambda: QApplication.clipboard().setText(c.hash))
        m.addAction(icons.icon("copy"), "Copy Message", lambda: QApplication.clipboard().setText(c.subject))
        m.addSeparator()
        m.addAction(icons.icon("plus"), "New Branch From Here …", lambda: self._new_branch(c.hash))
        m.addAction(icons.icon("git"), "Check Out This Commit …", lambda: self._checkout_commit(c))
        m.addAction(icons.icon("undo"), "Revert This Commit …", lambda: self._revert(c))
        web = self._web()
        if web:
            m.addSeparator()
            m.addAction(icons.icon("open"), "Open on Remote ↗", lambda: self._open_url(f"{web}/commit/{c.hash}"))
        m.exec(self.h_table.viewport().mapToGlobal(pos))

    def _checkout_commit(self, c):
        if self.main.confirm("Check out commit", f"Look at {c.short} “{c.subject}”?\n\nYou leave your branch "
                             "(detached HEAD). Switch back to a branch afterwards from the branch button.", "Check Out"):
            self._git(gitrepo.run, "switch", "--detach", c.hash, ok=f"Now at {c.short}", refresh_files=True)

    def _revert(self, c):
        if self.main.confirm("Revert commit", f"Create a new commit that undoes {c.short} “{c.subject}”?", "Revert"):
            self._git(gitrepo.run, "revert", "--no-edit", c.hash, ok="Reverted", refresh_files=True)

    # ------------------------------------------------------------ files
    def load_files(self):
        folder = self.folder or self.root
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            names = []
        names = [n for n in names if n != ".git"]
        rel = os.path.relpath(folder, self.root)
        self.f_head.setText(f"Newest commit that touched each item in  {os.path.basename(self.root)}"
                            f"{'' if rel == '.' else '/' + rel}   ·  folders count everything inside")
        self.f_up.setEnabled(rel != ".")
        t = self.f_table
        t.setSortingEnabled(False)
        t.setRowCount(len(names))
        st = getattr(self, "status", None)
        for r, n in enumerate(names):
            p = os.path.join(folder, n)
            is_dir = os.path.isdir(p)
            a = _item(n, sort=(0 if is_dir else 1, n.lower()))
            a.setIcon(icons.node_icon(is_dir, None if is_dir else fmt.category(n)))
            a.setData(COMMIT_ROLE, p)
            t.setItem(r, 0, a)
            pending = "…"
            if st is not None and p in st.files and st.files[p] == "U":
                pending = "not committed yet"
            t.setItem(r, 1, _item(pending, theme.TEXT3, sort=""))
            t.setItem(r, 2, _item("", theme.TEXT2, sort=""))
            t.setItem(r, 3, _item("", theme.TEXT2, sort=0))
        t.setSortingEnabled(True)
        t.sortItems(0)

        def done(found, folder=folder):
            if folder != (self.folder or self.root) or not self.isVisible():
                return
            t.setSortingEnabled(False)
            for r in range(t.rowCount()):
                name = t.item(r, 0).text()
                lc = found.get(name)
                if lc is None:
                    if t.item(r, 1).text() == "…":
                        t.item(r, 1).setText("not in Git")
                    continue
                t.item(r, 1).setText(lc.subject)
                t.item(r, 1).setForeground(QColor(theme.TEXT))
                t.item(r, 1).setData(SORT_ROLE, lc.subject.lower())
                t.item(r, 1).setToolTip(f"{lc.hash[:8]}  {lc.subject}")
                t.item(r, 2).setText(lc.author)
                t.item(r, 2).setData(SORT_ROLE, lc.author.lower())
                t.item(r, 3).setText(_ago(lc.time))
                t.item(r, 3).setData(SORT_ROLE, lc.time)
                t.item(r, 3).setToolTip(fmt.date(lc.time))
            t.setSortingEnabled(True)
            t.sortItems(3, Qt.DescendingOrder)
        self._tasks.append(run_task(gitrepo.last_changes, folder, names, on_done=done))

    def _files_open(self, it):
        p = self.f_table.item(it.row(), 0).data(COMMIT_ROLE)
        if p and os.path.isdir(p):
            self.folder = p
            self.load_files()
            return
        self._reveal(p)

    def _reveal(self, path):
        if not path or not os.path.exists(path):
            self.main.toast("That file does not exist any more", "info")
            return
        self.close()
        self.main.goto_path(path)

    # ------------------------------------------------------------ changes
    def _sel_changes(self) -> list[gitrepo.Change]:
        rows = sorted({i.row() for i in self.ch_table.selectedItems()})
        return [self.ch_table.item(r, 0).data(COMMIT_ROLE) for r in rows]

    def _show_diff(self):
        sel = self._sel_changes()
        if not sel:
            if self.changes:
                self.diff.setPlainText("Select a file to see what changed.")
            return
        try:
            self.diff.setPlainText(gitrepo.diff(self.root, sel[0]))
        except gitrepo.GitError as e:
            self.diff.setPlainText(str(e))

    def _stage(self, on, chs=None):
        chs = chs if chs is not None else self._sel_changes()
        if not chs:
            return
        paths = [c.path for c in chs]
        self._git(gitrepo.stage if on else gitrepo.unstage, paths)

    def _toggle_stage(self):
        chs = self._sel_changes()
        if not chs:
            return
        self._stage(not all(c.staged and not c.unstaged for c in chs), chs)

    def _stage_all(self):
        self._git(gitrepo.run, "add", "-A")

    def _discard(self):
        chs = self._sel_changes()
        if not chs:
            return
        new = [c for c in chs if c.untracked]
        tracked = [c for c in chs if not c.untracked]
        what = []
        if tracked:
            what.append(f"{len(tracked)} file(s) go back to the last commit – their edits are lost for good")
        if new:
            what.append(f"{len(new)} new file(s) move to the trash")
        if not self.main.confirm("Discard changes", ".\n".join(what) + ".", "Discard", permanent=bool(tracked)):
            return
        if tracked:
            staged = [c.path for c in tracked if c.staged]
            if staged:
                try:
                    gitrepo.unstage(self.root, staged)
                except gitrepo.GitError:
                    pass
            if self._git(gitrepo.discard, [c.path for c in tracked]) is None:
                return
        if new:
            from ..core import fileops
            for c in new:
                try:
                    fileops.trash(os.path.join(self.root, c.path))
                except OSError as e:
                    self.main.toast(f"Could not trash {c.path}: {e}", "error")
        self.reload()
        self.main.after_external_change([self.root])

    def _changes_menu(self, pos):
        chs = self._sel_changes()
        if not chs:
            return
        m = QMenu(self)
        m.addAction(icons.icon("plus"), "Stage\tSpace", lambda: self._stage(True))
        m.addAction(icons.icon("undo"), "Unstage", lambda: self._stage(False))
        m.addSeparator()
        m.addAction(icons.icon("reveal"), "Show in Atlas", lambda: self._reveal(os.path.join(self.root, chs[0].path)))
        m.addAction(icons.icon("copy"), "Copy Path", lambda: QApplication.clipboard().setText(
            "\n".join(os.path.join(self.root, c.path) for c in chs)))
        m.addSeparator()
        m.addAction(icons.icon("trash", theme.DANGER), "Discard …", self._discard)
        m.exec(self.ch_table.viewport().mapToGlobal(pos))

    def do_commit(self, push=False):
        msg = self.msg.toPlainText().strip()
        amend = self.amend.isChecked()
        if not msg and not amend:
            self.main.toast("Write a commit message first", "info")
            self.msg.setFocus()
            return
        if not self.changes and not amend:
            return
        staged = any(c.staged for c in self.changes)
        if amend and not msg:
            try:
                msg = gitrepo.run(self.root, "log", "-1", "--format=%B").strip()
            except gitrepo.GitError:
                msg = ""
        if self._git(gitrepo.commit, msg, all_changes=not staged, amend=amend,
                     ok="Amended" if amend else "Committed") is None:
            return
        self.msg.clear()
        self.amend.setChecked(False)
        if self.commits:
            self.load_history()
        if push:
            self.net("push")

    def _stash(self):
        self._git(gitrepo.stash, ok="Changes put aside – Pop Stash brings them back", refresh_files=True)

    def _pop(self):
        self._git(gitrepo.stash_pop, ok="Stashed changes are back", refresh_files=True)

    # ------------------------------------------------------------ branches
    def _sel_branch(self):
        items = self.br_table.selectedItems()
        if not items:
            return None
        return self.br_table.item(items[0].row(), 0).data(COMMIT_ROLE)

    def _switch(self, b: gitrepo.Branch):
        if b.current:
            return
        self._git(gitrepo.switch, b.name, remote=b.remote, ok=f"Switched to {b.name.split('/', 1)[-1] if b.remote else b.name}",
                  refresh_files=True)
        if self.commits:
            self.load_history()

    def _switch_selected(self):
        b = self._sel_branch()
        if b is not None:
            self._switch(b)

    def _new_branch(self, start=None):
        name, ok = QInputDialog.getText(self, "New branch", "Name of the new branch" +
                                        (f" (from {start[:8]})" if start else " (from the current commit)") + ":")
        name = name.strip().replace(" ", "-")
        if ok and name:
            self._git(gitrepo.create_branch, name, start, ok=f"Created and switched to {name}", refresh_files=True)

    def _merge_selected(self):
        b = self._sel_branch()
        if b is None or b.current:
            return
        cur = getattr(self, "status", None)
        if self.main.confirm("Merge", f"Merge {b.name} into {cur.branch if cur else 'the current branch'}?", "Merge"):
            self._git(gitrepo.run, "merge", "--no-edit", b.name, ok=f"Merged {b.name}", refresh_files=True)

    def _delete_selected(self):
        b = self._sel_branch()
        if b is None or b.current or b.remote:
            if b is not None and b.remote:
                self.main.toast("Remote branches are deleted on the server – use git push --delete", "info")
            return
        if not self.main.confirm("Delete branch", f"Delete the local branch {b.name}?\n\nOnly works if it is merged; "
                                 "the commits stay reachable from other branches.", "Delete"):
            return
        if self._git(gitrepo.delete_branch, b.name, ok=f"Deleted {b.name}") is None:
            if self.main.confirm("Not merged", f"{b.name} has commits that are not merged anywhere. Delete it anyway? "
                                 "Those commits are lost.", "Delete Anyway", permanent=True):
                self._git(gitrepo.delete_branch, b.name, force=True, ok=f"Deleted {b.name}")

    def _branch_ctx(self, pos):
        b = self._sel_branch()
        if b is None:
            return
        m = QMenu(self)
        if not b.current:
            m.addAction(icons.icon("check"), "Switch To\tEnter", lambda: self._switch(b))
            m.addAction(icons.icon("sort"), "Merge Into Current …", self._merge_selected)
        m.addAction(icons.icon("plus"), "New Branch From Here …", lambda: self._new_branch(b.name))
        m.addAction(icons.icon("copy"), "Copy Name", lambda: QApplication.clipboard().setText(b.name))
        if not b.current and not b.remote:
            m.addSeparator()
            m.addAction(icons.icon("trash", theme.DANGER), "Delete …", self._delete_selected)
        m.exec(self.br_table.viewport().mapToGlobal(pos))

    def _branch_menu(self):
        m = QMenu(self)
        for b in [b for b in self.branch_list if not b.remote][:25]:
            a = m.addAction(("✓  " if b.current else "     ") + b.name, lambda b=b: self._switch(b))
            a.setEnabled(not b.current)
        remotes = [b for b in self.branch_list if b.remote]
        if remotes:
            sub = m.addMenu("Remote branches")
            for b in remotes[:40]:
                sub.addAction(b.name, lambda b=b: self._switch(b))
        m.addSeparator()
        m.addAction(icons.icon("plus"), "New Branch …", lambda: self._new_branch())
        m.addAction(icons.icon("git"), "All Branches", lambda: self.show_tab(4))
        m.exec(self.branch_btn.mapToGlobal(self.branch_btn.rect().bottomLeft()))

    # ------------------------------------------------------------ remote
    def _web(self):
        for name in ("origin", *self.remote_map):
            u = self.remote_map.get(name)
            if u and gitrepo.web_url(u):
                return gitrepo.web_url(u)
        return None

    def open_remote(self):
        web = self._web()
        if web:
            br = getattr(self, "status", None)
            local = next((b for b in self.branch_list if b.current), None)
            if br is not None and br.branch and local is not None and local.upstream and br.branch not in ("main", "master"):
                web = f"{web}/tree/{br.branch}"
            self._open_url(web)

    def _open_url(self, url):
        if url.startswith("http"):
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(url))

    def net(self, what, quiet=False):
        """Fetch / pull / push in the background, shown in the operations panel."""
        if not self.root or not self.remote_map:
            return
        fn = {"fetch": gitrepo.fetch, "pull": gitrepo.pull, "push": gitrepo.push}[what]
        root = self.root
        titles = {"fetch": "Fetching", "pull": "Pulling", "push": "Pushing"}
        btn = {"fetch": self.b_fetch, "pull": self.b_pull, "push": self.b_push}[what]
        btn.setEnabled(False)

        def done(_out):
            btn.setEnabled(True)
            if not quiet:
                self.main.toast({"fetch": "Fetched", "pull": "Pulled – up to date", "push": "Pushed"}[what], "ok")
            if self.isVisible() and self.root == root:
                self.reload()
            if what == "pull":
                self.main.after_external_change([root])
            else:
                self.main._git_changed()

        def fail(msg):
            btn.setEnabled(True)
            if msg == "cancelled":
                return
            hint = ""
            if "Authentication" in msg or "could not read Username" in msg or "Permission denied" in msg:
                hint = "\nSign-in needed – set up an SSH key or a credential helper for this remote."
            elif "Not possible to fast-forward" in msg or "diverging" in msg.lower():
                hint = "\nYour branch and the remote both have new commits – merge or rebase in a terminal."
            elif "rejected" in msg:
                hint = "\nThe remote has commits you don't have – Pull first."
            self.main.toast(f"{what.capitalize()} failed: " + self._short(msg) + hint, "error", ms=9000)
        kw = {"rebase": self.main.settings.value("git/pull_rebase", False, type=bool)} if what == "pull" else {}
        t = run_task(fn, root, on_done=done, on_fail=fail, **kw)
        self._tasks.append(t)
        if not quiet:
            self.main.ops.add(f"{titles[what]} {os.path.basename(root)}", t, "git", determinate=False)
        self._tasks = [x for x in self._tasks if x.isRunning() or x is t]
