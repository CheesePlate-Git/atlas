"""Settings overlay (Ctrl+,): switches for previews and layout, default file manager."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QFrame, QGraphicsOpacityEffect, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import integration
from . import theme
from .widgets import button, hbox, label, vbox


class Switch(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(42, 24)

    def sizeHint(self):
        return QSize(42, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(QColor(theme.ACCENT) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(theme.ACCENT if on else theme.BORDER2))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.right() - d - 3 if on else r.left() + 3
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


class SettingRow(QWidget):
    def __init__(self, title, desc, control):
        super().__init__()
        t = QLabel(title)
        t.setStyleSheet("font-weight: 600;")
        d = label(desc, "Muted", wrap=True)
        lay = hbox(vbox(t, d, spacing=2), 16, control, margins=(0, 6, 0, 6))
        lay.setAlignment(control, Qt.AlignVCenter)
        self.setLayout(lay)


class SettingsView(QWidget):
    changed = Signal(str, bool)

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.hide()
        self._prev_focus = None
        self.frame = QFrame(self)
        self.frame.setObjectName("st")
        self.frame.setStyleSheet(f"QFrame#st {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER2}; "
                                 f"border-radius: 12px; }}")
        s = main.settings
        self.switches = {}
        rows = [
            ("content_preview", "Content preview", "Show a quick look at what's inside files: text snippets and image "
             "thumbnails right in the treemap tiles and in the details panel.", True),
            ("show_hidden", "Show hidden files", "Include files and folders starting with a dot.", True),
            ("hidden_last", "Hidden files at the bottom", "Collect the dot files and folders below everything "
             "else in the list, whatever it's sorted by.", False),
            ("treemap", "Show treemap", "The disk map above the file list in Overview.", True),
            ("inspector", "Details panel", "The panel on the right with stats, preview and actions.", True),
            ("restore_tabs", "Reopen tabs", "Start with the tabs that were open last time.", True),
        ]
        title = label("Settings", "Title")
        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(4)
        lay.addWidget(title)
        lay.addWidget(label("↑↓ move   Space toggle   Esc close", "Faint"))
        lay.addSpacing(8)
        lay.addWidget(label("VIEW", "SectionLabel"))
        self.defaults = {key: default for key, _t, _d, default in rows}
        self.rows = {}
        for key, t, d, default in rows:
            sw = Switch()
            sw.setChecked(s.value(key, default, type=bool))
            sw.toggled.connect(lambda on, k=key: self.changed.emit(k, on))
            self.switches[key] = sw
            row = SettingRow(t, d, sw)
            if key == "hidden_last":
                row.layout().setContentsMargins(22, 0, 0, 6)   # a sub-option of "Show hidden files"
            self.rows[key] = row
            lay.addWidget(row)
        lay.addSpacing(10)
        lay.addWidget(label("SYSTEM", "SectionLabel"))
        self.fm_status = label("", "Muted", wrap=True)
        self.fm_btn = QPushButton()
        self.fm_btn.setCursor(Qt.PointingHandCursor)
        self.fm_btn.setFixedWidth(170)
        self.fm_btn.clicked.connect(self._toggle_default)
        lay.addWidget(SettingRow("Default file manager",
                                 "Open folders, “Show in folder” from browsers and other apps, and Super+Shift+F with Atlas.",
                                 self.fm_btn))
        lay.addWidget(self.fm_status)
        self.pk_btn = QPushButton()
        self.pk_btn.setCursor(Qt.PointingHandCursor)
        self.pk_btn.setFixedWidth(170)
        self.pk_btn.clicked.connect(self._toggle_picker)
        lay.addWidget(SettingRow("File picker for other apps",
                                 "“Open File”, “Save As” and “Select Folder” in other apps (Claude, browsers, "
                                 "Electron and Flatpak apps …) show a small Atlas window.", self.pk_btn))
        lay.addStretch(1)
        self.controls = list(self.switches.values()) + [self.fm_btn, self.pk_btn]

    def open(self):
        from PySide6.QtWidgets import QApplication
        self._prev_focus = QApplication.focusWidget()
        self.sync()
        self._update_fm()
        self._update_picker()
        self.setGeometry(self.main.rect())
        w = min(600, self.width() - 80)
        h = min(660, self.height() - 100)
        self.frame.setGeometry((self.width() - w) // 2, 60, w, h)
        self.show()
        self.raise_()
        self.controls[0].setFocus()

    def sync(self):
        """Show the saved values (they can also change from the keyboard or the command palette)."""
        s = self.main.settings
        for k, sw in self.switches.items():
            sw.blockSignals(True)
            sw.setChecked(s.value(k, self.defaults[k], type=bool))
            sw.blockSignals(False)
        sub = self.rows["hidden_last"]
        on = self.switches["show_hidden"].isChecked()
        sub.setEnabled(on)
        if on:
            sub.setGraphicsEffect(None)
        else:
            fade = QGraphicsOpacityEffect(sub)
            fade.setOpacity(0.4)
            sub.setGraphicsEffect(fade)

    def _update_picker(self):
        on = integration.picker_enabled()
        self.pk_btn.setText("Use standard picker" if on else "Use Atlas")
        self.pk_btn.setProperty("variant", None if on else "primary")
        self.pk_btn.style().unpolish(self.pk_btn)
        self.pk_btn.style().polish(self.pk_btn)

    def _toggle_picker(self):
        try:
            if integration.picker_enabled():
                integration.disable_picker()
                self.main.toast("Other apps use their standard file picker again", "info")
            else:
                integration.enable_picker()
                self.main.toast("Other apps now pick files and folders with Atlas", "ok")
        except OSError as e:
            self.main.toast(f"Couldn't change the file picker: {e.strerror or e}", "error")
        self._update_picker()

    def _update_fm(self):
        if integration.is_default():
            self.fm_btn.setText("Restore previous")
            self.fm_btn.setProperty("variant", None)
            self.fm_status.setText("✓ Atlas is your default file manager.")
        else:
            cur = integration.current_default() or "none"
            self.fm_btn.setText("Make Atlas default")
            self.fm_btn.setProperty("variant", "primary")
            self.fm_status.setText(f"Currently folders open with: {cur}")
        self.fm_btn.style().unpolish(self.fm_btn)
        self.fm_btn.style().polish(self.fm_btn)

    def _toggle_default(self):
        s = self.main.settings
        if integration.is_default():
            integration.restore_default(s.value("previous_file_manager", "org.kde.dolphin.desktop"))
            self.main.toast("Folders open with your previous file manager again", "info")
        else:
            prev = integration.current_default()
            if prev and prev != integration.DESKTOP_ID:
                s.setValue("previous_file_manager", prev)
            integration.make_default()
            self.main.toast("Atlas is now your default file manager", "ok")
        self._update_fm()

    def close(self):
        self.hide()
        if self._prev_focus is not None:
            try:
                self._prev_focus.setFocus()
            except RuntimeError:
                pass
        return True

    def _step(self, idx, d):
        for i in range(1, len(self.controls) + 1):
            c = self.controls[(idx + d * i) % len(self.controls)]
            if c.isEnabled():
                c.setFocus()
                return

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 120))

    def mousePressEvent(self, e):
        if not self.frame.geometry().contains(e.position().toPoint()):
            self.close()

    def keyPressEvent(self, e):
        k = e.key()
        t = e.text()
        focus = self.focusWidget()
        idx = self.controls.index(focus) if focus in self.controls else 0
        if k == Qt.Key_Escape or (k == Qt.Key_Comma and e.modifiers() & Qt.ControlModifier):
            self.close()
        elif k in (Qt.Key_Down, Qt.Key_Tab) or t == "j":
            self._step(idx, 1)
        elif k in (Qt.Key_Up, Qt.Key_Backtab) or t == "k":
            self._step(idx, -1)
        elif k in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.controls[idx].click()
        else:
            super().keyPressEvent(e)
