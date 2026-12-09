"""Right-hand inspector panel showing details and actions for the focused item."""
from __future__ import annotations

import os
import pwd
import stat

from PySide6.QtCore import Qt
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (QSizePolicy, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from ..core import codegraph, devices, fmt, preview, thumbs
from ..core.model import Node
from . import icons, theme
from .models import display_name
from .widgets import ActionButton, ClickRow, Tile, hbox, label, run_task, vbox



def access_owner(path: str, denied: bool) -> tuple[str, str]:
    """("Read & write (drwxr-xr-x)", "hauke") for the details panel."""
    try:
        st = os.lstat(path)
    except OSError:
        st = None
    if denied:
        access = "No access"
    elif os.access(path, os.W_OK):
        access = "Read & write"
    elif os.access(path, os.R_OK):
        access = "Read only"
    else:
        access = "Limited"
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name if st else "—"
    except KeyError:
        owner = str(st.st_uid)
    return access + (f" ({stat.filemode(st.st_mode)})" if st else ""), owner

class ChildRow(ClickRow):
    def __init__(self, node: Node, on_click):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(9)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("folder_fill" if node.is_dir else "file_fill",
                                  icons.FOLDER_BLUE if node.is_dir else fmt.CAT_COLOR.get(fmt.category(node.name)), 18))
        name = QLabel(node.name)
        name.setStyleSheet("font-weight: 500;")
        kind = label(fmt.kind_label(node.name, node.is_dir), "Faint")
        col = vbox(name, kind, spacing=0)
        size = label(fmt.size(node.size), "Muted")
        for w in (ic, name, kind, size):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(ic)
        lay.addLayout(col, 1)
        lay.addWidget(size)
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.clicked.connect(lambda: on_click(node))


class LinkRow(ClickRow):
    """A file the inspected file is linked to in the code graph."""

    def __init__(self, path: str, count: int, relations: str, on_click):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(9)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("file_fill", fmt.CAT_COLOR.get(fmt.category(path)), 18))
        name = QLabel(os.path.basename(path))
        name.setStyleSheet("font-weight: 500;")
        rel = label(relations, "Faint")
        n = label(str(count), "Muted")
        for w in (ic, name, rel, n):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(ic)
        lay.addLayout(vbox(name, rel, spacing=0), 1)
        lay.addWidget(n)
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        rel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(f"{fmt.home_short(path)}\n{count} links: {relations}")
        self.clicked.connect(lambda: on_click(path))


class Inspector(QFrame):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("Inspector")
        self.setFixedWidth(300)
        self.node: Node | None = None

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("InspectorBody")
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 14, 14, 16)
        lay.setSpacing(8)

        # header card
        card = QFrame()
        card.setObjectName("Card")
        self.h_icon = QLabel()
        self.h_name = QLabel()
        self.h_name.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.h_name.setWordWrap(True)
        self.h_path = label("", "Faint", sel=True)
        self.h_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.h_path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        card.setLayout(hbox(self.h_icon, vbox(self.h_name, self.h_path, spacing=2), spacing=10, margins=(12, 10, 12, 11)))
        card.layout().setAlignment(self.h_icon, Qt.AlignTop)
        lay.addWidget(card)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet(f"background: {theme.CARD}; border-radius: 10px; padding: 6px;")
        self.preview.hide()
        lay.addWidget(self.preview)
        self.text_preview = QLabel()
        self.text_preview.setObjectName("Code")
        self.text_preview.setTextFormat(Qt.PlainText)
        self.text_preview.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.text_preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.text_preview.setFixedHeight(190)
        self.text_preview.setStyleSheet("font-size: 10px;")
        self.text_preview.hide()
        lay.addWidget(self.text_preview)

        lay.addSpacing(4)
        lay.addWidget(label("KEY STATS", "SectionLabel"))
        self.t_alloc = Tile("Allocated")
        self.t_parent = Tile("% Parent")
        self.t_scan = Tile("% Scan")
        lay.addLayout(hbox(self.t_alloc, self.t_parent, self.t_scan, spacing=6))

        lay.addSpacing(6)
        lay.addWidget(label("METADATA", "SectionLabel"))
        self.meta = QGridLayout()
        self.meta.setHorizontalSpacing(10)
        self.meta.setVerticalSpacing(0)
        self.meta_rows = {}
        for i, key in enumerate(["Kind", "Logical Size", "Contents", "Parent", "Modified", "Last Used",
                                 "Access", "Owner"]):
            k = label(key, "Muted")
            v = label("—")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.setWordWrap(True)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            k.setMinimumWidth(92)
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet(f"background: {theme.BORDER};")
            self.meta.addWidget(k, i * 2, 0)
            self.meta.addWidget(v, i * 2, 1)
            self.meta.addWidget(line, i * 2 + 1, 0, 1, 2)
            self.meta.setRowMinimumHeight(i * 2, 30)
            self.meta_rows[key] = (k, v, line)
        lay.addLayout(self.meta)

        lay.addSpacing(6)
        lay.addWidget(label("ACTIONS", "SectionLabel"))
        m = self.main
        self.b_quick = ActionButton("Quick Look", "eye", "Space", "actionPrimary", m.quick_look)
        self.b_reveal = ActionButton("Show in Folder", "reveal", "E", on_click=m.reveal_selected)
        self.b_zoom = ActionButton("Zoom Into Folder", "zoom", "L", on_click=self._zoom)
        self.b_open = ActionButton("Open", "open", "Enter", on_click=m.open_selected)
        self.b_openwith = ActionButton("Open With …", "app", "Ctrl ↵", on_click=m.open_with_selected)
        self.b_copy = ActionButton("Copy Path", "link", "Y", on_click=m.copy_path)
        self.b_pile = ActionButton("Add to Discard Pile", "pile", "X", on_click=m.toggle_pile)
        for b in (self.b_quick, self.b_reveal, self.b_zoom):
            lay.addWidget(b)
        lay.addWidget(self.b_open)
        lay.addWidget(self.b_openwith)
        lay.addWidget(self.b_copy)
        lay.addWidget(self.b_pile)

        lay.addSpacing(6)
        self.children_lbl = label("LARGEST CHILDREN", "SectionLabel")
        lay.addWidget(self.children_lbl)
        self.children_box = QVBoxLayout()
        self.children_box.setSpacing(1)
        lay.addLayout(self.children_box)

        lay.addSpacing(6)
        self.links_lbl = label("CONNECTED FILES", "SectionLabel")
        self.links_lbl.setToolTip("Files linked to this one in the code graph (imports, calls …)")
        self.links_lbl.hide()
        lay.addWidget(self.links_lbl)
        self.links_box = QVBoxLayout()
        self.links_box.setSpacing(1)
        lay.addLayout(self.links_box)
        lay.addStretch(1)

        self.multi_note = label("", "Muted", wrap=True)

    # ------------------------------------------------------------ update
    def _zoom(self):
        n = self.node
        if n is None:
            return
        self.main.goto_node(n if n.is_dir else n.parent, select=None if n.is_dir else n)

    def set_node(self, node: Node | None, count: int = 1):
        self.node = node
        if node is None:
            self.h_name.setText("Nothing selected")
            self.h_path.setText("")
            return
        path = node.path()
        is_dir = node.is_dir
        cat = None if is_dir else fmt.category(node.name)
        self.h_icon.setPixmap(icons.pixmap("folder_fill" if is_dir else "file_fill",
                                           icons.FOLDER_BLUE if is_dir else fmt.CAT_COLOR.get(cat), 30))
        name = display_name(node)
        if count > 1:
            name = f"{name}  (+{count - 1} more)"
        fm = self.h_path.fontMetrics()
        self.h_name.setText(self.h_name.fontMetrics().elidedText(name, Qt.ElideMiddle, 400))
        self.h_name.setToolTip(name)
        short = fmt.home_short(path)
        self.h_path.setText(fm.elidedText(short, Qt.ElideMiddle, 205))
        self.h_path.setToolTip(path)

        tree = self.main.tree
        parent = node.parent
        self.t_alloc.set(fmt.size(node.size))
        self.t_parent.set(fmt.pct(node.size / parent.size) if parent is not None and parent.size else "—")
        self.t_scan.set(fmt.pct(node.size / tree.size) if tree is not None and tree.size and node.root() is tree else "—")

        mv = lambda k, v: self.meta_rows[k][1].setText(v)  # noqa: E731
        mv("Kind", fmt.kind_label(node.name, is_dir, node.is_link))
        mv("Logical Size", fmt.size(node.lsize))
        mv("Contents", f"{fmt.num(node.nfiles)} files, {fmt.num(node.ndirs)} folders" if is_dir else "—")
        mv("Parent", display_name(parent) if parent is not None else fmt.home_short(os.path.dirname(path)))
        mv("Modified", fmt.date(node.mtime))
        mv("Last Used", fmt.ago(node.last_used))
        inside = self.main.archive_of(path) is not None if hasattr(self.main, "archive_of") else False
        if devices.on_network(path):    # a stat there can wait for the server: look it up in the background
            mv("Access", "…")
            mv("Owner", "…")
            run_task(lambda progress=None, cancel=None: access_owner(path, node.denied),
                     on_done=lambda r: self.node is node and not inside and (mv("Access", r[0]), mv("Owner", r[1])))
        else:
            access, owner = access_owner(path, node.denied)
            mv("Access", access)
            mv("Owner", owner)
        self.meta.setRowMinimumHeight(4, 30 if is_dir else 0)
        self.meta_rows["Contents"][0].setVisible(is_dir)
        self.meta_rows["Contents"][1].setVisible(is_dir)
        self.meta_rows["Contents"][2].setVisible(is_dir)

        in_pile = self.main.pile.contains(path)
        self.b_pile.text_label.setText("Remove from Discard Pile" if in_pile else "Add to Discard Pile")
        self.b_zoom.setVisible(is_dir)
        if inside:
            mv("Access", "Read-only · inside archive")
            mv("Owner", "—")
        self.b_pile.setVisible(not inside)

        # content previews (can be switched off in Settings)
        self.preview.hide()
        self.text_preview.hide()
        self._thumb_for = None
        show = self.main.settings.value("content_preview", True, type=bool)
        wants = show and not is_dir and (node.lsize < 40_000_000 if cat == "Images"
                                         else preview.is_text_candidate(node.name, node.lsize))
        if wants and devices.on_network(path):
            # read it in the background first: on a network drive that's a download
            run_task(lambda progress=None, cancel=None: devices.warm(path, 40_000_000),
                     on_done=lambda _: self.node is node and self._content_preview(node, path, cat))
        elif wants:
            self._content_preview(node, path, cat)

        if show and not is_dir and thumbs.supported(node.name):
            self._thumb_for = path

            def work(progress=None, cancel=None, p=path):
                return p, thumbs.thumbnail(p, 520)
            run_task(work, on_done=self._thumb_done)

        # children
        while self.children_box.count():
            it = self.children_box.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        kids = [c for c in (node.children or []) if c.size > 0][:6]
        self.children_lbl.setVisible(bool(kids))
        for c in kids:
            self.children_box.addWidget(ChildRow(c, self._child_clicked))

        # files linked to this one in the code graph (if one was built)
        while self.links_box.count():
            it = self.links_box.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        g = None if is_dir or inside else codegraph.for_path(path)
        links = g.connected(path, 8) if g is not None else []
        self.links_lbl.setVisible(bool(links))
        for p, n in links:
            self.links_box.addWidget(LinkRow(p, n, g.relation_text(path, p), self.main.goto_path))

    def _content_preview(self, node, path, cat):
        if cat != "Images" and preview.is_text_candidate(node.name, node.lsize):
            t = preview.text_snippet(path, max_lines=16)
            if t:
                self.text_preview.setText("\n".join(l[:60] for l in t.splitlines()))
                self.text_preview.show()
        if cat == "Images" and node.lsize < 40_000_000:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            sz = reader.size()
            if sz.isValid() and sz.width() > 0:
                sz.scale(262 * 2, 180 * 2, Qt.KeepAspectRatio)
                reader.setScaledSize(sz)
                img = reader.read()
                if not img.isNull():
                    pm = QPixmap.fromImage(img)
                    pm.setDevicePixelRatio(2)
                    self.preview.setPixmap(pm)
                    self.preview.show()

    def _thumb_done(self, res):
        path, png = res
        if not png or getattr(self, "_thumb_for", None) != path:
            return
        pm = QPixmap(png)
        if pm.isNull():
            return
        pm = pm.scaled(262 * 2, 200 * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(2)
        self.preview.setPixmap(pm)
        self.preview.show()

    def _child_clicked(self, n: Node):
        if n.is_dir:
            self.main.goto_node(n)
        else:
            self.main.goto_node(n.parent, select=n)
