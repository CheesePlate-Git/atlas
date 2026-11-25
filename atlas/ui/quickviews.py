"""Content for Quick Look: turns files into something the preview can show (rendered Markdown, a table for
CSV, pretty JSON, notebook cells, torrent contents, font samples, a hex dump …)."""
from __future__ import annotations

import csv
import html
import json
import os

from ..core import fmt

MD_EXT = {"md", "markdown", "mdown", "mkd"}
HTML_EXT = {"html", "htm", "xhtml"}
TABLE_EXT = {"csv", "tsv"}
FONT_EXT = {"ttf", "otf", "woff", "woff2", "ttc"}


def read_text(path: str, limit: int = 2_000_000) -> str | None:
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit)
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def table_rows(path: str, max_rows: int = 2000) -> tuple[list[list[str]], bool]:
    """Rows of a CSV/TSV file (delimiter sniffed), and whether there are more than shown."""
    text = read_text(path, 4_000_000)
    if text is None:
        return [], False
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if path.lower().endswith(".tsv") else csv.excel
    rows = []
    for i, row in enumerate(csv.reader(text.splitlines(), dialect)):
        if i >= max_rows:
            return rows, True
        rows.append(row)
    return rows, False


def pretty_json(path: str) -> str | None:
    text = read_text(path, 5_000_000)
    if text is None:
        return None
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text


def notebook_markdown(path: str) -> str | None:
    """A Jupyter notebook as Markdown: text cells as they are, code cells in code blocks, text outputs below."""
    try:
        with open(path, encoding="utf-8") as fh:
            nb = json.load(fh)
    except (OSError, ValueError):
        return None
    lang = (nb.get("metadata", {}).get("language_info", {}) or {}).get("name", "")
    out = []
    for cell in nb.get("cells", [])[:300]:
        src = "".join(cell.get("source", []))
        if cell.get("cell_type") == "markdown":
            out.append(src)
        elif cell.get("cell_type") == "code":
            out.append(f"```{lang}\n{src}\n```")
            for o in cell.get("outputs", [])[:3]:
                t = "".join(o.get("text", []) or o.get("data", {}).get("text/plain", []))
                if t.strip():
                    out.append("```\n" + t[:3000].rstrip() + "\n```")
    return "\n\n".join(out)


# ------------------------------------------------------------ torrents
def _bdecode(data: bytes, i: int = 0):
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c == b"l":
        i += 1
        out = []
        while data[i:i + 1] != b"e":
            v, i = _bdecode(data, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i += 1
        out = {}
        while data[i:i + 1] != b"e":
            k, i = _bdecode(data, i)
            v, i = _bdecode(data, i)
            out[k] = v
        return out, i + 1
    j = data.index(b":", i)
    n = int(data[i:j])
    return data[j + 1:j + 1 + n], j + 1 + n


def torrent_summary(path: str) -> str | None:
    try:
        with open(path, "rb") as fh:
            meta, _ = _bdecode(fh.read(20_000_000))
    except (OSError, ValueError, IndexError):
        return None
    if not isinstance(meta, dict) or not isinstance(meta.get(b"info"), dict):
        return None
    dec = lambda b: b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b)  # noqa: E731
    info = meta[b"info"]
    name = dec(info.get(b"name", b"?"))
    if b"files" in info:
        files = [("/".join(dec(p) for p in f.get(b"path", [])), int(f.get(b"length", 0))) for f in info[b"files"]]
    else:
        files = [(name, int(info.get(b"length", 0)))]
    total = sum(s for _, s in files)
    lines = [name, f"{fmt.num(len(files))} file{'s' if len(files) != 1 else ''} · {fmt.size(total)}"]
    if meta.get(b"announce"):
        lines.append("Tracker: " + dec(meta[b"announce"]))
    if meta.get(b"comment"):
        lines.append("Comment: " + dec(meta[b"comment"]))
    lines.append("")
    for p, s in sorted(files, key=lambda f: -f[1])[:400]:
        lines.append(f"{fmt.size(s):>10}   {p}")
    if len(files) > 400:
        lines.append(f"   … and {fmt.num(len(files) - 400)} more")
    return "\n".join(lines)


# ------------------------------------------------------------ binary
def hex_dump(path: str, n: int = 2048) -> str | None:
    try:
        with open(path, "rb") as fh:
            data = fh.read(n)
    except OSError:
        return None
    lines = []
    for off in range(0, len(data), 16):
        chunk = data[off:off + 16]
        hx = " ".join(f"{b:02x}" for b in chunk)
        asc = "".join(chr(b) if 32 <= b < 127 else "·" for b in chunk)
        lines.append(f"{off:08x}  {hx:<47}  {asc}")
    return "\n".join(lines)


# ------------------------------------------------------------ fonts
SAMPLE = "The quick brown fox jumps over the lazy dog"


def font_html(family: str, style: str, text_color: str, muted: str) -> str:
    fam = html.escape(family)
    rows = [f'<p style="color:{muted}; font-size:12px; margin:0 0 14px 0;">{fam}'
            f'{" · " + html.escape(style) if style else ""}</p>']
    for px in (64, 40, 26, 18, 13):
        txt = "Aa Bb Cc 123" if px == 64 else SAMPLE
        rows.append(f'<p style="font-family:\'{fam}\'; font-size:{px}px; color:{text_color}; margin:0 0 10px 0;">'
                    f'{html.escape(txt)}</p>')
    rows.append(f'<p style="font-family:\'{fam}\'; font-size:20px; color:{text_color}; margin-top:18px;">'
                f'ABCDEFGHIJKLMNOPQRSTUVWXYZ<br>abcdefghijklmnopqrstuvwxyz<br>0123456789 äöü ß € &amp; ? ! @ ( )</p>')
    return "".join(rows)


# ------------------------------------------------------------ media facts
def duration(sec: float | None) -> str:
    if not sec:
        return ""
    sec = int(sec)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def media_line(info: dict) -> str:
    """"1920×1080 · h264 · 3:42" for videos, "FLAC · 44.1 kHz · 1:02:33" for audio."""
    bits = []
    if info.get("width"):
        bits.append(f"{info['width']}×{info['height']}")
        if info.get("vcodec"):
            bits.append(info["vcodec"])
    elif info.get("acodec"):
        bits.append(info["acodec"].upper())
        if info.get("rate"):
            bits.append(f"{int(info['rate']) / 1000:g} kHz")
    if info.get("bitrate") and not info.get("width"):
        bits.append(f"{info['bitrate'] // 1000} kbit/s")
    if info.get("duration"):
        bits.append(duration(info["duration"]))
    return " · ".join(bits)


def tags_html(info: dict, text_color: str, muted: str) -> str:
    title = info.get("title")
    rest = [info.get(k) for k in ("artist", "album", "date", "genre") if info.get(k)]
    if not title and not rest:
        return ""
    out = ""
    if title:
        out += f'<div style="font-size:17px; font-weight:600; color:{text_color};">{html.escape(title)}</div>'
    if rest:
        out += f'<div style="font-size:13px; color:{muted};">{html.escape(" · ".join(rest))}</div>'
    return out


def epub_html(info: dict, text_color: str, muted: str) -> str:
    out = []
    if info.get("title"):
        out.append(f'<h2 style="color:{text_color}; margin-bottom:2px;">{html.escape(info["title"])}</h2>')
    if info.get("author"):
        out.append(f'<p style="color:{muted}; margin-top:0;">{html.escape(info["author"])}</p>')
    paras = [p.strip() for p in (info.get("text") or "").splitlines() if p.strip()]
    for para in paras[:80]:
        out.append(f'<p style="color:{text_color}; line-height:140%;">{html.escape(para)}</p>')
    return "".join(out)


def image_size_text(w: int, h: int) -> str:
    mp = w * h / 1_000_000
    return f"{w}×{h}" + (f" ({mp:.1f} MP)" if mp >= 1 else "")
