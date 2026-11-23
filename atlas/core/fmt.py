"""Formatting helpers and file categories."""
from __future__ import annotations

import os
import time
from datetime import datetime

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def size(n: float | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1000 or unit == "PB":
            if unit == "B":
                return f"{int(n)} B"
            s = f"{n:.2f}" if abs(n) < 10 else f"{n:.1f}"
            return f"{s} {unit}"
        n /= 1000
    return "?"


def signed_size(d: int | None) -> str:
    """+2.10 GB / −300 MB / ±0 for a size change."""
    if d is None:
        return ""
    if d == 0:
        return "±0"
    return ("+" if d > 0 else "−") + size(abs(d))


def num(n: int) -> str:
    return f"{int(n):,}"


def pct(x: float) -> str:
    if x != x:  # NaN
        return "—"
    x *= 100
    if 0 < x < 0.1:
        return "<0.1%"
    return f"{x:.1f}%"


def date(ts: float | None) -> str:
    if not ts:
        return "—"
    d = datetime.fromtimestamp(ts)
    return f"{_MONTHS[d.month - 1]} {d.day}, {d.year} at {d:%H:%M}"


def short_date(ts: float | None) -> str:
    if not ts:
        return "—"
    d = datetime.fromtimestamp(ts)
    return f"{_MONTHS[d.month - 1]} {d.day}, {d.year}"


def ago(ts: float | None) -> str:
    if not ts:
        return "—"
    d = time.time() - ts
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        h = int(d // 3600)
        return f"{h} hour{'s' if h > 1 else ''} ago"
    days = int(d // 86400)
    if days == 1:
        return "yesterday"
    if days < 31:
        return f"{days} days ago"
    if days < 365:
        m = max(1, days // 30)
        return f"{m} month{'s' if m > 1 else ''} ago"
    y = days // 365
    return f"{y} year{'s' if y > 1 else ''} ago"


def home_short(path: str) -> str:
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


# ---------------------------------------------------------------- categories
CATEGORIES = {
    "Images": "jpg jpeg png gif webp bmp tif tiff heic heif svg raw cr2 cr3 nef arw dng psd xcf ico avif jxl",
    "Videos": "mp4 mkv mov avi webm wmv flv m4v mpg mpeg 3gp ts",
    "Music": "mp3 flac wav ogg oga m4a aac opus wma aiff alac mid midi",
    "Documents": "pdf doc docx odt rtf txt md tex epub mobi xls xlsx ods csv ppt pptx odp pages key numbers djvu",
    "Archives": "zip rar 7z tar gz bz2 xz zst tgz tbz2 txz lz4 iso img dmg cab",
    "Programs": "appimage deb rpm flatpakref exe msi apk jar run bin pkg snap",
    "Code": "py js mjs ts tsx jsx html htm css scss json yaml yml toml xml c cc cpp h hpp rs go java kt swift rb php lua sql ipynb sh fish zsh",
    "Fonts": "ttf otf woff woff2",
    "Torrents": "torrent",
}
OTHER = "Other"
EXT2CAT: dict[str, str] = {}
for _cat, _exts in CATEGORIES.items():
    for _e in _exts.split():
        EXT2CAT[_e.lower()] = _cat

CAT_SINGULAR = {
    "Images": "Image", "Videos": "Video", "Music": "Audio", "Documents": "Document",
    "Archives": "Archive", "Programs": "Program", "Code": "Code", "Fonts": "Font",
    "Torrents": "Torrent", OTHER: "File",
}

CAT_COLOR = {
    "Images": "#bf5af2", "Videos": "#ff6482", "Music": "#ff9f0a", "Documents": "#64d2ff",
    "Archives": "#ffd60a", "Programs": "#30d158", "Code": "#5e9cff", "Fonts": "#ac8e68",
    "Torrents": "#66d4cf", OTHER: "#8e8e93",
}

DOUBLE_EXT = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")


def ext(name: str) -> str:
    low = name.lower()
    for d in DOUBLE_EXT:
        if low.endswith(d):
            return d[1:]
    i = low.rfind(".")
    if i <= 0:
        return ""
    return low[i + 1:]


def category(name: str) -> str:
    e = ext(name)
    if e.startswith("tar."):
        return "Archives"
    return EXT2CAT.get(e, OTHER)


def kind_label(name: str, is_dir: bool, is_link: bool = False) -> str:
    if is_link:
        return "Symlink"
    if is_dir:
        return "Folder"
    cat = category(name)
    e = ext(name)
    base = CAT_SINGULAR.get(cat, "File")
    return f"{base} ({e.upper()})" if e else base
