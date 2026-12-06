"""Search inside files (ripgrep, else grep): the command line and the parsing of its output."""
from __future__ import annotations

import shutil

MAX_HITS = 300


def command(pattern: str, root: str) -> list[str] | None:
    """Fixed-string, smart-case search below root. Output lines are "path\\0line:text"."""
    rg = shutil.which("rg")
    if rg:
        return [rg, "--null", "--line-number", "--no-heading", "--color", "never", "--smart-case", "--fixed-strings",
                "--max-count", "5", "--max-columns", "240", "--max-columns-preview", "--max-filesize", "8M",
                "--hidden", "--glob", "!.git", "--one-file-system", "--", pattern, root]
    grep = shutil.which("grep")
    if grep:
        icase = [] if any(c.isupper() for c in pattern) else ["-i"]
        return [grep, "-rnIZF", *icase, "-m", "5", "--exclude-dir=.git", "--exclude-dir=proc",
                "--exclude-dir=sys", "--", pattern, root]
    return None


def parse_line(raw: bytes) -> tuple[str, int, str] | None:
    """b"path\\0line:text" → (path, line, text)."""
    path, sep, rest = raw.partition(b"\0")
    if not sep:
        return None
    num, sep, text = rest.partition(b":")
    if not sep or not num.isdigit():
        return None
    return (path.decode("utf-8", "surrogateescape"), int(num),
            text.decode("utf-8", "replace").strip()[:240])
