"""Built-in viewers and editors (F4): text and code (Markdown with live preview), CSV/TSV tables, images, audio and
video. Each opens in its own window; the main window keeps them in `main.editors`."""
from __future__ import annotations

import codecs
import csv
import io
import json
import os
import re
import tempfile

from PySide6.QtCore import QFileSystemWatcher, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QImageReader, QKeySequence, QMovie,
                           QPainter, QPixmap, QShortcut, QTextCharFormat, QTextCursor, QTextFormat,
                           QTransform)
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QSlider,
                               QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QTextEdit, QVBoxLayout,
                               QWidget)

from ..core import fmt, preview, thumbs
from . import icons, syntax, theme
from .widgets import button, hbox, label

TABLE_EXT = {"csv", "tsv"}
MAX_TEXT = 30_000_000


def kind_for(path: str) -> str | None:
    """Which built-in window fits a file: "image", "media", "table", "text" – or None."""
    if os.path.isdir(path):
        return None
    name = os.path.basename(path)
    cat = fmt.category(name)
    ext = fmt.ext(name)
    if cat == "Images" and ext not in ("psd", "xcf", "kra", "ora", "exr"):
        return "image"
    if cat in ("Videos", "Music"):
        return "media"
    if ext in TABLE_EXT:
        return "table"
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if size > MAX_TEXT:
        return None
    if ext in preview.TEXT_EXT or ext in syntax.EXT2LANG or preview.text_snippet(path) is not None or size == 0:
        return "text"
    return None


def open_file(main, path: str, line: int | None = None):
    """Open path in the fitting built-in window (or bring an existing one up). Returns the window or None."""
    path = os.path.abspath(path)
    for w in list(main.editors):
        if getattr(w, "path", None) == path and w.isVisible():
            w.show()
            w.raise_()
            w.activateWindow()
            if line and isinstance(w, TextEditor):
                w.goto_line(line)
            return w
    kind = kind_for(path)
    cls = {"image": ImageViewer, "media": MediaPlayer, "table": TableEditor, "text": TextEditor}.get(kind)
    if cls is None:
        return None
    w = cls(main, path)
    if not getattr(w, "ok", True):
        w.deleteLater()
        return None
    main.editors.append(w)
    w.destroyed.connect(lambda *_: main.editors.remove(w) if w in main.editors else None)
    w.resize(1100, 760)
    w.show()
    if line and isinstance(w, TextEditor):
        w.goto_line(line)
    return w


def siblings(path: str, cat: str) -> list[str]:
    """Files of the same category in the same folder, sorted by name (for ← / → browsing)."""
    d = os.path.dirname(path)
    try:
        names = sorted((e for e in os.listdir(d) if fmt.category(e) == cat and not e.startswith(".")), key=str.lower)
    except OSError:
        return [path]
    out = [os.path.join(d, n) for n in names]
    if path not in out:
        out.append(path)
    return out


def write_atomic(path: str, data: bytes):
    """Write a file without ever leaving it half-written; keeps its permissions (and follows a symlink)."""
    real = os.path.realpath(path)
    d = os.path.dirname(real)
    fd, tmp = tempfile.mkstemp(prefix=".atlas-save-", dir=d)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            st = os.stat(real)
            os.chmod(tmp, st.st_mode & 0o7777)
        except OSError:
            pass
        os.replace(tmp, real)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def decode(data: bytes) -> tuple[str, str]:
    """Bytes → (text, encoding name). UTF-8 (with or without BOM), UTF-16 with BOM, else Latin-1."""
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8", "replace"), "utf-8-sig"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace"), "utf-16"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


# ============================================================================ base window
class EditorWindow(QWidget):
    kind_name = "Viewer"

    def __init__(self, main, path: str):
        super().__init__(None, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.main = main
        self.path = path
        self.ok = True
        self.setStyleSheet(f"EditorWindow, QWidget#EdRoot {{ background: {theme.BG}; }}")
        self.status = label("", "Faint")
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.msg = label("", "Muted")
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(6)
        self.toolbar.setContentsMargins(10, 8, 10, 6)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        foot = QFrame()
        foot.setObjectName("StatusBar")
        foot.setLayout(hbox(self.status, None, self.msg, margins=(12, 4, 12, 4)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(self.toolbar)
        lay.addLayout(self.body, 1)
        lay.addWidget(foot)
        self._msg_timer = QTimer(self, singleShot=True, interval=3500, timeout=lambda: self.msg.setText(""))
        self.shortcut("Ctrl+W", self.close)
        self.update_title()

    def shortcut(self, keys: str, fn):
        s = QShortcut(QKeySequence(keys), self)
        s.setContext(Qt.WindowShortcut)
        s.activated.connect(fn)
        return s

    def tool(self, text, icon_name, fn, tip=None, shortcut=None, checkable=False):
        b = button(text, icon_name, tip=tip, shortcut=shortcut, on_click=None if checkable else fn)
        if checkable:
            b.setCheckable(True)
            b.toggled.connect(fn)
        self.toolbar.addWidget(b)
        return b

    def say(self, text: str, ms: int = 3500):
        self.msg.setText(text)
        self._msg_timer.start(ms)

    def update_title(self, modified=False):
        self.setWindowTitle(f"{'● ' if modified else ''}{os.path.basename(self.path)} — {self.kind_name} · Atlas")

    def open_default(self):
        from ..core import fileops
        fileops.open_default(self.path)


# ============================================================================ text editor
class Gutter(QWidget):
    def __init__(self, ed: "CodeEdit"):
        super().__init__(ed)
        self.ed = ed

    def sizeHint(self):
        return QSize(self.ed.gutter_width(), 0)

    def paintEvent(self, e):
        self.ed.paint_gutter(e)


class CodeEdit(QPlainTextEdit):
    """Plain text editing with line numbers, current-line highlight, auto-indent, block indent/unindent,
    comment toggling, moving and duplicating lines."""

    def __init__(self):
        super().__init__()
        self.comment = None
        self.indent = "    "
        f = QFont(theme.MONO)
        f.setStyleHint(QFont.Monospace)
        f.setPointSizeF(10.5)
        self.setFont(f)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setStyleSheet(f"QPlainTextEdit {{ background: {theme.BG}; color: {theme.TEXT}; border: none; "
                           f"selection-background-color: #264f78; }}")
        self.gutter = Gutter(self)
        self.blockCountChanged.connect(lambda _: self.setViewportMargins(self.gutter_width(), 0, 0, 0))
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._highlight_line)
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)
        self._highlight_line()

    # -- gutter
    def gutter_width(self):
        return 18 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(self.blockCount())))

    def _update_gutter(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cr = self.contentsRect()
        self.gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def paint_gutter(self, e):
        p = QPainter(self.gutter)
        p.fillRect(e.rect(), QColor(theme.PANEL))
        block = self.firstVisibleBlock()
        num = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        cur = self.textCursor().blockNumber()
        fm = self.fontMetrics()
        while block.isValid() and top <= e.rect().bottom():
            if block.isVisible() and bottom >= e.rect().top():
                p.setPen(QColor(theme.TEXT if num == cur else theme.TEXT3))
                p.drawText(0, top, self.gutter.width() - 8, fm.height(), Qt.AlignRight, str(num + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            num += 1

    def _highlight_line(self):
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(QColor(255, 255, 255, 10))
        sel.format.setProperty(QTextFormat.FullWidthSelection, True)
        sel.cursor = self.textCursor()
        sel.cursor.clearSelection()
        self.setExtraSelections([sel] + getattr(self, "find_marks", []))

    # -- editing helpers
    def _selected_blocks(self):
        c = self.textCursor()
        doc = self.document()
        start = doc.findBlock(c.selectionStart())
        end = doc.findBlock(c.selectionEnd() - (1 if c.hasSelection() and c.selectionEnd() > c.selectionStart()
                                                and doc.findBlock(c.selectionEnd()).position() == c.selectionEnd()
                                                else 0))
        return start, end

    def _edit_lines(self, fn):
        """Apply fn(list of lines) → list of lines to the selected lines, as one undo step; keep them selected."""
        start, end = self._selected_blocks()
        c = QTextCursor(self.document())
        c.setPosition(start.position())
        c.setPosition(end.position() + end.length() - 1, QTextCursor.KeepAnchor)
        lines = c.selectedText().split("\u2029")
        new = "\n".join(fn(lines))
        first = start.position()
        c.beginEditBlock()
        c.insertText(new)
        c.endEditBlock()
        c.setPosition(first)
        c.setPosition(first + len(new), QTextCursor.KeepAnchor)
        self.setTextCursor(c)

    def indent_lines(self, back=False):
        def fn(lines):
            if not back:
                return [self.indent + l if l.strip() else l for l in lines]
            out = []
            for l in lines:
                if l.startswith("\t"):
                    out.append(l[1:])
                else:
                    n = len(l) - len(l.lstrip(" "))
                    out.append(l[min(n, len(self.indent)):])
            return out
        self._edit_lines(fn)

    def toggle_comment(self):
        pre = self.comment
        if not pre:
            return

        def fn(lines):
            body = [l for l in lines if l.strip()]
            if body and all(l.lstrip().startswith(pre) for l in body):
                return [re.sub("^(\\s*)" + re.escape(pre) + " ?", r"\1", l, count=1) for l in lines]
            ind = min((len(l) - len(l.lstrip()) for l in body), default=0)
            return [l[:ind] + pre + " " + l[ind:] if l.strip() else l for l in lines]
        self._edit_lines(fn)

    def move_lines(self, delta: int):
        start, end = self._selected_blocks()
        doc = self.document()
        if (delta < 0 and start.blockNumber() == 0) or (delta > 0 and end.blockNumber() == doc.blockCount() - 1):
            return
        c = QTextCursor(doc)
        c.beginEditBlock()
        if delta < 0:
            prev = start.previous()
            c.setPosition(prev.position())
            c.setPosition(end.position() + end.length() - 1, QTextCursor.KeepAnchor)
            lines = c.selectedText().split("\u2029")
            lines = lines[1:] + lines[:1]
            c.insertText("\n".join(lines))
            first = prev.position()
        else:
            nxt = end.next()
            c.setPosition(start.position())
            c.setPosition(nxt.position() + nxt.length() - 1, QTextCursor.KeepAnchor)
            lines = c.selectedText().split("\u2029")
            lines = lines[-1:] + lines[:-1]
            c.insertText("\n".join(lines))
            first = start.position() + len(lines[0]) + 1
        c.endEditBlock()
        n = end.blockNumber() - start.blockNumber()
        b = doc.findBlock(first)
        last = doc.findBlockByNumber(b.blockNumber() + n)
        c = QTextCursor(doc)
        c.setPosition(b.position())
        c.setPosition(last.position() + last.length() - 1, QTextCursor.KeepAnchor)
        self.setTextCursor(c)

    def duplicate_lines(self):
        start, end = self._selected_blocks()
        c = QTextCursor(self.document())
        c.setPosition(start.position())
        c.setPosition(end.position() + end.length() - 1, QTextCursor.KeepAnchor)
        text = c.selectedText().replace("\u2029", "\n")
        c.clearSelection()
        c.insertText("\n" + text)

    def keyPressEvent(self, e):
        k, m = e.key(), e.modifiers()
        ctrl = bool(m & Qt.ControlModifier)
        if k == Qt.Key_Tab and not ctrl and self.textCursor().hasSelection():
            self.indent_lines()
            return
        if k == Qt.Key_Backtab:
            self.indent_lines(back=True)
            return
        if k == Qt.Key_Tab and not ctrl and not m & Qt.ShiftModifier:
            self.insertPlainText(self.indent)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter) and not ctrl and not m & Qt.ShiftModifier:
            line = self.textCursor().block().text()[:self.textCursor().positionInBlock()]
            ind = line[:len(line) - len(line.lstrip())]
            if line.rstrip().endswith((":", "{", "[", "(")) or re.search(r"\b(then|do|function\b.*\))\s*$", line):
                ind += self.indent
            self.insertPlainText("\n" + ind)
            self.ensureCursorVisible()
            return
        if k == Qt.Key_Backspace and not ctrl and not self.textCursor().hasSelection():
            c = self.textCursor()
            before = c.block().text()[:c.positionInBlock()]
            if before and not before.strip(" ") and len(before) % len(self.indent) == 0:
                for _ in range(len(self.indent)):
                    c.deletePreviousChar()
                return
        if ctrl and k == Qt.Key_Slash:
            self.toggle_comment()
            return
        if ctrl and k == Qt.Key_D:
            self.duplicate_lines()
            return
        if m & Qt.AltModifier and k in (Qt.Key_Up, Qt.Key_Down):
            self.move_lines(-1 if k == Qt.Key_Up else 1)
            return
        super().keyPressEvent(e)


class FindBar(QFrame):
    """Find (Ctrl+F) and replace (Ctrl+H): case, regex, whole word; Enter/F3 next, Shift+Enter/Shift+F3 previous."""

    def __init__(self, ed: CodeEdit, on_msg):
        super().__init__()
        self.ed = ed
        self.on_msg = on_msg
        self.setObjectName("FindBar")
        self.setStyleSheet(f"QFrame#FindBar {{ background: {theme.PANEL}; border-top: 1px solid {theme.BORDER}; }}")
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find")
        self.repl = QLineEdit()
        self.repl.setPlaceholderText("Replace with")
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Match case")
        self.word = QCheckBox("Word")
        self.regex = QCheckBox(".*")
        self.regex.setToolTip("Regular expression (\\1 … in the replacement)")
        self.count = label("", "Faint")
        b_prev = button("", "up", tip="Previous (Shift+Enter)", on_click=lambda: self.next(back=True))
        b_next = button("", "down", tip="Next (Enter)", on_click=self.next)
        self.b_repl = button("Replace", None, on_click=self.replace_one)
        self.b_all = button("Replace All", None, on_click=self.replace_all)
        b_close = button("", "x", tip="Close (Esc)", on_click=self.close_bar)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(4)
        lay.addLayout(hbox(self.find, self.case, self.word, self.regex, b_prev, b_next, self.count, b_close))
        self.repl_row = QWidget()
        self.repl_row.setLayout(hbox(self.repl, self.b_repl, self.b_all))
        lay.addWidget(self.repl_row)
        self.find.textChanged.connect(lambda _: self.mark_all())
        for cb in (self.case, self.word, self.regex):
            cb.toggled.connect(lambda _: self.mark_all())
        self.find.returnPressed.connect(self.next)
        self.repl.returnPressed.connect(self.replace_one)
        self.find.installEventFilter(self)
        self.repl.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, e):
        if e.type() == e.Type.KeyPress:
            if e.key() == Qt.Key_Escape:
                self.close_bar()
                return True
            if e.key() in (Qt.Key_Return, Qt.Key_Enter) and e.modifiers() & Qt.ShiftModifier and obj is self.find:
                self.next(back=True)
                return True
        return super().eventFilter(obj, e)

    def open_bar(self, replace=False):
        self.show()
        self.repl_row.setVisible(replace)
        sel = self.ed.textCursor().selectedText()
        if sel and "\u2029" not in sel:
            self.find.setText(sel)
        self.find.setFocus()
        self.find.selectAll()
        self.mark_all()

    def close_bar(self):
        self.hide()
        self.ed.find_marks = []
        self.ed._highlight_line()
        self.ed.setFocus()

    def _pattern(self):
        text = self.find.text()
        if not text:
            return None
        pat = text if self.regex.isChecked() else re.escape(text)
        if self.word.isChecked():
            pat = r"\b" + pat + r"\b"
        try:
            return re.compile(pat, 0 if self.case.isChecked() else re.IGNORECASE)
        except re.error as e:
            self.count.setText(f"Bad pattern: {e.msg}")
            return None

    def _matches(self):
        rx = self._pattern()
        if rx is None:
            return rx, []
        text = self.ed.toPlainText()
        return rx, [m for m in rx.finditer(text) if m.end() > m.start()][:20000]

    def mark_all(self):
        rx, ms = self._matches()
        marks = []
        f = QTextCharFormat()
        f.setBackground(QColor(255, 214, 10, 70))
        for m in ms[:3000]:
            s = QTextEdit.ExtraSelection()
            s.format = f
            c = QTextCursor(self.ed.document())
            c.setPosition(m.start())
            c.setPosition(m.end(), QTextCursor.KeepAnchor)
            s.cursor = c
            marks.append(s)
        self.ed.find_marks = marks
        self.ed._highlight_line()
        if rx is not None:
            self.count.setText(f"{len(ms)} match{'es' if len(ms) != 1 else ''}" if ms else "No matches")
        elif not self.find.text():
            self.count.setText("")

    def next(self, back=False):
        rx, ms = self._matches()
        if not ms:
            return False
        c = self.ed.textCursor()
        pos = c.selectionStart() if back else c.selectionEnd()
        if back:
            cand = [m for m in ms if m.end() <= pos and not (m.start() == c.selectionStart() and c.hasSelection()
                                                               and m.end() == c.selectionEnd())]
            m = cand[-1] if cand else ms[-1]
        else:
            m = next((m for m in ms if m.start() >= pos), ms[0])
        c.setPosition(m.start())
        c.setPosition(m.end(), QTextCursor.KeepAnchor)
        self.ed.setTextCursor(c)
        self.ed.centerCursor()
        self.count.setText(f"{ms.index(m) + 1} of {len(ms)}")
        return True

    def _expand(self, m):
        return m.expand(self.repl.text()) if self.regex.isChecked() else self.repl.text()

    def replace_one(self):
        rx = self._pattern()
        if rx is None:
            return
        c = self.ed.textCursor()
        sel = c.selectedText()
        m = rx.fullmatch(sel) if sel else None
        if m:
            c.insertText(self._expand(m))
        self.next()
        self.mark_all()

    def replace_all(self):
        rx = self._pattern()
        if rx is None:
            return
        text = self.ed.toPlainText()
        new, n = rx.subn(lambda m: self._expand(m), text)
        if n:
            c = self.ed.textCursor()
            pos = c.position()
            c.beginEditBlock()
            c.select(QTextCursor.Document)
            c.insertText(new)
            c.endEditBlock()
            c.setPosition(min(pos, len(new)))
            self.ed.setTextCursor(c)
        self.on_msg(f"Replaced {n} occurrence{'s' if n != 1 else ''}")
        self.mark_all()


class TextEditor(EditorWindow):
    kind_name = "Editor"

    def __init__(self, main, path: str):
        super().__init__(main, path)
        self.encoding = "utf-8"
        self.eol = "\n"
        self.lang = syntax.language_for(path)
        self.ed = CodeEdit()
        self.ed.comment = syntax.comment_prefix(self.lang)
        self.hl = syntax.Highlighter(self.ed.document(), self.lang)
        self.findbar = FindBar(self.ed, self.say)
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)
        self.preview.setStyleSheet(f"QTextBrowser {{ background: {theme.PANEL}; color: {theme.TEXT}; border: none; "
                                   f"padding: 14px; }}")
        self.split = QSplitter(Qt.Horizontal)
        self.split.addWidget(self.ed)
        self.split.addWidget(self.preview)
        self.preview.hide()
        self.body.addWidget(self.split, 1)
        self.body.addWidget(self.findbar)
        self._preview_timer = QTimer(self, singleShot=True, interval=250, timeout=self._render_preview)

        self.tool("Save", "save", self.save, shortcut="Ctrl+S")
        self.tool("Find", "search", lambda: self.findbar.open_bar(), shortcut="Ctrl+F")
        self.tool("Replace", None, lambda: self.findbar.open_bar(True), shortcut="Ctrl+H")
        self.b_wrap = self.tool("Wrap", None, self.set_wrap, tip="Wrap long lines (Alt+Z)", checkable=True)
        self.b_prev = self.tool("Preview", "eye", self.set_preview, tip="Rendered preview side by side (Ctrl+Shift+V)",
                                checkable=True)
        self.b_fmt = self.tool("Format", None, self.format_json, tip="Pretty-print the JSON (Ctrl+Shift+F)")
        self.toolbar.addStretch(1)
        self.tool("Open With Default App", "open", self.open_default)
        self.b_prev.setVisible(self.lang in ("markdown", "markup"))
        self.b_fmt.setVisible(self.lang == "json")

        self.shortcut("Ctrl+S", self.save)
        self.shortcut("Ctrl+Shift+S", self.save_as)
        self.shortcut("Ctrl+F", lambda: self.findbar.open_bar())
        self.shortcut("Ctrl+H", lambda: self.findbar.open_bar(True))
        self.shortcut("Ctrl+R", lambda: self.findbar.open_bar(True))
        self.shortcut("F3", lambda: self.findbar.next())
        self.shortcut("Shift+F3", lambda: self.findbar.next(back=True))
        self.shortcut("Ctrl+G", self.ask_line)
        self.shortcut("Alt+Z", lambda: self.b_wrap.toggle())
        self.shortcut("Ctrl+Shift+V", lambda: self.b_prev.toggle() if self.b_prev.isVisible() else None)
        self.shortcut("Ctrl+Shift+F", lambda: self.format_json() if self.lang == "json" else None)
        self.shortcut("Ctrl+=", lambda: self.zoom(1))
        self.shortcut("Ctrl++", lambda: self.zoom(1))
        self.shortcut("Ctrl+-", lambda: self.zoom(-1))
        self.shortcut("Ctrl+0", lambda: self.zoom(0))

        self.watch = QFileSystemWatcher(self)
        self.watch.fileChanged.connect(self._changed_on_disk)
        self._saving = False
        self.banner = QFrame()
        self.banner.setStyleSheet("QFrame { background: rgba(255,159,10,0.14); border-bottom: 1px solid "
                                  "rgba(255,159,10,0.35); }")
        self.banner_text = label("This file was changed by another program.", None)
        self.banner.setLayout(hbox(self.banner_text, None, button("Reload", "refresh", on_click=self.reload),
                                   button("Keep Mine", None, on_click=self.banner.hide), margins=(12, 5, 12, 5)))
        self.banner.hide()
        self.body.insertWidget(0, self.banner)

        if not self.load():
            self.ok = False
            return
        self.ed.document().modificationChanged.connect(lambda m: self.update_title(m))
        self.ed.cursorPositionChanged.connect(self.update_status)
        self.ed.textChanged.connect(lambda: self._preview_timer.start() if self.preview.isVisible() else None)
        if self.lang == "markdown":
            self.b_prev.setChecked(True)
        self.update_status()
        self.ed.setFocus()

    # -- file
    def load(self) -> bool:
        try:
            with open(self.path, "rb") as fh:
                data = fh.read(MAX_TEXT + 1)
        except OSError as e:
            self.main.toast(f"Could not open: {e.strerror}", "error")
            return False
        if len(data) > MAX_TEXT:
            self.main.toast("Too large for the built-in editor", "info")
            return False
        text, self.encoding = decode(data)
        self.eol = "\r\n" if "\r\n" in text[:100000] else "\n"
        text = text.replace("\r\n", "\n")
        self.ed.setPlainText(text)
        self.ed.document().setModified(False)
        self.ed.setReadOnly(False)
        self.read_only = not os.access(self.path, os.W_OK)
        if self.watch.files():
            self.watch.removePaths(self.watch.files())
        self.watch.addPath(self.path)
        self.update_title()
        return True

    def reload(self):
        c = self.ed.textCursor().position()
        v = self.ed.verticalScrollBar().value()
        self.banner.hide()
        if self.load():
            c2 = self.ed.textCursor()
            c2.setPosition(min(c, len(self.ed.toPlainText())))
            self.ed.setTextCursor(c2)
            self.ed.verticalScrollBar().setValue(v)
            self.say("Reloaded from disk")

    def _changed_on_disk(self, _p):
        if self._saving:
            return
        if not os.path.exists(self.path):
            QTimer.singleShot(300, lambda: self.watch.addPath(self.path) if os.path.exists(self.path) else
                              self.say("The file was deleted or moved – Save writes it again", 8000))
            return
        if self.path not in self.watch.files():
            self.watch.addPath(self.path)
        if self.ed.document().isModified():
            self.banner.show()
        else:
            self.reload()

    def _data(self) -> bytes:
        text = self.ed.toPlainText()
        if self.eol != "\n":
            text = text.replace("\n", self.eol)
        try:
            return text.encode(self.encoding)
        except UnicodeEncodeError:
            self.encoding = "utf-8"
            return text.encode("utf-8")

    def save(self) -> bool:
        if self.lang == "json" and self.path.lower().endswith(".json"):
            try:
                json.loads(self.ed.toPlainText() or "null")
            except ValueError as e:
                self.say(f"Saved, but the JSON is not valid: {e}", 8000)
        self._saving = True
        try:
            write_atomic(self.path, self._data())
        except OSError as e:
            self._saving = False
            if QMessageBox.question(self, "Could not save", f"{e.strerror or e}.\n\nSave it somewhere else?") \
                    == QMessageBox.Yes:
                return self.save_as()
            return False
        QTimer.singleShot(400, lambda: setattr(self, "_saving", False))
        if self.path not in self.watch.files():
            self.watch.addPath(self.path)
        self.ed.document().setModified(False)
        self.banner.hide()
        if not self.msg.text().startswith("Saved, but"):
            self.say("Saved")
        self.main.after_external_change([os.path.dirname(self.path)])
        return True

    def save_as(self) -> bool:
        p, _ = QFileDialog.getSaveFileName(self, "Save As", self.path)
        if not p:
            return False
        if self.watch.files():
            self.watch.removePaths(self.watch.files())
        self.path = p
        self.lang = syntax.language_for(p)
        return self.save()

    def closeEvent(self, e):
        if self.ok and self.ed.document().isModified():
            r = QMessageBox.question(self, "Unsaved changes", f"Save the changes to {os.path.basename(self.path)}?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if r == QMessageBox.Cancel or (r == QMessageBox.Save and not self.save()):
                e.ignore()
                return
        super().closeEvent(e)

    # -- view
    def update_status(self):
        c = self.ed.textCursor()
        sel = len(c.selectedText())
        self.status.setText(f"Ln {c.blockNumber() + 1}, Col {c.positionInBlock() + 1}"
                            + (f" ({sel} selected)" if sel else "")
                            + f"   ·   {self.ed.blockCount()} lines   ·   {syntax.NAMES.get(self.lang, 'Text')}"
                            + f"   ·   {self.encoding.upper().replace('-SIG', ' BOM')}   ·   "
                            + ("CRLF" if self.eol == "\r\n" else "LF")
                            + ("   ·   read only (no permission)" if getattr(self, "read_only", False) else ""))

    def goto_line(self, n: int):
        b = self.ed.document().findBlockByNumber(max(0, n - 1))
        c = self.ed.textCursor()
        c.setPosition(b.position())
        self.ed.setTextCursor(c)
        self.ed.centerCursor()
        self.ed.setFocus()

    def ask_line(self):
        n, ok = QInputDialog.getInt(self, "Go to Line", f"Line (1–{self.ed.blockCount()}):",
                                    self.ed.textCursor().blockNumber() + 1, 1, self.ed.blockCount())
        if ok:
            self.goto_line(n)

    def set_wrap(self, on: bool):
        self.ed.setLineWrapMode(QPlainTextEdit.WidgetWidth if on else QPlainTextEdit.NoWrap)

    def zoom(self, d: int):
        f = self.ed.font()
        f.setPointSizeF(10.5 if d == 0 else max(6.0, min(40.0, f.pointSizeF() + d)))
        self.ed.setFont(f)
        self.ed.setViewportMargins(self.ed.gutter_width(), 0, 0, 0)

    def set_preview(self, on: bool):
        self.preview.setVisible(on)
        if on:
            self._render_preview()
            self.split.setSizes([self.width() // 2, self.width() // 2])

    def _render_preview(self):
        v = self.preview.verticalScrollBar().value()
        self.preview.document().setDefaultStyleSheet(f"a {{ color: {theme.ACCENT}; }} code, pre {{ color: #fc6a5d; }}")
        if self.lang == "markdown":
            self.preview.setMarkdown(self.ed.toPlainText())
        else:
            self.preview.setHtml(self.ed.toPlainText())
        self.preview.verticalScrollBar().setValue(v)

    def format_json(self):
        try:
            data = json.loads(self.ed.toPlainText())
        except ValueError as e:
            self.say(f"Not valid JSON: {e}", 6000)
            return
        c = self.ed.textCursor()
        c.beginEditBlock()
        c.select(QTextCursor.Document)
        c.insertText(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        c.endEditBlock()
        self.say("Formatted")


# ============================================================================ CSV / TSV
class TableEditor(EditorWindow):
    kind_name = "Table"

    def __init__(self, main, path: str):
        super().__init__(main, path)
        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(f"QTableWidget {{ background: {theme.BG}; gridline-color: {theme.BORDER}; }}")
        self.body.addWidget(self.table, 1)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in cells (Enter: next)")
        self.find.setMaximumWidth(260)
        self.find.returnPressed.connect(self.find_next)
        self.tool("Save", "save", self.save, shortcut="Ctrl+S")
        self.b_header = self.tool("First Row Is Header", None, self.set_header, checkable=True)
        self.tool("Row", "plus", self.add_row, tip="Insert a row below (Ctrl+Enter)")
        self.tool("Column", "plus", self.add_col, tip="Insert a column to the right (Ctrl+Shift+Enter)")
        self.tool("Delete Rows", "x", self.del_rows, tip="Delete the selected rows (Ctrl+-)")
        self.tool("Delete Columns", "x", self.del_cols, tip="Delete the selected columns (Ctrl+Shift+-)")
        self.tool("Sort", "sort", self.sort_col, tip="Sort the rows by the current column (again: descending)")
        self.toolbar.addWidget(self.find)
        self.toolbar.addStretch(1)
        self.tool("Open With Default App", "open", self.open_default)
        self.shortcut("Ctrl+S", self.save)
        self.shortcut("Ctrl+Z", self.undo)
        self.shortcut("Ctrl+F", lambda: (self.find.setFocus(), self.find.selectAll()))
        self.shortcut("Ctrl+Return", self.add_row)
        self.shortcut("Ctrl+Shift+Return", self.add_col)
        self.shortcut("Ctrl+-", self.del_rows)
        self.shortcut("Ctrl+Shift+-", self.del_cols)
        self.shortcut("Ctrl+C", self.copy)
        self.shortcut("Ctrl+V", self.paste)
        self.shortcut("Delete", self.clear_cells)
        self.undo_stack: list = []
        self._sort_desc = False
        self.modified = False
        if not self.load():
            self.ok = False
            return
        self.table.itemChanged.connect(self._cell_changed)

    def load(self) -> bool:
        try:
            with open(self.path, "rb") as fh:
                raw = fh.read(MAX_TEXT + 1)
        except OSError as e:
            self.main.toast(f"Could not open: {e.strerror}", "error")
            return False
        if len(raw) > MAX_TEXT:
            self.main.toast("Too large for the built-in table editor", "info")
            return False
        text, self.encoding = decode(raw)
        self.eol = "\r\n" if "\r\n" in text[:100000] else "\n"
        sample = text[:50000]
        try:
            self.dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            has_header = csv.Sniffer().has_header(sample) if sample.strip() else False
        except csv.Error:
            self.dialect = csv.excel_tab if self.path.lower().endswith(".tsv") else csv.excel
            has_header = False
        rows = list(csv.reader(io.StringIO(text), self.dialect))
        self.header = None
        if has_header and rows:
            self.header = rows.pop(0)
        self.fill(rows)
        self.b_header.blockSignals(True)
        self.b_header.setChecked(self.header is not None)
        self.b_header.blockSignals(False)
        self.update_status()
        return True

    def rows(self) -> list[list[str]]:
        out = []
        for r in range(self.table.rowCount()):
            row = []
            for c in range(self.table.columnCount()):
                it = self.table.item(r, c)
                row.append(it.text() if it is not None else "")
            out.append(row)
        return out

    def fill(self, rows, header=None):
        header = self.header if header is None else header
        self.table.blockSignals(True)
        ncols = max([len(r) for r in rows] + [len(header or [])] + [1])
        self.table.clear()
        self.table.setRowCount(len(rows))
        self.table.setColumnCount(ncols)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                it = QTableWidgetItem(v)
                it.setData(Qt.UserRole, v)       # the value before an edit, for undo
                self.table.setItem(r, c, it)
        if header:
            self.table.setHorizontalHeaderLabels(list(header) + [""] * (ncols - len(header)))
        else:
            self.table.setHorizontalHeaderLabels([self._letters(i) for i in range(ncols)])
        self.table.resizeColumnsToContents()
        for c in range(ncols):
            self.table.setColumnWidth(c, min(320, max(60, self.table.columnWidth(c))))
        self.table.blockSignals(False)

    @staticmethod
    def _letters(i):
        s = ""
        i += 1
        while i:
            i, rem = divmod(i - 1, 26)
            s = chr(65 + rem) + s
        return s

    def snapshot(self):
        self.undo_stack.append(("all", self.rows(), list(self.header) if self.header else None))
        self.undo_stack = self.undo_stack[-60:]

    def _cell_changed(self, it):
        old = it.data(Qt.UserRole)
        if old == it.text():
            return
        self.undo_stack.append(("cell", it.row(), it.column(), old if old is not None else ""))
        self.table.blockSignals(True)
        it.setData(Qt.UserRole, it.text())       # (this would report a change again)
        self.table.blockSignals(False)
        self.set_modified()

    def set_modified(self, on=True):
        self.modified = on
        self.update_title(on)
        self.update_status()

    def update_status(self):
        d = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}.get(self.dialect.delimiter,
                                                                         repr(self.dialect.delimiter))
        self.status.setText(f"{self.table.rowCount()} rows × {self.table.columnCount()} columns   ·   "
                            f"separated by {d}   ·   {self.encoding.upper()}")

    def undo(self):
        if not self.undo_stack:
            self.say("Nothing to undo")
            return
        e = self.undo_stack.pop()
        self.table.blockSignals(True)
        if e[0] == "cell":
            _, r, c, old = e
            if r < self.table.rowCount() and c < self.table.columnCount():
                it = self.table.item(r, c)
                if it is None:
                    it = QTableWidgetItem()
                    self.table.setItem(r, c, it)
                it.setText(old)
                it.setData(Qt.UserRole, old)
                self.table.setCurrentCell(r, c)
        else:
            _, rows, header = e
            self.header = header
            self.fill(rows, header or [])
        self.table.blockSignals(False)
        self.set_modified()

    def set_header(self, on: bool):
        self.snapshot()
        rows = self.rows()
        if on and self.header is None and rows:
            self.header = rows.pop(0)
        elif not on and self.header is not None:
            rows.insert(0, self.header)
            self.header = None
        self.fill(rows, self.header or [])
        self.set_modified()

    def add_row(self):
        self.snapshot()
        r = self.table.currentRow() + 1 if self.table.currentRow() >= 0 else self.table.rowCount()
        self.table.blockSignals(True)
        self.table.insertRow(r)
        self.table.blockSignals(False)
        self.table.setCurrentCell(r, max(0, self.table.currentColumn()))
        self.set_modified()

    def add_col(self):
        self.snapshot()
        c = self.table.currentColumn() + 1 if self.table.currentColumn() >= 0 else self.table.columnCount()
        rows = self.rows()
        for row in rows:
            row.insert(c, "")
        if self.header is not None:
            self.header.insert(c, "")
        self.fill(rows, self.header or [])
        self.table.setCurrentCell(max(0, self.table.currentRow()), c)
        self.set_modified()

    def del_rows(self):
        rs = sorted({ix.row() for ix in self.table.selectedIndexes()} or
                    ({self.table.currentRow()} if self.table.currentRow() >= 0 else set()), reverse=True)
        if not rs:
            return
        self.snapshot()
        self.table.blockSignals(True)
        for r in rs:
            self.table.removeRow(r)
        self.table.blockSignals(False)
        self.set_modified()

    def del_cols(self):
        cs = sorted({ix.column() for ix in self.table.selectedIndexes()} or
                    ({self.table.currentColumn()} if self.table.currentColumn() >= 0 else set()), reverse=True)
        if not cs or len(cs) >= self.table.columnCount():
            return
        self.snapshot()
        rows = self.rows()
        for row in rows:
            for c in cs:
                del row[c]
        if self.header is not None:
            for c in cs:
                if c < len(self.header):
                    del self.header[c]
        self.fill(rows, self.header or [])
        self.set_modified()

    def sort_col(self):
        c = max(0, self.table.currentColumn())
        self.snapshot()
        rows = self.rows()

        def key(row):
            v = row[c] if c < len(row) else ""
            try:
                return (0, float(v.replace(",", ".")), "")
            except ValueError:
                return (1, 0.0, v.lower())
        rows.sort(key=key, reverse=self._sort_desc)
        self._sort_desc = not self._sort_desc
        self.fill(rows, self.header or [])
        self.set_modified()

    def find_next(self):
        q = self.find.text().lower()
        if not q:
            return
        nr, nc = self.table.rowCount(), self.table.columnCount()
        start = max(0, self.table.currentRow()) * nc + max(0, self.table.currentColumn()) + 1
        for k in range(nr * nc):
            i = (start + k) % (nr * nc)
            r, c = divmod(i, nc)
            it = self.table.item(r, c)
            if it is not None and q in it.text().lower():
                self.table.setCurrentCell(r, c)
                self.table.scrollToItem(it)
                return
        self.say("Not found")

    def copy(self):
        ixs = self.table.selectedIndexes()
        if not ixs:
            return
        rs = sorted({i.row() for i in ixs})
        cs = sorted({i.column() for i in ixs})
        lines = []
        for r in rs:
            lines.append("\t".join((self.table.item(r, c).text() if self.table.item(r, c) else "") for c in cs))
        QGuiApplication.clipboard().setText("\n".join(lines))

    def paste(self):
        text = QGuiApplication.clipboard().text()
        if not text:
            return
        self.snapshot()
        r0, c0 = max(0, self.table.currentRow()), max(0, self.table.currentColumn())
        self.table.blockSignals(True)
        for i, line in enumerate(text.rstrip("\n").split("\n")):
            for j, v in enumerate(line.split("\t")):
                r, c = r0 + i, c0 + j
                if r >= self.table.rowCount():
                    self.table.insertRow(r)
                if c >= self.table.columnCount():
                    self.table.insertColumn(c)
                it = QTableWidgetItem(v)
                it.setData(Qt.UserRole, v)
                self.table.setItem(r, c, it)
        self.table.blockSignals(False)
        self.set_modified()

    def clear_cells(self):
        if self.table.state() == QTableWidget.EditingState:
            return
        ixs = self.table.selectedIndexes()
        if not ixs:
            return
        self.snapshot()
        self.table.blockSignals(True)
        for ix in ixs:
            it = self.table.item(ix.row(), ix.column())
            if it is not None:
                it.setText("")
                it.setData(Qt.UserRole, "")
        self.table.blockSignals(False)
        self.set_modified()

    def save(self) -> bool:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=self.dialect.delimiter, quotechar=self.dialect.quotechar or '"',
                       lineterminator=self.eol, quoting=csv.QUOTE_MINIMAL)
        rows = self.rows()
        while rows and not any(rows[-1]):
            rows.pop()
        if self.header is not None:
            w.writerow(self.header)
        w.writerows(rows)
        try:
            write_atomic(self.path, buf.getvalue().encode(self.encoding if self.encoding != "latin-1" else "utf-8"))
        except OSError as e:
            QMessageBox.warning(self, "Could not save", str(e.strerror or e))
            return False
        self.set_modified(False)
        self.say("Saved")
        self.main.after_external_change([os.path.dirname(self.path)])
        return True

    def closeEvent(self, e):
        if self.ok and self.modified:
            r = QMessageBox.question(self, "Unsaved changes", f"Save the changes to {os.path.basename(self.path)}?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if r == QMessageBox.Cancel or (r == QMessageBox.Save and not self.save()):
                e.ignore()
                return
        super().closeEvent(e)


# ============================================================================ images
class ImageView(QGraphicsView):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.SmoothTransformation)
        self.scene().addItem(self.item)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        self.setStyleSheet("QGraphicsView { background: #0e0e10; border: none; }")
        self.fit_mode = True

    def wheelEvent(self, e):
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.fit_mode = False
        self.scale(f, f)
        self.owner.update_status()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit_mode:
            self.fit()

    def fit(self):
        self.fit_mode = True
        r = self.item.sceneBoundingRect()
        if r.width() and r.height():
            self.setSceneRect(r)
            self.fitInView(r, Qt.KeepAspectRatio)
            if self.transform().m11() > 1:
                self.resetTransform()       # never blow small images up when fitting
        self.owner.update_status()

    def zoom_level(self) -> float:
        t = self.transform()
        return (t.m11() ** 2 + t.m12() ** 2) ** 0.5


class ImageViewer(EditorWindow):
    kind_name = "Image"

    def __init__(self, main, path: str):
        super().__init__(main, path)
        self.view = ImageView(self)
        self.body.addWidget(self.view, 1)
        self.movie = None
        self.rotation = 0
        self.flip_h = False
        self.flip_v = False
        self.image = QImage()
        self.converted = False
        self.tool("", "left", lambda: self.step(-1), tip="Previous image (←)")
        self.tool("", "right", lambda: self.step(1), tip="Next image (→)")
        self.tool("Fit", None, self.view.fit, tip="Fit to window (0)")
        self.tool("100%", None, self.actual, tip="Actual size (1)")
        self.tool("Rotate", "rotate", lambda: self.rotate(90), tip="Rotate right (R, Shift+R left)")
        self.tool("Flip", None, lambda: self.flip(True), tip="Flip horizontally (H, V vertically)")
        self.b_save = self.tool("Save", "save", self.save, tip="Save the rotated/flipped image (Ctrl+S)")
        self.tool("Copy", "copy", self.copy, tip="Copy the image (Ctrl+C)")
        self.tool("Discard", "pile", self.discard, tip="Put on the discard pile and show the next (Del)")
        self.toolbar.addStretch(1)
        self.tool("Open With Default App", "open", self.open_default)
        for keys, fn in (("Left", lambda: self.step(-1)), ("Right", lambda: self.step(1)),
                         ("Backspace", lambda: self.step(-1)), ("Space", lambda: self.step(1)),
                         ("Home", lambda: self.step(-10 ** 6)), ("End", lambda: self.step(10 ** 6)),
                         ("0", self.view.fit), ("F", self.view.fit), ("1", self.actual),
                         ("+", lambda: self.zoom(1.25)), ("=", lambda: self.zoom(1.25)), ("-", lambda: self.zoom(0.8)),
                         ("R", lambda: self.rotate(90)), ("Shift+R", lambda: self.rotate(-90)),
                         ("H", lambda: self.flip(True)), ("V", lambda: self.flip(False)),
                         ("Ctrl+S", self.save), ("Ctrl+C", self.copy), ("Delete", self.discard),
                         ("F11", self.toggle_full), ("Escape", self.escape)):
            self.shortcut(keys, fn)
        if not self.load(path):
            self.ok = False

    def load(self, path: str) -> bool:
        self._stop_movie()
        self.path = path
        self.rotation, self.flip_h, self.flip_v = 0, False, False
        self.converted = False
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        if reader.supportsAnimation() and reader.imageCount() > 1:
            self.movie = QMovie(path)
            self.movie.frameChanged.connect(lambda _: self.view.item.setPixmap(self.movie.currentPixmap()))
            self.movie.start()
            self.image = self.movie.currentImage()
        else:
            self.image = reader.read()
        if self.image.isNull():
            png = thumbs.image(path, 4096)       # WebP, HEIC, RAW … through a converter (view only)
            if png:
                self.image = QImage(png)
                self.converted = True
        if self.image.isNull():
            self.main.toast(f"Can't show {os.path.basename(path)}", "error")
            return False
        if self.movie is None:
            self.view.item.setPixmap(QPixmap.fromImage(self.image))
        self.view.resetTransform()
        self.view.item.setTransform(QTransform())
        QTimer.singleShot(0, self.view.fit)
        self.view.fit()
        self.update_title()
        self.b_save.setEnabled(False)
        self.update_status()
        return True

    def _stop_movie(self):
        if self.movie is not None:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None

    def step(self, d: int):
        if self.b_save.isEnabled() and QMessageBox.question(
                self, "Unsaved rotation", "Save the rotated image first?") == QMessageBox.Yes:
            self.save()
        files = siblings(self.path, "Images")
        i = files.index(self.path)
        j = max(0, min(len(files) - 1, i + d))
        if j != i:
            self.load(files[j])

    def actual(self):
        self.view.fit_mode = False
        self.view.resetTransform()
        self._apply_transform()

    def zoom(self, f):
        self.view.fit_mode = False
        self.view.scale(f, f)
        self.update_status()

    def _transform(self) -> QTransform:
        t = QTransform()
        t.rotate(self.rotation)
        t.scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
        return t

    def _apply_transform(self):
        it = self.view.item
        r = it.boundingRect()
        t = QTransform()
        t.translate(r.width() / 2, r.height() / 2)
        t.rotate(self.rotation)
        t.scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
        t.translate(-r.width() / 2, -r.height() / 2)
        it.setTransform(t)
        if self.view.fit_mode:
            self.view.fit()
        else:
            self.view.setSceneRect(it.sceneBoundingRect())
        changed = self.rotation % 360 != 0 or self.flip_h or self.flip_v
        self.b_save.setEnabled(changed and self.movie is None and not self.converted)
        self.update_status()

    def rotate(self, deg):
        self.rotation = (self.rotation + deg) % 360
        self._apply_transform()

    def flip(self, horizontal: bool):
        if horizontal:
            self.flip_h = not self.flip_h
        else:
            self.flip_v = not self.flip_v
        self._apply_transform()

    def save(self):
        if not self.b_save.isEnabled():
            return
        img = self.image.transformed(self._transform(), Qt.SmoothTransformation)
        ext = fmt.ext(self.path)
        fmt_name = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "bmp": "BMP", "webp": "WEBP", "tif": "TIFF",
                    "tiff": "TIFF"}.get(ext)
        if fmt_name is None:
            self.say("Saving this format isn't supported")
            return
        tmp = self.path + ".atlas-tmp"
        if not img.save(tmp, fmt_name, 95):
            self.say("Could not save")
            return
        try:
            os.replace(tmp, self.path)
        except OSError as e:
            self.say(f"Could not save: {e.strerror}")
            return
        self.image = img
        self.view.item.setPixmap(QPixmap.fromImage(img))
        self.rotation, self.flip_h, self.flip_v = 0, False, False
        self._apply_transform()
        self.say("Saved")
        self.main.after_external_change([os.path.dirname(self.path)])

    def copy(self):
        QGuiApplication.clipboard().setImage(self.image.transformed(self._transform()))
        self.say("Image copied")

    def discard(self):
        p = self.path
        files = siblings(p, "Images")
        self.main.add_to_pile([p])
        rest = [f for f in files if f != p]
        if rest:
            i = files.index(p)
            self.load(rest[min(i, len(rest) - 1)])
        else:
            self.close()

    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def escape(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.close()

    def update_status(self):
        if self.image.isNull():
            return
        files = siblings(self.path, "Images")
        try:
            size = fmt.size(os.path.getsize(self.path))
        except OSError:
            size = "?"
        z = self.view.zoom_level() * 100
        self.status.setText(f"{self.image.width()} × {self.image.height()}   ·   {size}   ·   {z:.0f}%   ·   "
                            f"{files.index(self.path) + 1} of {len(files)}"
                            + ("   ·   rotated/flipped – Ctrl+S saves" if self.b_save.isEnabled() else "")
                            + ("   ·   view only (converted)" if self.converted else ""))

    def closeEvent(self, e):
        if self.ok and self.b_save.isEnabled():
            r = QMessageBox.question(self, "Unsaved rotation", "Save the rotated image?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if r == QMessageBox.Cancel:
                e.ignore()
                return
            if r == QMessageBox.Save:
                self.save()
        self._stop_movie()
        super().closeEvent(e)


# ============================================================================ audio / video
class MediaPlayer(EditorWindow):
    kind_name = "Player"

    def __init__(self, main, path: str):
        super().__init__(main, path)
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
        except ImportError:
            main.toast("Qt Multimedia is missing – can't play here", "error")
            self.ok = False
            return
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget()
        self.video.setStyleSheet("background: #000;")
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setStyleSheet("background: #0e0e10;")
        self.player.setVideoOutput(self.video)
        self.body.addWidget(self.video, 1)
        self.body.addWidget(self.cover, 1)
        self.pos = QSlider(Qt.Horizontal)
        self.pos.sliderMoved.connect(self.player.setPosition)
        self.time = label("0:00 / 0:00", "Muted")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setMaximumWidth(110)
        self.vol.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        self.vol.setValue(int(main.settings.value("player/volume", 80)))
        self.b_play = self.tool("", "pause", self.toggle, tip="Play / pause (Space)")
        self.tool("", "left", lambda: self.step(-1), tip="Previous file (P)")
        self.tool("", "right", lambda: self.step(1), tip="Next file (N)")
        self.toolbar.addWidget(self.pos, 1)
        self.toolbar.addWidget(self.time)
        vic = QLabel()
        vic.setPixmap(icons.pixmap("volume", theme.TEXT2, 16))
        self.toolbar.addWidget(vic)
        self.toolbar.addWidget(self.vol)
        self.speed = 1.0
        self.player.positionChanged.connect(self._pos)
        self.player.durationChanged.connect(lambda d: self.pos.setRange(0, d))
        self.player.playbackStateChanged.connect(lambda _: self._icon())
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(lambda _e, s: self.say(s or "Can't play this file", 8000))
        for keys, fn in (("Space", self.toggle), ("K", self.toggle), ("Left", lambda: self.seek(-5000)),
                         ("Right", lambda: self.seek(5000)), ("Shift+Left", lambda: self.seek(-30000)),
                         ("Shift+Right", lambda: self.seek(30000)), ("J", lambda: self.seek(-10000)),
                         ("L", lambda: self.seek(10000)), ("Up", lambda: self.vol.setValue(self.vol.value() + 5)),
                         ("Down", lambda: self.vol.setValue(self.vol.value() - 5)), ("M", self.mute),
                         ("N", lambda: self.step(1)), ("P", lambda: self.step(-1)),
                         ("]", lambda: self.set_speed(0.25)), ("[", lambda: self.set_speed(-0.25)),
                         ("F", self.toggle_full), ("F11", self.toggle_full), ("Escape", self.escape),
                         ("Home", lambda: self.player.setPosition(0))):
            self.shortcut(keys, fn)
        self.load(path)

    def load(self, path):
        self.path = path
        is_video = fmt.category(os.path.basename(path)) == "Videos"
        self.video.setVisible(is_video)
        self.cover.setVisible(not is_video)
        if not is_video:
            png = thumbs.audio_cover(path)
            pm = QPixmap(png) if png else icons.pixmap("music", theme.TEXT3, 160)
            self.cover.setPixmap(pm.scaled(QSize(520, 520), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                 if png else pm)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.setPlaybackRate(self.speed)
        self.player.play()
        self.update_title()
        info = {}
        try:
            info = thumbs.media_info(path)
        except Exception:  # noqa: BLE001 - facts are optional
            pass
        from .quickviews import media_line
        tags = " · ".join(v for v in (info.get("title"), info.get("artist"), info.get("album")) if v)
        self.status.setText("   ·   ".join(x for x in (tags, media_line(info), os.path.basename(path)) if x))

    def _pos(self, ms):
        if not self.pos.isSliderDown():
            self.pos.setValue(ms)
        from .quickviews import duration
        self.time.setText(f"{duration(ms / 1000) or '0:00'} / {duration(self.player.duration() / 1000) or '0:00'}"
                          + (f"  ·  {self.speed:g}×" if self.speed != 1 else ""))

    def _icon(self):
        from PySide6.QtMultimedia import QMediaPlayer
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        self.b_play.setIcon(icons.icon("pause" if playing else "play", theme.TEXT2, 16))

    def _status(self, st):
        from PySide6.QtMultimedia import QMediaPlayer
        if st == QMediaPlayer.EndOfMedia:
            files = siblings(self.path, fmt.category(os.path.basename(self.path)))
            if files.index(self.path) < len(files) - 1 and fmt.category(os.path.basename(self.path)) == "Music":
                self.step(1)            # albums play through

    def toggle(self):
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def seek(self, ms):
        self.player.setPosition(max(0, min(self.player.duration(), self.player.position() + ms)))

    def mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.say("Muted" if self.audio.isMuted() else "Sound on", 1500)

    def set_speed(self, d):
        self.speed = max(0.25, min(3.0, self.speed + d))
        self.player.setPlaybackRate(self.speed)
        self.say(f"Speed {self.speed:g}×", 1500)

    def step(self, d):
        files = siblings(self.path, fmt.category(os.path.basename(self.path)))
        i = files.index(self.path)
        j = max(0, min(len(files) - 1, i + d))
        if j != i:
            self.load(files[j])

    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def escape(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.close()

    def closeEvent(self, e):
        if self.ok:
            self.main.settings.setValue("player/volume", self.vol.value())
            self.player.stop()
        super().closeEvent(e)
