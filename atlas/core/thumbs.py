"""Thumbnails and preview files, cached on disk: videos (ffmpegthumbnailer/ffmpeg), PDFs (pdftoppm), images Qt
can't read itself (WebP, TIFF, HEIC, AVIF … via vipsthumbnail/ImageMagick/ffmpeg), office documents (LibreOffice →
PDF), cover art of audio files and e-books."""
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


OFFICE_EXT = {"doc", "docx", "odt", "rtf", "xls", "xlsx", "ods", "ppt", "pptx", "odp", "odg", "pages", "key",
              "numbers", "wpd", "pub", "vsd", "vsdx", "fodt", "fods", "fodp"}
IMAGE_EXT = set(fmt.CATEGORIES["Images"].split()) | {
    "tga", "qoi", "exr", "hdr", "jp2", "jxr", "kra", "ora", "raf", "orf", "rw2", "pef", "srw", "dds", "pcx", "eps",
    "jfif", "pbm", "pgm", "ppm", "xpm", "icns", "tiff", "tif"}
_qt_formats: set[str] | None = None


def qt_can_read(name: str) -> bool:
    """Whether Qt's own image plugins read this format. That differs between systems: WebP and TIFF need
    qt6-imageformats, HEIC/AVIF need kimageformats built with libheif/libavif."""
    global _qt_formats
    if _qt_formats is None:
        try:
            from PySide6.QtGui import QImageReader
            _qt_formats = {bytes(f).decode().lower() for f in QImageReader.supportedImageFormats()}
        except ImportError:
            _qt_formats = set()
    e = fmt.ext(name)
    alias = {"jpg": "jpeg", "jfif": "jpeg", "tif": "tiff"}
    return e in _qt_formats or alias.get(e) in _qt_formats


def _tools(*names) -> list[str]:
    return [t for t in names if shutil.which(t)]


def office_supported() -> bool:
    return bool(_tools("soffice", "libreoffice")) and bool(shutil.which("pdftoppm"))


def supported(name: str) -> bool:
    cat = fmt.category(name)
    e = fmt.ext(name)
    if cat == "Videos":
        return bool(_tools("ffmpegthumbnailer", "ffmpeg"))
    if e == "pdf":
        return bool(shutil.which("pdftoppm"))
    if e in IMAGE_EXT and not qt_can_read(name):
        return bool(_tools("vipsthumbnail", "magick", "convert", "ffmpeg"))
    if e in OFFICE_EXT:
        return office_supported()
    if cat == "Music":
        return bool(shutil.which("ffmpeg"))
    return e == "epub"


def _key(path: str, extra: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}|{extra}".encode()).hexdigest()


def cached(path: str, size: int = 512) -> str | None:
    """The thumbnail if it was made before; never creates one (for painting code that mustn't wait)."""
    k = _key(path, str(size))
    out = os.path.join(cache_dir(), k + ".png") if k else None
    return out if out and os.path.exists(out) else None


def convert_image(path: str, out: str, size: int) -> bool:
    """Any image format → PNG of at most `size` px, with the first tool that works."""
    for t in _tools("vipsthumbnail", "magick", "convert", "ffmpeg"):
        if t == "vipsthumbnail":
            cmd = [t, path, "-s", f"{size}x{size}>", "-o", out]
        elif t in ("magick", "convert"):
            cmd = [t, path + "[0]", "-auto-orient", "-thumbnail", f"{size}x{size}>", out]
        else:
            cmd = [t, "-y", "-loglevel", "error", "-i", path, "-frames:v", "1", "-vf", f"scale='min({size},iw)':-2", out]
        try:
            subprocess.run(cmd, capture_output=True, timeout=40, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if os.path.exists(out) and os.path.getsize(out) > 0:
            return True
    return False


def image(path: str, size: int = 2048) -> str | None:
    """PNG of an image Qt can't read itself, cached."""
    k = _key(path, f"img{size}")
    if k is None:
        return None
    out = os.path.join(cache_dir(), k + ".png")
    return out if os.path.exists(out) or convert_image(path, out, size) else None


def office_pdf(path: str) -> str | None:
    """A PDF of an office document, cached. LibreOffice runs headless with its own profile, so a LibreOffice
    you have open doesn't get in the way."""
    exe = (_tools("soffice", "libreoffice") or [None])[0]
    k = _key(path, "pdf")
    if not exe or k is None:
        return None
    out = os.path.join(cache_dir(), k + ".pdf")
    if os.path.exists(out):
        return out
    import tempfile
    work = tempfile.mkdtemp(prefix="lo-", dir=cache_dir())
    profile = os.path.join(os.path.dirname(cache_dir()), "lo-profile")
    try:
        subprocess.run([exe, f"-env:UserInstallation=file://{profile}", "--headless", "--norestore",
                        "--convert-to", "pdf", "--outdir", work, path],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        made = [f for f in os.listdir(work) if f.endswith(".pdf")]
        if made:
            os.replace(os.path.join(work, made[0]), out)
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out if os.path.exists(out) and os.path.getsize(out) > 0 else None


COVER_NAMES = ("cover.jpg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "albumart.jpg")


def audio_cover(path: str, size: int = 600) -> str | None:
    """The cover picture embedded in an audio file, else cover.jpg / folder.jpg next to it."""
    k = _key(path, f"cover{size}")
    if k is None:
        return None
    out = os.path.join(cache_dir(), k + ".png")
    if not os.path.exists(out) and shutil.which("ffmpeg"):
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-an", "-frames:v", "1",
                            "-vf", f"scale='min({size},iw)':-2", out],
                           capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return out
    d = os.path.dirname(path)
    try:
        for f in os.listdir(d):
            if f.lower() in COVER_NAMES:
                return os.path.join(d, f)
    except OSError:
        pass
    return None


def media_info(path: str) -> dict:
    """Tags and stream facts via ffprobe: title, artist, album, duration, width, height, codecs."""
    if not shutil.which("ffprobe"):
        return {}
    import json
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                           capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    f = data.get("format", {})
    tags = {k.lower(): v for k, v in (f.get("tags") or {}).items()}
    out = {k: tags[k] for k in ("title", "artist", "album", "date", "genre") if tags.get(k)}
    try:
        out["duration"] = float(f.get("duration", 0))
    except (TypeError, ValueError):
        pass
    if f.get("bit_rate"):
        out["bitrate"] = int(f["bit_rate"])
    for st in data.get("streams", []):
        if st.get("codec_type") == "video" and "width" not in out and \
                not st.get("disposition", {}).get("attached_pic"):
            out.update(width=st.get("width"), height=st.get("height"), vcodec=st.get("codec_name"))
        elif st.get("codec_type") == "audio" and "acodec" not in out:
            out.update(acodec=st.get("codec_name"), rate=st.get("sample_rate"), channels=st.get("channels"))
    return out


def epub_info(path: str) -> dict:
    """Title, author, a text excerpt and the cover (as a cached file) of an EPUB."""
    import html as htmlmod
    import re
    import zipfile
    out: dict = {}
    try:
        z = zipfile.ZipFile(path)
        cont = z.read("META-INF/container.xml").decode("utf-8", "replace")
        opf_path = re.search(r'full-path="([^"]+)"', cont).group(1)
        opf = z.read(opf_path).decode("utf-8", "replace")
    except (OSError, KeyError, AttributeError, zipfile.BadZipFile):
        return out
    base = os.path.dirname(opf_path)

    def inner(p):
        return os.path.normpath(os.path.join(base, p)).replace(os.sep, "/")

    def tag(name):
        m = re.search(rf"<dc:{name}[^>]*>(.*?)</dc:{name}>", opf, re.S)
        return re.sub(r"\s+", " ", htmlmod.unescape(m.group(1))).strip() if m else ""

    if tag("title"):
        out["title"] = tag("title")
    if tag("creator"):
        out["author"] = tag("creator")
    items = {m.group(1): m.group(0) for m in re.finditer(r'<item\b[^>]*\bid="([^"]+)"[^>]*>', opf)}

    def href(t):
        m = re.search(r'href="([^"]+)"', t or "")
        return m.group(1) if m else None

    cover = None
    m = re.search(r'<meta[^>]*name="cover"[^>]*content="([^"]+)"', opf) or \
        re.search(r'<meta[^>]*content="([^"]+)"[^>]*name="cover"', opf)
    if m and m.group(1) in items:
        cover = href(items[m.group(1)])
    cover = cover or next((href(t) for t in items.values() if "cover-image" in t), None) or \
        next((href(t) for t in items.values() if "image/" in t and "cover" in t.lower()), None)
    if cover:
        dest = os.path.join(cache_dir(), f"{_key(path, 'epubcover')}{os.path.splitext(cover)[1] or '.img'}")
        try:
            if not os.path.exists(dest):
                with open(dest, "wb") as fh:
                    fh.write(z.read(inner(cover)))
            out["cover"] = dest
        except (OSError, KeyError):
            pass
    # the first chapter with real text in it
    for sid in re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf)[:10]:
        h = href(items.get(sid))
        if not h:
            continue
        try:
            doc = z.read(inner(h)).decode("utf-8", "replace")
        except KeyError:
            continue
        doc = re.sub(r"(?s)<(script|style|head)\b.*?</\1>", "", doc)
        doc = re.sub(r"(?i)</(p|div|h\d|li)\s*>|<br\s*/?>", "\n", doc)
        text = re.sub(r"\n\s*\n+", "\n\n", htmlmod.unescape(re.sub(r"<[^>]+>", "", doc))).strip()
        if len(text) > 400:
            out["text"] = text[:8000]
            break
    return out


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
    e = fmt.ext(name)
    if e in IMAGE_EXT and not qt_can_read(name):
        return out if convert_image(path, out, size) else None
    if fmt.category(name) == "Music":
        return audio_cover(path, size)
    if e == "epub":
        return epub_info(path).get("cover")
    if e in OFFICE_EXT:
        pdf = office_pdf(path)
        if not pdf:
            return None
        path, name = pdf, "document.pdf"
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
