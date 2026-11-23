"""Colors, fonts and the global Qt stylesheet."""
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

BG = "#161618"
SIDEBAR = "#1d1d20"
PANEL = "#1f1f22"
CARD = "#27272b"
CARD2 = "#2e2e33"
HOVER = "#34343a"
BORDER = "#2c2c31"
BORDER2 = "#3a3a41"
TEXT = "#ececf1"
TEXT2 = "#a1a1aa"
TEXT3 = "#6e6e78"
ACCENT = "#0a84ff"
ACCENT_HOVER = "#2a95ff"
DANGER = "#ff453a"
WARN = "#ff9f0a"
OK = "#30d158"
YELLOW = "#ffd60a"

FONT = "Adwaita Sans"
MONO = "Adwaita Mono"

# muted base colors for top-level treemap blocks (harmonious greens/teals/blues)
TREEMAP_BASES = ["#3f8f6a", "#3b7fa0", "#4f6db8", "#7a5fb0", "#3f9a94", "#6d8f3c",
                 "#a0703f", "#9b4f6b", "#4a8a55", "#5b7da8"]


def pick_font(families, fallback):
    available = set(QFontDatabase.families())
    for f in families:
        if f in available:
            return f
    return fallback


def setup(app):
    global FONT, MONO
    FONT = pick_font([FONT, "Inter", "Cantarell", "Noto Sans", "DejaVu Sans"], app.font().family())
    MONO = pick_font([MONO, "JetBrains Mono", "DejaVu Sans Mono", "Liberation Mono"], "monospace")
    app.setStyle("Fusion")
    f = QFont(FONT)
    f.setPixelSize(13)
    f.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(f)
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.Base, QColor(BG))
    pal.setColor(QPalette.AlternateBase, QColor("#1b1b1e"))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.Button, QColor(CARD))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ToolTipBase, QColor(CARD2))
    pal.setColor(QPalette.ToolTipText, QColor(TEXT))
    pal.setColor(QPalette.PlaceholderText, QColor(TEXT3))
    pal.setColor(QPalette.Link, QColor(ACCENT))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(TEXT3))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(TEXT3))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(TEXT3))
    app.setPalette(pal)
    import os
    from ..core.paths import data_dir
    check = os.path.join(data_dir(), "check.svg")
    with open(check, "w") as fh:
        fh.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" '
                 'fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    app.setStyleSheet(stylesheet().replace("CHECK_SVG", check))


def stylesheet() -> str:
    return f"""
* {{ outline: none; }}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; font-family: "{FONT}"; font-size: 13px; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: {CARD2}; color: {TEXT}; border: 1px solid {BORDER2}; border-radius: 6px; padding: 5px 8px; }}

#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
#Inspector {{ background: {PANEL}; border-left: 1px solid {BORDER}; }}
#Inspector QScrollArea, #Inspector #InspectorBody {{ background: {PANEL}; }}
#TopBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
#StatusBar {{ background: {SIDEBAR}; border-top: 1px solid {BORDER}; }}

#SectionLabel {{ color: {TEXT3}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }}
#Title {{ font-size: 21px; font-weight: 700; }}
#Subtitle {{ color: {TEXT2}; font-size: 12px; }}
#Muted {{ color: {TEXT2}; }}
#Faint {{ color: {TEXT3}; font-size: 12px; }}
#StatLabel {{ color: {TEXT3}; font-size: 11px; }}
#StatValue {{ font-size: 13px; font-weight: 600; }}
#BigNumber {{ font-size: 30px; font-weight: 700; }}
#Kbd {{ background: {HOVER}; color: {TEXT2}; border-radius: 4px; padding: 1px 5px; font-size: 10px; font-weight: 600; }}
#Pill {{ background: {CARD2}; color: {TEXT2}; border-radius: 9px; padding: 2px 9px; font-size: 11px; }}
#Card {{ background: {CARD}; border-radius: 10px; }}
#Tile {{ background: {CARD}; border-radius: 9px; }}
#Code {{ background: #111113; border: 1px solid {BORDER}; border-radius: 7px; padding: 8px 10px; font-family: "{MONO}"; color: {TEXT}; }}
#Banner {{ background: rgba(255,159,10,0.10); border: 1px solid rgba(255,159,10,0.35); border-radius: 9px; }}
#BannerOk {{ background: rgba(48,209,88,0.10); border: 1px solid rgba(48,209,88,0.35); border-radius: 9px; }}

QPushButton {{
    background: {CARD2}; color: {TEXT}; border: 1px solid {BORDER2}; border-radius: 7px;
    padding: 5px 12px; min-height: 18px;
}}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: {BORDER2}; }}
QPushButton:disabled {{ color: {TEXT3}; background: {CARD}; border-color: {BORDER}; }}
QPushButton[variant="primary"] {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: white; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[variant="primary"]:disabled {{ background: #1d3d63; border-color: #1d3d63; color: #8aa9cc; }}
QPushButton[variant="danger"] {{ background: rgba(255,69,58,0.14); border: 1px solid rgba(255,69,58,0.45); color: #ff8a82; }}
QPushButton[variant="danger"]:hover {{ background: rgba(255,69,58,0.24); }}
QPushButton[variant="ghost"] {{ background: transparent; border: none; padding: 4px 6px; }}
QPushButton[variant="ghost"]:hover {{ background: {CARD2}; }}
QPushButton[variant="ghost"]:checked {{ background: {CARD2}; }}
QPushButton[variant="crumb"] {{ background: transparent; border: none; padding: 1px 3px; color: {TEXT2}; font-size: 12px; }}
QPushButton[variant="crumb"]:hover {{ color: {TEXT}; background: {CARD2}; }}
QPushButton[variant="crumbLast"] {{ background: transparent; border: none; padding: 1px 3px; color: {TEXT}; font-weight: 600; font-size: 12px; }}
QPushButton[variant="segment"] {{ background: transparent; border: none; border-radius: 6px; padding: 4px 12px; color: {TEXT2}; }}
QPushButton[variant="segment"]:checked {{ background: {HOVER}; color: {TEXT}; }}
QPushButton[variant="chip"] {{ background: rgba(255,179,64,0.10); border: 1px solid rgba(255,179,64,0.32); border-radius: 11px;
    padding: 2px 11px; color: #ffd08a; font-size: 12px; }}
QPushButton[variant="chip"]:hover {{ background: rgba(255,179,64,0.22); border-color: rgba(255,179,64,0.6); color: #fff1dc; }}
QPushButton[variant="search"] {{ background: {CARD}; border: 1px solid {BORDER2}; border-radius: 8px; color: {TEXT3}; text-align: left; padding: 5px 10px; }}
QPushButton[variant="search"]:hover {{ border-color: {TEXT3}; }}
QPushButton[variant="action"] {{ background: {CARD2}; border: 1px solid {BORDER2}; border-radius: 7px; padding: 0px; min-height: 30px; }}
QPushButton[variant="action"]:hover {{ background: {HOVER}; }}
QPushButton[variant="actionPrimary"] {{ background: {ACCENT}; border: 1px solid {ACCENT}; border-radius: 7px; padding: 0px; min-height: 30px; }}
QPushButton[variant="actionPrimary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[variant="actionDanger"] {{ background: rgba(255,69,58,0.12); border: 1px solid rgba(255,69,58,0.35); border-radius: 7px; padding: 0px; min-height: 30px; }}
QPushButton[variant="actionDanger"]:hover {{ background: rgba(255,69,58,0.22); }}
QPushButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QComboBox, QSpinBox {{
    background: {CARD}; border: 1px solid {BORDER2}; border-radius: 7px; padding: 5px 9px;
    selection-background-color: {ACCENT}; color: {TEXT};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QLineEdit#Filter {{ background: transparent; border: 1px solid transparent; padding: 3px 6px; }}
QLineEdit#Filter:focus {{ background: {CARD}; border: 1px solid {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {CARD2}; border: 1px solid {BORDER2}; selection-background-color: {ACCENT}; padding: 4px; outline: none; }}

QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator:unchecked {{ border: 1px solid {TEXT3}; border-radius: 4px; background: {CARD}; }}
QCheckBox::indicator:checked {{ border: 1px solid {ACCENT}; border-radius: 4px; background: {ACCENT}; image: url(CHECK_SVG); }}
QRadioButton::indicator:unchecked {{ width: 14px; height: 14px; border: 1px solid {TEXT3}; border-radius: 8px; background: {CARD}; }}
QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {ACCENT}; border-radius: 8px; background: white; }}

QTableView, QTreeView, QListView {{
    background: transparent; border: none; alternate-background-color: rgba(255,255,255,0.022);
    selection-background-color: {ACCENT}; selection-color: white; gridline-color: transparent;
}}
QTableView::item, QTreeView::item {{ padding: 0 6px; border: none; }}
QTableView::item:selected, QTreeView::item:selected {{ background: {ACCENT}; color: white; }}
QTableView::item:selected:!active, QTreeView::item:selected:!active {{ background: #1f4c7d; color: white; }}
QTreeView::branch {{ background: transparent; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: transparent; color: {TEXT2}; border: none; border-bottom: 1px solid {BORDER};
    border-right: 1px solid {BORDER}; padding: 5px 8px; font-size: 12px; font-weight: 600;
}}
QHeaderView::section:last {{ border-right: none; }}
QHeaderView::down-arrow, QHeaderView::up-arrow {{ width: 9px; height: 9px; subcontrol-position: center right; right: 6px; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.14); border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,0.26); }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: rgba(255,255,255,0.14); border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:horizontal {{ width: 1px; }}

QProgressBar {{ background: {CARD2}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}

QMenu {{ background: {CARD2}; border: 1px solid {BORDER2}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 6px 22px 6px 10px; border-radius: 5px; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::separator {{ height: 1px; background: {BORDER2}; margin: 4px 6px; }}
QMenu::icon {{ padding-left: 6px; }}

QMessageBox {{ background: {PANEL}; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""
