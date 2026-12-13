"""A small content preview for one file: the picture (images; first page of PDFs and office documents, a video
frame, album cover, e-book cover – through core.thumbs) or the first lines of a text file. Used by the details
panel, the file picker and the Ctrl+K palette."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..core import devices, fmt, preview, thumbs
from . import theme
from .widgets import label, run_task

MAX_IMAGE = 40_000_000      # bigger images are only shown through the (cached) thumbnail


class PreviewBox(QWidget):
    def __init__(self, width: int = 262, lines: int = 16):
        super().__init__()
        self.w = width
        self._for: str | None = None        # the path being shown; late background results for others are dropped
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setStyleSheet(f"background: {theme.CARD}; border-radius: 10px; padding: 6px;")
        self.caption = label("", "Faint")
        self.caption.setAlignment(Qt.AlignCenter)
        self.text = QLabel()
        self.text.setObjectName("Code")
        self.text.setTextFormat(Qt.PlainText)
        self.text.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.text.setFixedHeight(12 * lines - 2)
        self.text.setStyleSheet("font-size: 10px;")
        self.lines = lines
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        for w in (self.image, self.caption, self.text):
            lay.addWidget(w)
        self.clear()

    def clear(self):
        self._for = None
        for w in (self.image, self.caption, self.text):
            w.hide()

    def show_file(self, path: str, name: str, size: int):
        self.clear()
        self._for = path
        cat = fmt.category(name)
        wants = size < MAX_IMAGE if cat == "Images" else preview.is_text_candidate(name, size)
        if wants and devices.on_network(path):
            # read it in the background first: on a network drive that's a download
            run_task(lambda progress=None, cancel=None: devices.warm(path, MAX_IMAGE),
                     on_done=lambda _: self._for == path and self._content(path, name, size, cat))
        elif wants:
            self._content(path, name, size, cat)
        if thumbs.supported(name):
            def work(progress=None, cancel=None):
                png = thumbs.thumbnail(path, 520)
                pages = thumbs.pdf_page_count(path) if png and fmt.ext(name) == "pdf" else 0
                return path, png, pages
            run_task(work, on_done=self._thumb_done)

    def _content(self, path, name, size, cat):
        if cat != "Images":
            t = preview.text_snippet(path, max_lines=self.lines)
            if t:
                self.text.setText("\n".join(l[:60] for l in t.splitlines()))
                self.text.show()
            return
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid() and sz.width() > 0:
            sz.scale(self.w * 2, 180 * 2, Qt.KeepAspectRatio)
            reader.setScaledSize(sz)
            img = reader.read()
            if not img.isNull():
                self._set_pixmap(QPixmap.fromImage(img))

    def _thumb_done(self, res):
        path, png, pages = res
        if not png or self._for != path:
            return
        pm = QPixmap(png)
        if pm.isNull():
            return
        self._set_pixmap(pm.scaled(self.w * 2, 200 * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if pages:
            self.caption.setText(f"Page 1 of {pages}" if pages > 1 else "1 page")
            self.caption.show()

    def _set_pixmap(self, pm: QPixmap):
        pm.setDevicePixelRatio(2)
        self.image.setPixmap(pm)
        self.image.show()
