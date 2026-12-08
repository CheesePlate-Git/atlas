"""Search inside files (ripgrep, else grep): the command line and the parsing of its output."""
from __future__ import annotations

import shutil

MAX_HITS = 300


def command(pattern: str, root: str, files_only: bool = False) -> list[str] | None:
    """Fixed-string, smart-case search below root. Output lines are "path\\0line:text"; with files_only just
    "path\\0" per matching file."""
    rg = shutil.which("rg")
    if rg:
        what = ["--files-with-matches"] if files_only else [
            "--line-number", "--no-heading", "--max-count", "5", "--max-columns", "240", "--max-columns-preview"]
        return [rg, "--null", *what, "--color", "never", "--smart-case", "--fixed-strings", "--max-filesize", "8M",
                "--hidden", "--glob", "!.git", "--one-file-system", "--", pattern, root]
    grep = shutil.which("grep")
    if grep:
        icase = [] if any(c.isupper() for c in pattern) else ["-i"]
        what = ["-rlIZF"] if files_only else ["-rnIZF", "-m", "5"]
        return [grep, *what, *icase, "--exclude-dir=.git", "--exclude-dir=proc",
                "--exclude-dir=sys", "--", pattern, root]
    return None


def matching_files(cmd: list[str], limit: int, cancel=None) -> list[str]:
    """Run a files_only command; the first `limit` paths (stops early when cancel is set)."""
    import os
    import select
    import subprocess
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    out, buf = [], b""
    try:
        while len(out) < limit:
            if cancel is not None and cancel.is_set():
                return []
            if not select.select([p.stdout], [], [], 0.2)[0]:
                continue
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            *done, buf = (buf + chunk).split(b"\0")
            out += [os.fsdecode(x) for x in done if x]
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
    return out[:limit]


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
