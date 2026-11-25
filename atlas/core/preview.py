"""Cheap content previews: text snippets for (probably) text files."""
from __future__ import annotations

from . import fmt

TEXT_EXT = set(fmt.CATEGORIES["Code"].split()) | {
    "txt", "md", "csv", "log", "ini", "cfg", "conf", "toml", "yaml", "yml", "json", "xml", "html", "htm",
    "tex", "rst", "srt", "gpx", "desktop", "service", "env", "gitignore", "lua", "vim", "properties", "sql",
    "tsv", "vtt", "ass", "nfo", "diff", "patch", "org", "adoc", "bib", "jsonl", "ndjson", "lock", "cmake", "mk",
    "nix", "zig", "dart", "r", "pl", "vue", "svelte", "ps1", "bat", "markdown", "rss", "svg", "editorconfig",
}
MAX_BYTES = 6000


def is_text_candidate(name: str, size: int) -> bool:
    if size > 50_000_000:
        return False
    e = fmt.ext(name)
    return e in TEXT_EXT or e == ""


def text_snippet(path: str, max_lines: int = 60) -> str | None:
    """First lines of a text file, or None if it looks binary / unreadable."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_BYTES)
    except OSError:
        return None
    if not data or b"\x00" in data[:2048]:
        return None
    text = data.decode("utf-8", errors="replace")
    if text.count("�") > len(text) // 20 + 2:
        return None
    lines = text.replace("\t", "    ").splitlines()[:max_lines]
    return "\n".join(lines)
