"""Thumbnails for videos (ffmpegthumbnailer/ffmpeg) and PDFs (pdftoppm), cached on disk."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess

from . import fmt


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    d = os.path.join(base, "atlas-files", "thumbs")
    os.makedirs(d, exist_ok=True)
    return d


def supported(name: str) -> bool:
    cat = fmt.category(name)
    if cat == "Videos":
        return bool(shutil.which("ffmpegthumbnailer") or shutil.which("ffmpeg"))
    if fmt.ext(name) == "pdf":
        return bool(shutil.which("pdftoppm"))
    return False


def thumbnail(path: str, size: int = 512) -> str | None:
    """Path of a PNG thumbnail (created on first use), or None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}|{size}".encode()).hexdigest()
    out = os.path.join(cache_dir(), key + ".png")
    if os.path.exists(out):
        return out
    name = os.path.basename(path)
    try:
        if fmt.category(name) == "Videos":
            if shutil.which("ffmpegthumbnailer"):
                subprocess.run(["ffmpegthumbnailer", "-i", path, "-o", out, "-s", str(size), "-t", "15%", "-q", "8"],
                               capture_output=True, timeout=20)
            else:
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "3", "-i", path, "-frames:v", "1",
                                "-vf", f"scale={size}:-1", out], capture_output=True, timeout=20)
        elif fmt.ext(name) == "pdf":
            stem = out[:-4]
            subprocess.run(["pdftoppm", "-png", "-f", "1", "-l", "1", "-singlefile", "-scale-to", str(size), path, stem],
                           capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out if os.path.exists(out) and os.path.getsize(out) > 0 else None


def pdf_page_count(path: str) -> int:
    try:
        r = subprocess.run(["pdfinfo", path], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    for line in r.stdout.splitlines():
        if line.startswith("Pages:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return 0
    return 0


def pdf_page(path: str, page: int, width: int = 1100) -> str | None:
    """PNG of one PDF page (1-based), cached."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}|p{page}|{width}".encode()).hexdigest()
    out = os.path.join(cache_dir(), key + ".png")
    if not os.path.exists(out):
        try:
            subprocess.run(["pdftoppm", "-png", "-f", str(page), "-l", str(page), "-singlefile",
                            "-scale-to-x", str(width), "-scale-to-y", "-1", path, out[:-4]],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
    return out if os.path.exists(out) and os.path.getsize(out) > 0 else None
