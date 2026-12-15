"""A file name field: the name on the left, the extension (with its dot) in grey at the right end. Clicking the
extension opens a menu of file types – the same kind as the file (or the types a Save dialog offers), "No extension",
and all common types. Typing an extension into the name ("notes.md") moves it over to the grey part when the field
is committed. Used for Save As in the picker and for renaming / naming new files in the lists."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLineEdit, QMenu, QToolButton

from ..core import fmt
from . import theme


def split(name: str, known: set[str] = frozenset()) -> tuple[str, str]:
    """"report.tar.gz" → ("report", ".tar.gz"). An extension is a known one or a short suffix of letters/digits
    with at least one letter, so "Dr. Smith" and "v1.2" stay whole."""
    e = fmt.ext(name)
    plausible = len(e) <= 5 and e.isalnum() and any(c.isalpha() for c in e)
    if e and (e in fmt.EXT2CAT or "." in e or e in known or plausible) and len(name) > len(e) + 1:
        return name[:-len(e) - 1], name[-len(e) - 1:]
    return name, ""


class NameEdit(QFrame):
    returnPressed = Signal()
    textChanged = Signal(str)
    cancelled = Signal()        # Esc
    finished = Signal()         # focus went elsewhere (not into the type menu)

    def __init__(self, parent=None, is_dir: bool = False, compact: bool = False):
        super().__init__(parent)
        self.setObjectName("NameEdit")
        self.is_dir = is_dir
        self.filters: list[tuple[str, list[str]]] = []      # Save dialogs: (name, [".pdf", …])
        self.filterChosen = None                              # callback(index) when a filter's type is picked
        self._ext = ""
        self.stem = QLineEdit()
        self.stem.setObjectName("NameStem")
        self.stem.installEventFilter(self)
        self.stem.returnPressed.connect(self._return)
        self.stem.textChanged.connect(lambda _: self.textChanged.emit(self.text()))
        self.ext_btn = QToolButton()
        self.ext_btn.setFocusPolicy(Qt.NoFocus)
        self.ext_btn.setCursor(Qt.PointingHandCursor)
        self.ext_btn.setToolTip("File type")
        self.ext_btn.clicked.connect(self._show_menu)
        pad = "1px 4px" if compact else "4px 8px"
        self.setStyleSheet(
            f"QFrame#NameEdit {{ background: {theme.CARD}; border: 1px solid {theme.ACCENT}; border-radius: 6px; }}"
            f"QLineEdit#NameStem {{ background: transparent; border: none; padding: {pad}; }}"
            f"QToolButton {{ color: {theme.TEXT2}; background: transparent; border: none; padding: 0 6px; }}"
            f"QToolButton:hover {{ color: {theme.TEXT}; background: {theme.HOVER}; border-radius: 4px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 2, 0)
        lay.setSpacing(0)
        lay.addWidget(self.stem, 1)
        lay.addWidget(self.ext_btn)
        self.setFocusProxy(self.stem)
        self._update_btn()

    # ------------------------------------------------------------ QLineEdit-like API
    def text(self) -> str:
        """The full name; an extension typed into the name part wins over the grey one."""
        if self.is_dir:
            return self.stem.text()
        stem, typed = split(self.stem.text(), self._filter_exts())
        return stem + (typed or self._ext)

    def setText(self, name: str):
        if self.is_dir:
            stem, self._ext = name, ""
        else:
            stem, self._ext = split(name, self._filter_exts())
        self.stem.setText(stem)
        self._update_btn()

    def clear(self):
        self.stem.clear()

    def setPlaceholderText(self, t: str):
        self.stem.setPlaceholderText(t)

    def ext(self) -> str:
        return self._ext

    def set_ext(self, ext: str):
        self._ext = ext
        self._update_btn()
        self.textChanged.emit(self.text())

    def select_stem(self):
        self.stem.setFocus()
        self.stem.selectAll()

    # ------------------------------------------------------------ internals
    def _filter_exts(self) -> set[str]:
        return {e.lstrip(".").lower() for _n, exts in self.filters for e in exts}

    def _absorb_typed_ext(self):
        """"notes.md" typed into the name: ".md" becomes the extension."""
        if self.is_dir:
            return
        stem, ext = split(self.stem.text(), self._filter_exts())
        if ext:
            self.stem.setText(stem)
            self._ext = ext
            self._update_btn()

    def _update_btn(self):
        self.ext_btn.setVisible(not self.is_dir)
        self.ext_btn.setText((self._ext or "no extension") + "  ▾")

    def _return(self):
        self._absorb_typed_ext()
        self.returnPressed.emit()

    def eventFilter(self, obj, e):
        if obj is self.stem:
            if e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
                self.cancelled.emit()
                return True
            if e.type() == QEvent.FocusOut and e.reason() != Qt.PopupFocusReason:
                QTimer.singleShot(0, self._check_left)
        return False

    def _check_left(self):
        w = QApplication.focusWidget()
        if w is None or not self.isAncestorOf(w):
            self._absorb_typed_ext()
            self.finished.emit()

    def _show_menu(self):
        self._absorb_typed_ext()
        m = QMenu(self)
        cur = self._ext.lower()

        def add(menu, ext, text=None):
            a = menu.addAction(text or ext)
            a.setCheckable(True)
            a.setChecked(ext.lower() == cur)
            a.triggered.connect(lambda _=False, x=ext: self._pick(x))
            return a

        if self.filters:
            for i, (fname, exts) in enumerate(self.filters):
                for ext in exts:
                    a = add(m, ext, f"{ext}   {fname}")
                    a.triggered.connect(lambda _=False, i=i: self.filterChosen and self.filterChosen(i))
        else:
            cat = fmt.category("x" + cur) if cur else None
            for e in (fmt.CATEGORIES.get(cat, "").split() if cat else []):
                add(m, "." + e)
        add(m, "", "No extension")
        m.addSeparator()
        allm = m.addMenu("All types")
        for cat, exts in fmt.CATEGORIES.items():
            sub = allm.addMenu(cat)
            for e in exts.split():
                add(sub, "." + e)
        m.exec(self.ext_btn.mapToGlobal(self.ext_btn.rect().bottomLeft()))
        self.stem.setFocus()

    def _pick(self, ext: str):
        self.set_ext(ext)
