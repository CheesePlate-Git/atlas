"""Command palette, Quick Look and keyboard help."""
from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import QProcess, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (QPushButton, QSlider, QDialog, QFrame, QGridLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QScrollArea, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core import fmt
from ..core.model import Node
from . import icons, theme
from .models import display_name
from .widgets import hbox, label, vbox


@dataclass
class Command:
    title: str
    icon: str
    run: object
    hint: str = ""
    keywords: str = ""
    section: str = "Commands"


def fuzzy_score(query: str, text: str) -> int | None:
    q = query.lower()
    t = text.lower()
    if not q:
        return 0
    i = t.find(q)
    if i >= 0:
        return 1000 - i * 5 - len(t)
    # subsequence
    pos = 0
    score = 0
    last = -1
    for ch in q:
        j = t.find(ch, pos)
        if j < 0:
            return None
        score += 10 if j == last + 1 else 1
        if j == 0 or t[j - 1] in " -_/.":
            score += 8
        last = j
        pos = j + 1
    return score


R_TITLE = Qt.DisplayRole
R_SUB = Qt.UserRole + 1
R_ICON = Qt.UserRole + 2
R_HINT = Qt.UserRole + 3
R_PAYLOAD = Qt.UserRole + 4
R_HEADER = Qt.UserRole + 5
R_COLOR = Qt.UserRole + 6
R_QICON = Qt.UserRole + 20


class PaletteDelegate(QStyledItemDelegate):
    def sizeHint(self, opt, index):
        if index.data(R_HEADER):
            return QSize(100, 26)
        return QSize(100, 44 if index.data(R_SUB) else 36)

    def paint(self, p: QPainter, opt, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(6, 1, -6, -1)
        if index.data(R_HEADER):
            f = QFont(theme.FONT)
            f.setPixelSize(11)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(theme.TEXT3))
            p.drawText(r.adjusted(10, 4, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(R_TITLE).upper())
            p.restore()
            return
        sel = bool(opt.state & QStyle.State_Selected)
        if sel:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(r, 7, 7)
        ic = index.data(R_ICON)
        col = "#ffffff" if sel else (index.data(R_COLOR) or theme.TEXT2)
        qicon = index.data(R_QICON)
        if qicon is not None:
            qicon.paint(p, int(r.left() + 10), int(r.center().y() - 10), 20, 20)
        else:
            p.drawPixmap(int(r.left() + 12), int(r.center().y() - 8), icons.pixmap(ic, col, 16))
        f = QFont(theme.FONT)
        f.setPixelSize(13)
        f.setWeight(QFont.Medium)
        hint = index.data(R_HINT) or ""
        hint_w = 0
        if hint:
            fh = QFont(theme.FONT)
            fh.setPixelSize(11)
            fm = QFontMetrics(fh)
            hint_w = fm.horizontalAdvance(hint) + 12
            hr = QRectF(r.right() - hint_w - 8, r.center().y() - 9, hint_w, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 45 if sel else 16))
            p.drawRoundedRect(hr, 4, 4)
            p.setFont(fh)
            p.setPen(QColor("#ffffff" if sel else theme.TEXT2))
            p.drawText(hr, Qt.AlignCenter, hint)
        tr = QRectF(r.left() + 40, r.top(), r.width() - 52 - hint_w, r.height())
        p.setFont(f)
        p.setPen(QColor("#ffffff" if sel else theme.TEXT))
        fm = QFontMetrics(f)
        title = fm.elidedText(index.data(R_TITLE), Qt.ElideRight, int(tr.width()))
        sub = index.data(R_SUB)
        if sub:
            p.drawText(QRectF(tr.left(), r.top() + 4, tr.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, title)
            fs = QFont(theme.FONT)
            fs.setPixelSize(11)
            p.setFont(fs)
            p.setPen(QColor(235, 242, 255, 210) if sel else QColor(theme.TEXT3))
            p.drawText(QRectF(tr.left(), r.top() + 22, tr.width(), 16), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(fs).elidedText(sub, Qt.ElideMiddle, int(tr.width())))
        else:
            p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter, title)
        p.restore()


class CommandPalette(QWidget):
    """Ctrl+K: run commands, jump to folders, find files anywhere in the scan (overlay inside the window)."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.hide()
        self._prev_focus = None
        self.frame = QFrame(self)
        self.frame.setStyleSheet(f"QFrame#pal {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER2}; "
                                 f"border-radius: 12px; }}")
        self.frame.setObjectName("pal")
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Search commands, folders or files …   (/ or ~ for a path, ? inside files, $ code)")
        self.edit.setStyleSheet(f"QLineEdit {{ background: transparent; border: none; font-size: 16px; padding: 12px 6px; }}")
        self.edit.addAction(icons.icon("search", theme.TEXT3, 18), QLineEdit.LeadingPosition)
        self.list = QListWidget()
        self.list.setItemDelegate(PaletteDelegate(self.list))
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; }")
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.itemClicked.connect(lambda _: self.accept_current())
        self.list.currentItemChanged.connect(lambda *_: self._pv_timer.start())
        # right: preview of the highlighted file (hidden when the window is too narrow for it)
        from .previewbox import PreviewBox
        self.pv_name = label("", "Muted")
        self.pv_name.setStyleSheet("font-weight: 700;")
        self.pv_name.setWordWrap(True)
        self.pv_meta = label("", "Faint", wrap=True)
        self.pv_box = PreviewBox(240, lines=20)
        self.preview = QWidget()
        self.preview.setFixedWidth(250)
        self.preview.setLayout(vbox(self.pv_name, self.pv_meta, self.pv_box, spacing=6, margins=(8, 6, 4, 0)))
        self.preview.layout().addStretch(1)
        self._pv_timer = QTimer(self, singleShot=True, interval=60, timeout=self._update_preview)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BORDER};")
        foot = label("↑↓ select   ↵ run   Ctrl ↵ show in folder   Tab complete path   ? text inside files   $ code   Esc close", "Faint")
        foot.setContentsMargins(14, 6, 14, 8)
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(2)
        lay.addWidget(self.edit)
        lay.addWidget(line)
        mid = hbox(self.list, self.preview, spacing=4)
        mid.setStretchFactor(self.list, 1)
        lay.addLayout(mid, 1)
        lay.addWidget(foot)
        self.timer = QTimer(self, singleShot=True, interval=90, timeout=self.update_results)
        self.edit.textChanged.connect(lambda _: self.timer.start())
        self.edit.installEventFilter(self)

    def open(self, text=""):
        from PySide6.QtWidgets import QApplication
        self._prev_focus = QApplication.focusWidget()
        self.setGeometry(self.main.rect())
        w = min(940, self.width() - 80)
        h = min(520, self.height() - 120)
        self.preview.setVisible(w >= 860)
        if not self.preview.isVisible():
            w = min(680, w)
        self.frame.setGeometry((self.width() - w) // 2, 70, w, h)
        self.edit.setText(text)
        self.update_results()
        self.show()
        self.raise_()
        self.edit.setFocus()
        self.edit.end(False)

    def close(self):
        self._stop_grep()
        self.hide()
        if self._prev_focus is not None:
            try:
                self._prev_focus.setFocus()
            except RuntimeError:
                pass
        return True

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))

    def mousePressEvent(self, e):
        if not self.frame.geometry().contains(e.position().toPoint()):
            self.close()

    def _add_header(self, text):
        it = QListWidgetItem(text)
        it.setData(R_HEADER, True)
        it.setFlags(Qt.NoItemFlags)
        self.list.addItem(it)

    def _add(self, title, sub, icon, hint, payload, color=None):
        it = QListWidgetItem(title)
        it.setData(R_SUB, sub)
        it.setData(R_ICON, icon)
        it.setData(R_HINT, hint)
        it.setData(R_PAYLOAD, payload)
        it.setData(R_COLOR, color)
        self.list.addItem(it)

    def update_results(self):
        q = self.edit.text().strip()
        self.list.clear()
        if q.startswith("?"):
            self._grep(q[1:].strip())
            return
        self._stop_grep()
        if q.startswith("$"):
            self._graph_search(q[1:].strip())
            self._select_first()
            return
        cmds = self.main.commands()
        if q.startswith(("/", "~")):
            path = os.path.abspath(os.path.expanduser(q))
            self._add_header("Path")
            if os.path.isdir(path):
                self._add(f"Go to {fmt.home_short(path)}", "Open folder (scans it if needed)", "folder", "↵",
                          ("path", path), icons.FOLDER_BLUE)
            elif os.path.exists(path):
                self._add(f"Show {os.path.basename(path)}", fmt.home_short(os.path.dirname(path)), "file", "↵",
                          ("path", path))
            parent = path if os.path.isdir(path) else os.path.dirname(path)
            stem = "" if os.path.isdir(path) else os.path.basename(path).lower()
            try:
                subs = sorted(e for e in os.listdir(parent)
                              if os.path.isdir(os.path.join(parent, e)) and e.lower().startswith(stem)
                              and (not e.startswith(".") or stem.startswith(".")))[:25]
            except OSError:
                subs = []
            if subs:
                self._add_header("Subfolders  (Tab completes)")
                for s in subs:
                    p = os.path.join(parent, s)
                    self._add(s, fmt.home_short(p), "folder", "", ("path", p), icons.FOLDER_BLUE)
        else:
            scored = []
            for c in cmds:
                s = fuzzy_score(q, c.title + " " + c.keywords) if q else 0
                if s is not None:
                    scored.append((s, c))
            if q:
                scored.sort(key=lambda x: -x[0])
            scored = scored[: (8 if q else 40)]
            if scored:
                self._add_header("Commands")
                for _s, c in scored:
                    self._add(c.title, "", c.icon, c.hint, ("cmd", c))
            if q and len(q) >= 2 and self.main.search_index is not None:
                nodes = self.main.search_index.search(q, limit=40)
                tree = self.main.tree
                nodes = [n for n in nodes if n.root() is tree]
                dirs = [n for n in nodes if n.is_dir][:12]
                files = [n for n in nodes if not n.is_dir][:25]
                if dirs:
                    self._add_header("Folders")
                    for n in dirs:
                        self._add(n.name, f"{fmt.home_short(n.path())} · {fmt.size(n.size)}", "folder_fill", "",
                                  ("node", n), icons.FOLDER_BLUE)
                if files:
                    self._add_header("Files")
                    for n in files:
                        cat = fmt.category(n.name)
                        self._add(n.name, f"{fmt.home_short(os.path.dirname(n.path()))} · {fmt.size(n.size)}",
                                  "file_fill", "", ("node", n), fmt.CAT_COLOR.get(cat))
            elif q and self.main.search_index is None:
                self._add_header("File search is available once the scan is done")
        self._select_first()

    # ------------------------------------------------------------ $ classes and functions in the code graph
    def _graph_search(self, query: str):
        from ..core import codegraph
        where = self._grep_root()
        g = codegraph.for_path(where)
        if g is None:
            self._add_header(f"No code graph for {fmt.home_short(where)} – run “Build Code Graph” first")
            return
        if not query:
            self._add_header(f"Classes and functions in the code graph of {fmt.home_short(g.root)} – type a name")
            return
        hits = g.search(query)
        self._add_header(f"Code graph of {fmt.home_short(g.root)} · {len(hits)} matches" if hits
                         else f"Nothing called that in the code graph of {fmt.home_short(g.root)}")
        cut = len(g.root.rstrip("/")) + 1
        for name, path, line in hits:
            self._add(name, f"{path[cut:]}:{line}", "code", "", ("hit", (path, line)),
                      fmt.CAT_COLOR.get(fmt.category(path)))

    # ------------------------------------------------------------ ? search inside files
    def _grep_root(self) -> str:
        m = self.main
        n = m.explorer.node
        if n is not None and not (m.ws is not None and m.ws.archive) and os.path.isdir(n.path()):
            return n.path()
        return os.path.expanduser("~")

    def _stop_grep(self):
        p = getattr(self, "_grep_proc", None)
        self._grep_proc = None
        if p is not None:
            p.finished.disconnect()
            p.readyReadStandardOutput.disconnect()
            p.kill()
            p.waitForFinished(500)

    def _grep(self, pattern: str):
        from ..core import grep
        self._stop_grep()
        root = self._grep_root()
        if len(pattern) < 2:
            self._add_header(f"Search inside files under {fmt.home_short(root)} – type at least 2 characters")
            return
        cmd = grep.command(pattern, root)
        if cmd is None:
            self._add_header("Install ripgrep (rg) to search inside files")
            return
        self._grep_hits, self._grep_buf, self._grep_where = [], b"", root
        proc = QProcess(self)
        proc.setProgram(cmd[0])
        proc.setArguments(cmd[1:])
        proc.setStandardErrorFile(QProcess.nullDevice())
        proc.readyReadStandardOutput.connect(self._grep_read)
        proc.finished.connect(self._grep_finished)
        self._grep_proc = proc
        if not hasattr(self, "_grep_timer"):
            self._grep_timer = QTimer(self, singleShot=True, interval=120, timeout=lambda: self._render_grep(self._grep_proc is not None))
        proc.start()
        self._render_grep(True)

    def _grep_read(self):
        from ..core import grep
        p = self._grep_proc
        if p is None:
            return
        self._grep_buf += p.readAllStandardOutput().data()
        *lines, self._grep_buf = self._grep_buf.split(b"\n")
        for raw in lines:
            hit = grep.parse_line(raw)
            if hit is not None:
                self._grep_hits.append(hit)
        if len(self._grep_hits) >= grep.MAX_HITS:
            del self._grep_hits[grep.MAX_HITS:]
            self._stop_grep()
            self._render_grep(False)
        elif not self._grep_timer.isActive():
            self._grep_timer.start()

    def _grep_finished(self, *_):
        if self._grep_proc is not None:
            self._grep_read()
            if self._grep_proc is not None:
                self._grep_proc = None
                self._render_grep(False)

    def _render_grep(self, running: bool):
        from ..core import grep
        row = max(0, self.list.currentRow())
        self.list.clear()
        hits = self._grep_hits
        where = fmt.home_short(self._grep_where)
        files = len({h[0] for h in hits})
        if hits:
            more = "+" if len(hits) >= grep.MAX_HITS else ""
            self._add_header(f"Inside files under {where} · {len(hits)}{more} matches in {files} files"
                             + ("  · searching …" if running else ""))
        else:
            self._add_header(f"Searching inside files under {where} …" if running else
                             f"No file under {where} contains that")
        cut = len(self._grep_where.rstrip("/")) + 1
        for path, line, text in hits:
            name = os.path.basename(path)
            rel = os.path.dirname(path)[cut:] or "."
            self._add(f"{name}:{line}", f"{text}   ·   {rel}", "file_fill", "",
                      ("hit", (path, line)), fmt.CAT_COLOR.get(fmt.category(name)))
        if self.list.count() > 1:
            self.list.setCurrentRow(min(max(1, row), self.list.count() - 1))

    def _select_first(self):
        for i in range(self.list.count()):
            if not self.list.item(i).data(R_HEADER):
                self.list.setCurrentRow(i)
                return

    def _move(self, d):
        i = self.list.currentRow()
        n = self.list.count()
        for _ in range(n):
            i = (i + d) % n if n else 0
            if not self.list.item(i).data(R_HEADER):
                self.list.setCurrentRow(i)
                return

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == e.Type.KeyPress:
            k = e.key()
            ctrl = bool(e.modifiers() & Qt.ControlModifier)
            if k in (Qt.Key_Down,) or (ctrl and k in (Qt.Key_J, Qt.Key_N)):
                self._move(1)
                return True
            if k in (Qt.Key_Up,) or (ctrl and k in (Qt.Key_K, Qt.Key_P)):
                self._move(-1)
                return True
            if k == Qt.Key_PageDown:
                for _ in range(8):
                    self._move(1)
                return True
            if k == Qt.Key_PageUp:
                for _ in range(8):
                    self._move(-1)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self.accept_current(reveal=ctrl)
                return True
            if k == Qt.Key_Tab:
                it = self.list.currentItem()
                if it is not None:
                    kind, payload = it.data(R_PAYLOAD)
                    if kind == "path":
                        self.edit.setText(fmt.home_short(payload) + ("/" if os.path.isdir(payload) else ""))
                    elif kind == "node" and payload.is_dir:
                        self.edit.setText(fmt.home_short(payload.path()) + "/")
                return True
            if k == Qt.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, e)

    def _update_preview(self):
        it = self.list.currentItem()
        info = None         # (path, is_dir, size, mtime)
        if it is not None and not it.data(R_HEADER) and self.preview.isVisible():
            kind, payload = it.data(R_PAYLOAD)
            if kind == "node":       # from the scan: no stat needed (it could wait on a network drive)
                info = (payload.path(), payload.is_dir, payload.lsize, payload.mtime)
            elif kind in ("hit", "path"):
                path = payload[0] if kind == "hit" else payload
                try:
                    st = os.stat(path)
                    info = (path, os.path.isdir(path), st.st_size, st.st_mtime)
                except OSError:
                    pass
        if info is None:
            self.pv_name.setText("")
            self.pv_meta.setText("")
            self.pv_box.clear()
            return
        path, is_dir, size, mtime = info
        self.pv_name.setText(os.path.basename(path.rstrip("/")) or path)
        self.pv_meta.setText(f"Folder · modified {fmt.date(mtime)}" if is_dir else
                             f"{fmt.size(size)} · modified {fmt.date(mtime)}")
        if is_dir:
            self.pv_box.clear()
        else:
            self.pv_box.show_file(path, os.path.basename(path), size)

    def accept_current(self, reveal=False):
        it = self.list.currentItem()
        if it is None or it.data(R_HEADER):
            return
        kind, payload = it.data(R_PAYLOAD)
        self.close()
        if kind == "hit":
            path, line = payload
            if reveal:
                self.main.open_typed_path(path)
            else:
                self.main.open_paths([path])
        elif kind == "cmd":
            QTimer.singleShot(0, payload.run)
        elif kind == "node":
            n: Node = payload
            if n.is_dir and not reveal:
                self.main.goto_node(n)
            else:
                self.main.goto_node(n.parent, select=n)
        elif kind == "path":
            self.main.goto_path(payload)


class PdfView(QScrollArea):
    """All pages of a PDF stacked vertically, rendered page by page in the background."""

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("QScrollArea { background: #111113; border: none; }")
        self.inner = QWidget()
        self.inner.setStyleSheet("background: #111113;")
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(0, 8, 0, 8)
        self.lay.setSpacing(12)
        self.setWidget(self.inner)
        self.pages = []
        self.path = None
        self.gen = 0
        self.pool = None

    def load(self, path, count):
        self.gen += 1
        for lb in self.pages:
            lb.deleteLater()
        self.pages = []
        self.path = path
        w = max(300, self.viewport().width() - 24)
        self.pw = min(1100, w)
        for i in range(count):
            lb = QLabel(f"Page {i + 1}")
            lb.setAlignment(Qt.AlignCenter)
            lb.setStyleSheet(f"color: #6e6e76; background: #1c1c1f;")
            lb.setFixedSize(self.pw, int(self.pw * 1.414))
            self.lay.addWidget(lb, 0, Qt.AlignHCenter)
            self.pages.append(lb)
        self.verticalScrollBar().setValue(0)
        self._next(self.gen, 0)

    def _next(self, gen, i):
        if gen != self.gen or i >= len(self.pages):
            return
        from .widgets import run_task
        from ..core import thumbs
        dpr = self.devicePixelRatioF()
        path, width = self.path, int(self.pw * dpr)

        def done(png, gen=gen, i=i):
            if gen != self.gen:
                return
            img = QImageReader(png).read() if png else None
            if img is not None and not img.isNull():
                pm = QPixmap.fromImage(img)
                pm.setDevicePixelRatio(dpr)
                lb = self.pages[i]
                lb.setFixedSize(int(pm.width() / dpr), int(pm.height() / dpr))
                lb.setPixmap(pm)
            QTimer.singleShot(0, lambda: self._next(gen, i + 1))
        self._task = run_task(lambda **_: thumbs.pdf_page(path, i + 1, width), on_done=done,
                              on_fail=lambda *_: QTimer.singleShot(0, lambda: self._next(gen, i + 1)))

    def stop(self):
        self.gen += 1

    def scroll_by(self, frac):
        sb = self.verticalScrollBar()
        sb.setValue(sb.value() + int(self.viewport().height() * frac))

    def page_index(self):
        y = self.verticalScrollBar().value() + self.viewport().height() // 3
        for i, lb in enumerate(self.pages):
            if lb.geometry().bottom() >= y:
                return i
        return max(0, len(self.pages) - 1)


class QuickLook(QDialog):
    """Space: preview images (WebP, HEIC, RAW … too), PDFs, office documents, e-books, Markdown, tables, fonts,
    text, folders and archives – and play videos and audio. ↑/↓ move through the list."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Quick Look")
        self.resize(900, 640)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.sub = label("", "Muted")
        self.hint = label("Space/Esc close · ↑↓ browse · Enter open", "Faint")
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFocusPolicy(Qt.NoFocus)
        self.text.setStyleSheet(f"QPlainTextEdit {{ background: #111113; border: 1px solid {theme.BORDER}; "
                                f"border-radius: 8px; padding: 8px; font-family: '{theme.MONO}'; font-size: 12px; }}")
        self.info = label("", "Muted", wrap=True)
        self.info.setAlignment(Qt.AlignCenter)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info_scroll = QScrollArea()
        self.info_scroll.setWidgetResizable(True)
        self.info_scroll.setFocusPolicy(Qt.NoFocus)
        self.info_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.info_scroll.setWidget(self.info)

        # media (created lazily – QtMultimedia is only loaded when a video/audio file is previewed)
        self.player = None
        self.video = None
        self.media_box = QWidget()
        self.media_lay = QVBoxLayout(self.media_box)
        self.media_lay.setContentsMargins(0, 0, 0, 0)
        self.audio_art = QLabel()
        self.audio_art.setAlignment(Qt.AlignCenter)
        self.btn_play = QPushButton()
        self.btn_play.setProperty("variant", "ghost")
        self.btn_play.setFocusPolicy(Qt.NoFocus)
        self.btn_play.clicked.connect(self.toggle_play)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.sliderMoved.connect(lambda v: self.player and self.player.setPosition(v))
        self.slider.setStyleSheet(f"QSlider::groove:horizontal {{ height: 4px; background: {theme.BORDER2}; border-radius: 2px; }}"
                                  f"QSlider::sub-page:horizontal {{ background: {theme.ACCENT}; border-radius: 2px; }}"
                                  f"QSlider::handle:horizontal {{ background: white; width: 12px; margin: -5px 0; border-radius: 6px; }}")
        self.time_lbl = label("0:00 / 0:00", "Muted")
        self.controls = QWidget()
        self.controls.setLayout(hbox(self.btn_play, self.slider, self.time_lbl, spacing=10))
        self.media_meta = QLabel()
        self.media_meta.setAlignment(Qt.AlignCenter)
        self.media_meta.setTextFormat(Qt.RichText)
        self.media_lay.addWidget(self.audio_art, 1)
        self.media_lay.addWidget(self.media_meta)
        self.media_lay.addWidget(self.controls)
        self.media_box.hide()
        self.pdf = PdfView()
        self.pdf.hide()

        # rendered documents (Markdown, HTML, notebooks, e-books, font samples) and tables (CSV)
        from PySide6.QtWidgets import QTableWidget, QTextBrowser
        self.rich = QTextBrowser()
        self.rich.setOpenLinks(False)
        self.rich.setFocusPolicy(Qt.NoFocus)
        self.rich.setStyleSheet(f"QTextBrowser {{ background: #111113; border: 1px solid {theme.BORDER}; "
                                f"border-radius: 8px; padding: 14px 18px; font-size: 14px; color: {theme.TEXT}; }}")
        self.table = QTableWidget()
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.movie = None           # animated GIF / WebP
        self._gen = 0               # bumps on every file, so late background results are dropped
        self._source = None         # (kind, path) of a rendered document – S shows its source
        self._font_id = -1

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(10)
        lay.addLayout(hbox(vbox(self.title, self.sub, spacing=2), None, self.hint))
        lay.addWidget(self.image, 1)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.info_scroll, 1)
        lay.addWidget(self.media_box, 1)
        lay.addWidget(self.pdf, 1)
        lay.addWidget(self.rich, 1)
        lay.addWidget(self.table, 1)
        self.node = None

    # ------------------------------------------------------------ media
    def _ensure_player(self):
        if self.player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
        except ImportError:
            return False
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget()
        self.video.setStyleSheet("background: black;")
        self.media_lay.insertWidget(0, self.video, 1)
        self.player.setVideoOutput(self.video)
        self.player.durationChanged.connect(lambda d: (self.slider.setRange(0, d), self._update_time()))
        self.player.positionChanged.connect(self._on_pos)
        self.player.playbackStateChanged.connect(lambda _: self._update_play_icon())
        self.player.errorOccurred.connect(lambda _e, msg: self.time_lbl.setText(f"Cannot play: {msg}"))
        return True

    def _on_pos(self, pos):
        if not self.slider.isSliderDown():
            self.slider.setValue(pos)
        self._update_time()

    def _update_time(self):
        if self.player is None:
            return
        f = lambda ms: f"{ms // 60000}:{ms // 1000 % 60:02d}"  # noqa: E731
        self.time_lbl.setText(f"{f(self.player.position())} / {f(self.player.duration())}")

    def _update_play_icon(self):
        from PySide6.QtMultimedia import QMediaPlayer
        playing = self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState
        self.btn_play.setIcon(icons.icon("pause" if playing else "play", theme.TEXT, 18))

    def toggle_play(self):
        if self.player is None:
            return
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def seek(self, ms):
        if self.player is not None:
            self.player.setPosition(max(0, min(self.player.duration(), self.player.position() + ms)))

    def stop_media(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

    def _play(self, path, video: bool):
        if not self._ensure_player():
            return False
        self.video.setVisible(video)
        self.audio_art.setVisible(not video)
        if not video:
            self.audio_art.setPixmap(icons.pixmap("music", theme.ACCENT, 96, 1.5))
        self.slider.setValue(0)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()
        self.media_box.show()
        self.hint.setText("Space/Esc close · P play/pause · ←→ seek · M mute · ↑↓ browse")
        return True

    # ------------------------------------------------------------ show
    def show_node(self, n: Node):
        self.stop_media()
        self.node = n
        path = n.path()
        self.title.setText(display_name(n))
        self.sub.setText(f"{fmt.home_short(path)} · {fmt.size(n.size)} · modified {fmt.date(n.mtime)}")
        self.hint.setText("Space/Esc close · ↑↓ browse · Enter open")
        self.pdf.stop()
        self._stop_movie()
        self._drop_font()
        self._gen += 1
        self._source = None
        self.media_meta.setText("")
        self.image.clear()
        for w in (self.image, self.text, self.info_scroll, self.media_box, self.pdf, self.rich, self.table):
            w.hide()
        if n.is_dir:
            kids = (n.children or [])[:400]
            lines = [f"{fmt.num(n.nfiles)} files · {fmt.num(n.ndirs)} folders · {fmt.size(n.size)}", ""]
            for c in kids:
                lines.append(f"{'▸ ' if c.is_dir else '   '}{c.name}  —  {fmt.size(c.size)}")
            self.info.setText("\n".join(lines))
            if len(n.children or []) > len(kids):
                lines.append(f"   … and {fmt.num(len(n.children) - len(kids))} more")
            self.info.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            self.info_scroll.verticalScrollBar().setValue(0)
            self.info_scroll.show()
            self.hint.setText("Space/Esc close · Shift ↑↓ scroll · ↑↓ browse · Enter open")
            return
        # inside an archive: preview a temporary extracted copy
        if self.main.archive_of(path) is not None:
            real = self.main.real_path(path, max_size=300_000_000)
            if real is None:
                self.info.setText("Too big to preview from inside the archive – press Enter to open it.")
                self.info.setAlignment(Qt.AlignCenter)
                self.info_scroll.show()
                return
            path = real
        from ..core import devices
        if devices.on_network(path):    # read it in the background first: on a network drive that's a download
            self._message("Loading preview …")
            self._later(lambda: devices.warm(path), lambda _: self._show_file(n, path))
            return
        self._show_file(n, path)

    def _show_file(self, n, path):
        # archives: show what's inside
        from ..core import archives
        if archives.is_archive(n.name) and fmt.ext(n.name) != "epub" and self._show_archive(path):
            return
        self._preview_file(n, path)

    # ------------------------------------------------------------ file previews
    SCROLL_HINT = "Space/Esc close · Shift ↑↓ scroll · PgUp/PgDn · ↑↓ browse · Enter open"

    def _later(self, work, done):
        """Run `work` in the background; `done(result)` only if Quick Look still shows the same file."""
        from .widgets import run_task
        gen = self._gen
        run_task(lambda **_: work(), on_done=lambda r: gen == self._gen and self.isVisible() and done(r),
                 on_fail=lambda *_: gen == self._gen and done(None))

    def _message(self, text):
        self.info.setText(text)
        self.info.setAlignment(Qt.AlignCenter)
        self.info_scroll.show()

    def _no_preview(self, n, why=""):
        self._message(f"{fmt.kind_label(n.name, False)}\n\n{why or 'No preview for this file type'}"
                      f" – press Enter to open it.")

    def _show_image(self, img) -> bool:
        if img is None or img.isNull():
            return False
        dpr = self.devicePixelRatioF()
        avail = self.size() - QSize(40, 110)
        src = QPixmap.fromImage(img)
        if src.width() > avail.width() * dpr or src.height() > avail.height() * dpr:
            src = src.scaled(avail * dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        src.setDevicePixelRatio(dpr)
        for w in (self.info_scroll,):
            w.hide()
        self.image.setPixmap(src)
        self.image.show()
        return True

    def _show_rich(self, kind: str, content: str, source_path: str | None = None):
        """kind: "md" | "html"."""
        self.rich.document().setDefaultStyleSheet(
            f"a {{ color: {theme.ACCENT}; }} code, pre {{ font-family: '{theme.MONO}'; background: #1c1c20; }} "
            f"h1, h2, h3 {{ color: {theme.TEXT}; }} td, th {{ padding: 3px 8px; }}")
        if source_path:
            self.rich.setSearchPaths([os.path.dirname(source_path)])   # relative images in Markdown/HTML
        if kind == "md":
            self.rich.setMarkdown(content)
        else:
            self.rich.setHtml(content)
        self.rich.verticalScrollBar().setValue(0)
        self.rich.show()

    def _show_text(self, text: str, hint: str | None = None):
        self.text.setPlainText(text)
        self.text.verticalScrollBar().setValue(0)
        self.text.show()
        self.hint.setText(hint or self.SCROLL_HINT)

    def _preview_file(self, n, path):  # noqa: C901 - one branch per kind of file
        from ..core import thumbs
        from . import quickviews as qv
        e = fmt.ext(n.name)
        cat = fmt.category(n.name)
        t2, t3 = theme.TEXT, theme.TEXT3

        # --- video & audio: play them, with facts and cover art
        if cat in ("Videos", "Music") and self._play(path, video=(cat == "Videos")):
            base = self.sub.text()

            def facts(info):
                if info:
                    line = qv.media_line(info)
                    if line:
                        self.sub.setText(base + " · " + line)
                    if cat == "Music":
                        self.media_meta.setText(qv.tags_html(info, t2, t3))
            self._later(lambda: thumbs.media_info(path), facts)
            if cat == "Music":
                self._later(lambda: thumbs.audio_cover(path, 700), self._set_cover)
            return

        # --- images: Qt reads most; WebP, TIFF, HEIC, AVIF … go through a converter if Qt can't
        if e in thumbs.IMAGE_EXT and n.lsize < 200_000_000:
            if thumbs.qt_can_read(n.name):
                reader = QImageReader(path)
                reader.setAutoTransform(True)
                if reader.supportsAnimation() and reader.imageCount() != 1 and self._play_movie(path):
                    return
                img = reader.read()
                if self._show_image(img):
                    self.sub.setText(self.sub.text() + " · " + qv.image_size_text(img.width(), img.height()))
                    return
            if thumbs.supported(n.name):
                self._message("Loading preview …")

                def shown(png):
                    if not png or not self._show_image(QImageReader(png).read()):
                        self._no_preview(n, "This image couldn't be read")
                self._later(lambda: thumbs.image(path, 2400), shown)
                return

        # --- PDF and office documents (LibreOffice turns them into a PDF)
        if e == "pdf" or e in thumbs.OFFICE_EXT:
            if e != "pdf" and not thumbs.office_supported():
                self._no_preview(n, "Install LibreOffice to preview office documents")
                return

            def show_pdf(pdf):
                pages = thumbs.pdf_page_count(pdf) if pdf else 0
                if not pages:
                    self.info_scroll.hide()
                    self._no_preview(n, "This document couldn't be read")
                    return
                self.info_scroll.hide()
                self.pdf.show()
                self.pdf.load(pdf, pages)
                self.sub.setText(self.sub.text() + f" · {pages} page{'s' if pages != 1 else ''}")
                self.hint.setText("Space/Esc close · PgUp/PgDn · Shift ↑↓ scroll · Home/End · ↑↓ browse")
            if e == "pdf":
                show_pdf(path if thumbs.supported("x.pdf") else None)
            else:
                self._message("Converting with LibreOffice …")
                self._later(lambda: thumbs.office_pdf(path), show_pdf)
            return

        # --- e-books: cover, title, the beginning of the text
        if e == "epub":
            self._message("Opening book …")

            def book(info):
                self.info_scroll.hide()
                if not info:
                    self._no_preview(n, "This book couldn't be read")
                    return
                body = qv.epub_html(info, t2, t3)
                if info.get("cover"):
                    from PySide6.QtCore import QUrl as _U
                    body = (f'<p align="center"><img src="{_U.fromLocalFile(info["cover"]).toString()}" '
                            f'height="320"></p>') + body
                self._show_rich("html", body)
                self.hint.setText(self.SCROLL_HINT)
            self._later(lambda: thumbs.epub_info(path), book)
            return

        # --- fonts: samples in the font itself
        if e in qv.FONT_EXT:
            from PySide6.QtGui import QFontDatabase
            self._drop_font()
            fid = QFontDatabase.addApplicationFont(path)
            fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if fams:
                self._font_id = fid
                styles = QFontDatabase.styles(fams[0])
                self._show_rich("html", qv.font_html(fams[0], ", ".join(styles[:6]), t2, t3))
                self.sub.setText(self.sub.text() + f" · {fams[0]}")
                return

        # --- documents that read better rendered
        if e in qv.MD_EXT or e in qv.HTML_EXT or e == "ipynb":
            text = qv.notebook_markdown(path) if e == "ipynb" else qv.read_text(path)
            if text is not None:
                self._show_rich("html" if e in qv.HTML_EXT else "md", text, path)
                self._source = path
                self.hint.setText("Space/Esc close · S source · Shift ↑↓ scroll · ↑↓ browse · Enter open")
                return
        if e in qv.TABLE_EXT and self._show_table(path):
            return
        if e == "json":
            text = qv.pretty_json(path)
            if text is not None:
                self._show_text(text)
                return
        if e == "torrent":
            text = qv.torrent_summary(path)
            if text is not None:
                self._show_text(text)
                return

        # --- plain text, else the first bytes in hex
        try:
            with open(path, "rb") as fh:
                data = fh.read(400_000)
        except OSError as err:
            self._message(f"Cannot be read: {err}")
            return
        if b"\x00" not in data[:4096]:
            self._show_text(data.decode("utf-8", errors="replace"))
            return
        dump = qv.hex_dump(path)
        if dump:
            self._show_text(f"{fmt.kind_label(n.name, False)} – no preview for this type, these are its first "
                            f"bytes (Enter opens it):\n\n{dump}")
            return
        self._no_preview(n)

    def _set_cover(self, png):
        if not png:
            return
        img = QImageReader(png).read()
        if img.isNull():
            return
        dpr = self.devicePixelRatioF()
        side = int(min(360, max(160, self.height() - 260)) * dpr)
        pm = QPixmap.fromImage(img).scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.audio_art.setPixmap(pm)

    def _play_movie(self, path) -> bool:
        from PySide6.QtGui import QMovie
        mv = QMovie(path)
        if not mv.isValid():
            return False
        mv.jumpToFrame(0)
        size = mv.currentImage().size()
        avail = self.size() - QSize(40, 110)
        if size.width() > avail.width() or size.height() > avail.height():
            mv.setScaledSize(size.scaled(avail, Qt.KeepAspectRatio))
        self.movie = mv
        self.image.setMovie(mv)
        mv.start()
        self.image.show()
        frames = mv.frameCount()
        self.sub.setText(self.sub.text() + f" · {size.width()}×{size.height()}"
                         + (f" · {frames} frames" if frames > 1 else " · animated"))
        return True

    def _stop_movie(self):
        if self.movie is not None:
            self.movie.stop()
            self.image.setMovie(None)
            self.movie.deleteLater()
            self.movie = None

    def _drop_font(self):
        if self._font_id >= 0:
            from PySide6.QtGui import QFontDatabase
            QFontDatabase.removeApplicationFont(self._font_id)
            self._font_id = -1

    def _show_table(self, path) -> bool:
        from PySide6.QtWidgets import QTableWidgetItem
        from . import quickviews as qv
        rows, more = qv.table_rows(path)
        if not rows:
            return False
        head, body = rows[0], rows[1:]
        cols = max(len(r) for r in rows)
        self.table.clear()
        self.table.setColumnCount(cols)
        self.table.setRowCount(len(body))
        self.table.setHorizontalHeaderLabels(head + [""] * (cols - len(head)))
        for r, row in enumerate(body):
            for c, v in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        for c in range(cols):
            self.table.setColumnWidth(c, min(self.table.columnWidth(c), 320))
        self.table.scrollToTop()
        self.table.show()
        self.sub.setText(self.sub.text() + f" · {fmt.num(len(body))}{'+' if more else ''} rows · {cols} columns")
        self.hint.setText(self.SCROLL_HINT)
        return True

    def toggle_source(self):
        """S: Markdown/HTML/notebooks rendered ⇄ as source text."""
        if not self._source:
            return
        from . import quickviews as qv
        if self.rich.isVisible():
            self.rich.hide()
            self._show_text(qv.read_text(self._source) or "",
                            "Space/Esc close · S rendered · Shift ↑↓ scroll · ↑↓ browse · Enter open")
        else:
            self.text.hide()
            n = self.node
            if n is not None:
                self._source = None
                self._preview_file(n, self._source_path_for(n))

    def _source_path_for(self, n):
        path = n.path()
        if self.main.archive_of(path) is not None:
            return self.main.real_path(path, max_size=300_000_000) or path
        return path

    def hideEvent(self, e):
        self.stop_media()
        self.pdf.stop()
        self._stop_movie()
        self._gen += 1
        super().hideEvent(e)
        self.main.activateWindow()

    def _show_archive(self, path) -> bool:
        from ..core import archives
        try:
            if os.path.getsize(path) > 400_000_000:
                return False
            root = archives.list_tree(path).root
        except Exception:  # noqa: BLE001 - unreadable archive: fall back to the generic view
            return False
        lines = [f"{archives.kind(path).upper()} archive · {fmt.num(root.nfiles)} files · {fmt.num(root.ndirs)} folders"
                 f" · {fmt.size(root.size)} unpacked · {fmt.size(os.path.getsize(path))} packed", ""]
        shown = 0
        stack = [(c, 0) for c in reversed(root.children or [])]
        while stack and shown < 400:
            c, d = stack.pop()
            lines.append(f"{'   ' * d}{'▸ ' if c.is_dir else '   '}{c.name}  —  {fmt.size(c.size)}")
            shown += 1
            if c.is_dir and d < 1:
                stack.extend((k, d + 1) for k in reversed((c.children or [])[:30]))
        self.info.setText("\n".join(lines))
        self.info.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.info_scroll.verticalScrollBar().setValue(0)
        self.info_scroll.show()
        self.hint.setText("Space/Esc close · Enter browse inside · ↑↓ browse")
        return True

    def scroll_bar(self):
        """Vertical scroll bar of the preview that is showing (PDF pages, text, folder listing)."""
        if self.pdf.isVisible():
            return self.pdf.verticalScrollBar()
        if self.text.isVisible():
            return self.text.verticalScrollBar()
        if self.info_scroll.isVisible():
            return self.info_scroll.verticalScrollBar()
        if self.rich.isVisible():
            return self.rich.verticalScrollBar()
        if self.table.isVisible():
            return self.table.verticalScrollBar()
        return None

    def keyPressEvent(self, e):
        k = e.key()
        t = e.text().lower()
        sb = self.scroll_bar()
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        page = sb.pageStep() if sb is not None else 0  # pixels for PDFs/folders, lines for text
        if k in (Qt.Key_Space, Qt.Key_Escape) or t == "q":
            self.close()
        elif sb is not None and (k == Qt.Key_PageDown or t == "d" or (shift and k == Qt.Key_Down)):
            sb.setValue(sb.value() + max(1, int(page * (0.9 if k == Qt.Key_PageDown or t == "d" else 0.15))))
        elif sb is not None and (k == Qt.Key_PageUp or t == "u" or (shift and k == Qt.Key_Up)):
            sb.setValue(sb.value() - max(1, int(page * (0.9 if k == Qt.Key_PageUp or t == "u" else 0.15))))
        elif sb is not None and k == Qt.Key_Home:
            sb.setValue(0)
        elif sb is not None and k == Qt.Key_End:
            sb.setValue(sb.maximum())
        elif k == Qt.Key_Down or t == "j":
            self.main.move_selection(1)
        elif k == Qt.Key_Up or t == "k":
            self.main.move_selection(-1)
        elif t == "p":
            self.toggle_play()
        elif t == "s" and self._source is not None:
            self.toggle_source()
        elif k == Qt.Key_Right:
            self.seek(5000)
        elif k == Qt.Key_Left:
            self.seek(-5000)
        elif t == "m" and self.player is not None:
            self.audio.setMuted(not self.audio.isMuted())
        elif t == "o" or k in (Qt.Key_Return, Qt.Key_Enter):
            if self.node is not None:
                self.stop_media()
                from ..core import archives
                if t != "o" and not self.node.is_dir and archives.is_archive(self.node.name):
                    self.close()
                    self.main.activate_file(self.node.path())   # Enter: browse the archive in Atlas
                else:
                    self.main.open_paths([self.node.path()])
        else:
            super().keyPressEvent(e)


SHORTCUTS = [
    ("Navigation", [
        ("j / k  ·  ↑ / ↓", "Move selection"),
        ("l  ·  →  ·  Enter", "Open folder / open file"),
        ("h  ·  ←  ·  Backspace", "Parent folder"),
        ("Alt ← / Alt →  ·  [ / ]", "Back / forward"),
        ("Ctrl T  ·  Ctrl W", "New tab · close tab"),
        ("Ctrl Tab  ·  Ctrl PgUp/PgDn", "Next / previous tab"),
        ("Alt 1 … 9  ·  Ctrl Shift T", "Go to tab · reopen closed tab"),
        ("Middle-click folder", "Open in a new tab"),
        ("g g  /  G", "Top / bottom of list"),
        ("g h · g d · g o · g s", "Home · Downloads · Documents · Computer"),
        ("Ctrl D", "Add the folder to the sidebar (again: remove it)"),
        ("Ctrl K", "Commands & search (files, folders, paths) · start with ? to search inside files"),
        ("Ctrl L", "Type a path (with suggestions)"),
        ("Ctrl Shift L", "Edit the path bar · or click next to the path; right-click copies it"),
        ("/  ·  Ctrl F", "Filter (also subfolders) · ext:lua  type:image  >100M  7d  >1y  dir:  · ?text inside files"),
    ]),
    ("Views", [
        ("1 … 9", "Overview · Clean Up · Duplicates · Large · Downloads · Virus · Pile · Network · Shelf"),
        ("t", "Toggle treemap"),
        ("i  ·  Ctrl I", "Toggle details panel"),
        ("Ctrl B", "Toggle sidebar"),
        (".", "Show/hide hidden files"),
        ("Ctrl R  ·  F5", "Update (rescan in the background)"),
        ("?  ·  F1", "This help"),
        ("Ctrl ,", "Settings (content preview …)"),
    ]),
    ("Files", [
        ("Space", "Quick Look: images (WebP, HEIC, RAW …), PDF, Office, EPUB, Markdown, CSV, fonts; plays media"),
        ("Shift ↑↓  ·  PgUp/PgDn", "Quick Look: scroll documents, text, tables"),
        ("S  (Quick Look)", "Markdown / HTML / notebook: rendered ⇄ source"),
        ("Enter  ·  o", "Open with default app"),
        ("T  ·  !", "Terminal here · run a command on the selection"),
        ("s  ·  Ctrl Shift V", "Put on / take off the shelf · copy the shelf here"),
        ("Drag & drop", "Drag files into other apps · drop onto Atlas · hover a folder to open it"),
        ("Ctrl Enter", "Open with … (choose app, “always”)"),
        ("e", "Show in folder"),
        ("y  ·  Ctrl Shift C", "Copy path"),
        ("x", "Add to / remove from discard pile"),
        ("Del", "Put on the discard pile (delete it there)"),
        ("Shift Del", "Delete permanently"),
        ("F2", "Rename · several selected: batch rename (pattern, numbering, preview)"),
        ("F3", "Dual view: two folders side by side"),
        ("F5 / F6  (dual view)", "Copy / move the selection to the other side"),
        ("Tab  (dual view)", "Switch between left and right"),
        ("Ctrl Alt N", "New window (all windows share copies in progress, history, pile)"),
        ("Ctrl C / X / V", "Copy / cut (greyed out until pasted, Esc cancels) / paste"),
        ("Ctrl Shift N", "New folder"),
        ("Ctrl N", "New file – type name and extension, Esc cancels"),
        ("Enter on zip/tar", "Browse the archive inside Atlas (Backspace leaves)"),
        ("Ctrl E", "Extract here into “name/” · inside an archive: extract selection"),
        ("Ctrl Shift E", "Extract and replace (archive goes on the discard pile)"),
        ("Shift ↑↓", "Mark – let go of Shift and the marks stay, arrows move the cursor"),
        ("Insert  ·  Ctrl Space", "Mark row and move on · toggle the row"),
        ("Tap Shift", "Mark the cursor row (or the row under the mouse) – it stays marked"),
        ("Drag a marked row", "Drags all marked items (other side, other window, other app)"),
        ("Esc", "Clear the marks (keeps the row under the cursor)"),
        ("Ctrl A", "Select all"),
        ("Ctrl Z  ·  U", "Undo the last operation · pick one from the undo history"),
    ]),
    ("Tools", [
        ("Enter", "Primary action (search, scan, sort …)"),
        ("a", "Duplicates: auto-mark · Clean Up: select all"),
        ("Space", "Clean Up: check/uncheck entry"),
        ("q / i", "Virus scan: quarantine / ignore"),
        ("u", "Downloads: undo"),
        ("Tab", "Virus scan: findings ↔ quarantine"),
        ("Esc", "Cancel running scan or search"),
    ]),
    ("Git", [
        ("Ctrl G  ·  click ⎇ chip", "Git panel: overview, changes, graph, files, branches"),
        ("1 … 6", "Git panel tabs"),
        ("Space  ·  Ctrl Enter", "Stage / unstage · commit"),
    ]),
]


class HelpDialog(QDialog):
    def hideEvent(self, e):
        super().hideEvent(e)
        self.parentWidget().activateWindow()

    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle("Keyboard Shortcuts")
        self.setStyleSheet(f"QDialog {{ background: {theme.PANEL}; }}")
        grid = QGridLayout()
        grid.setHorizontalSpacing(36)
        grid.setVerticalSpacing(4)
        col_rows = [0, 0]
        for i, (section, items) in enumerate(SHORTCUTS):
            col = 0 if i in (0, 1, 4) else 1
            r = col_rows[col]
            if r:
                grid.setRowMinimumHeight(r, 14)
                r += 1
            grid.addWidget(label(section.upper(), "SectionLabel"), r, col * 2, 1, 2)
            r += 1
            for keys, desc in items:
                k = QLabel(keys)
                k.setStyleSheet(f"color: {theme.TEXT}; font-weight: 600; font-family: '{theme.MONO}'; font-size: 12px;")
                d = label(desc, "Muted")
                grid.addWidget(k, r, col * 2)
                grid.addWidget(d, r, col * 2 + 1)
                r += 1
            col_rows[col] = r
        title = label("Keyboard Shortcuts", "Title")
        sub = label("Everything in Atlas works from the keyboard. Esc closes this.", "Muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 20, 26, 22)
        lay.setSpacing(14)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addLayout(grid)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Escape, Qt.Key_Question, Qt.Key_F1, Qt.Key_Return, Qt.Key_Space) or e.text() == "?":
            self.close()
        else:
            super().keyPressEvent(e)


# ============================================================================ run a command
class RunCommandDialog(QDialog):
    """!: a shell command in the current folder; {} = the selected paths, {n} = their names, {dir} = the folder.
    The output is shown when it finishes; "In a terminal" runs it in a terminal window instead."""

    def __init__(self, main, folder: str, paths: list[str]):
        super().__init__(main)
        from PySide6.QtWidgets import QCheckBox, QComboBox
        from .state import settings
        self.main, self.folder, self.paths = main, folder, paths
        self.proc = None
        self.setWindowTitle("Run Command")
        self.resize(720, 200)
        self.setStyleSheet(f"QDialog {{ background: {theme.PANEL}; }}")
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.NoInsert)
        hist = settings().value("run/history", []) or []
        self.combo.addItems([h for h in (hist if isinstance(hist, list) else [hist]) if h])
        self.combo.setCurrentText("")
        self.combo.lineEdit().setPlaceholderText("e.g.  chmod +x {}    ·    ffmpeg -i {} out.mp3    ·    make")
        sel = (f"{len(paths)} selected: " + ", ".join(os.path.basename(p) for p in paths[:3])
               + (" …" if len(paths) > 3 else "")) if paths else "nothing selected"
        info = label(f"In {fmt.home_short(folder)}  ·  {sel}  ·  {{}} = selected paths, {{n}} = names", "Muted",
                     wrap=True)
        self.term = QCheckBox("In a terminal (for interactive commands)")
        self.term.setChecked(settings().value("run/terminal", False, type=bool))
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setStyleSheet(f"font-family: '{theme.MONO}'; font-size: 12px;")
        self.out.hide()
        self.state = label("", "Faint")
        self.b_run = QPushButton("Run")
        self.b_run.setProperty("variant", "primary")
        self.b_run.clicked.connect(self.run)
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.close)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.addWidget(label("Run Command", "Title"))
        lay.addWidget(info)
        lay.addWidget(self.combo)
        lay.addWidget(self.term)
        lay.addWidget(self.out, 1)
        lay.addLayout(hbox(self.state, None, b_close, self.b_run))
        self.combo.lineEdit().returnPressed.connect(self.run)
        self.combo.setFocus()

    def command(self) -> str:
        from ..core import terminal
        return terminal.expand(self.combo.currentText().strip(), self.paths, self.folder)

    def run(self):
        from ..core import terminal
        from .state import settings
        raw = self.combo.currentText().strip()
        if not raw or (self.proc is not None and self.proc.state() != QProcess.NotRunning):
            return
        hist = settings().value("run/history", []) or []
        hist = [raw] + [h for h in (hist if isinstance(hist, list) else [hist]) if h and h != raw]
        settings().setValue("run/history", hist[:30])
        settings().setValue("run/terminal", self.term.isChecked())
        cmd = self.command()
        if self.term.isChecked():
            ok = terminal.open_in(self.folder, ["sh", "-c", f'{cmd}; echo; echo "[exit $?] – Enter closes"; read _'])
            if not ok:
                self.main.toast("No terminal found – set $TERMINAL", "error")
            self.close()
            return
        self.out.clear()
        self.out.show()
        self.resize(self.width(), max(self.height(), 460))
        self.state.setText("Running …")
        self.b_run.setEnabled(False)
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.folder)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self.proc.start("sh", ["-c", cmd])

    def _read(self):
        data = self.proc.readAllStandardOutput().data().decode("utf-8", "replace")
        self.out.moveCursor(self.out.textCursor().MoveOperation.End)
        self.out.insertPlainText(data)
        self.out.ensureCursorVisible()

    def _done(self, code, _status):
        self._read()
        self.b_run.setEnabled(True)
        self.state.setText(f"Finished · exit code {code}" if code == 0 else f"Failed · exit code {code}")
        self.state.setStyleSheet(f"color: {theme.OK if code == 0 else theme.DANGER};")
        if not self.out.toPlainText().strip():
            self.out.setPlainText("(no output)")
        self.main.after_external_change([self.folder])

    def closeEvent(self, e):
        if self.proc is not None and self.proc.state() != QProcess.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(1000)
        super().closeEvent(e)


# ============================================================================ undo history
class UndoHistory(QDialog):
    """U: everything Atlas can undo, newest first. Enter undoes the selected entry."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Undo History")
        self.resize(620, 460)
        self.setStyleSheet(f"QDialog {{ background: {theme.PANEL}; }}")
        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _it: self.undo_selected())
        self.b_undo = QPushButton("Undo")
        self.b_undo.setProperty("variant", "primary")
        self.b_undo.clicked.connect(self.undo_selected)
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.close)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.addWidget(label("Undo History", "Title"))
        lay.addWidget(label("Newest first. Any entry can be undone, not just the last one. Nothing gets deleted: "
                            "copies and new files go on the discard pile.", "Muted", wrap=True))
        lay.addWidget(self.list, 1)
        lay.addLayout(hbox(None, b_close, self.b_undo))
        self.fill()

    def fill(self):
        import time as _time
        self.list.clear()
        now = _time.time()
        for i in range(len(self.main.undo_stack) - 1, -1, -1):
            e = self.main.undo_stack[i]
            ago = int(now - e["time"])
            when = "just now" if ago < 60 else f"{ago // 60} min ago" if ago < 3600 else f"{ago // 3600} h ago"
            it = QListWidgetItem(f"{e['label']}     ·  {when}")
            it.setData(Qt.UserRole, i)
            self.list.addItem(it)
        if not self.main.undo_stack:
            it = QListWidgetItem("Nothing to undo yet")
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)
        else:
            self.list.setCurrentRow(0)
        self.b_undo.setEnabled(bool(self.main.undo_stack))
        self.list.setFocus()

    def undo_selected(self):
        it = self.list.currentItem()
        if it is None or it.data(Qt.UserRole) is None:
            return
        row = self.list.currentRow()
        self.main.undo_entry(it.data(Qt.UserRole))
        self.fill()
        if self.list.count() and self.main.undo_stack:
            self.list.setCurrentRow(min(row, self.list.count() - 1))
