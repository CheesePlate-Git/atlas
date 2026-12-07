"""Google Drive through rclone: add an account (Google sign-in in the browser), mount it as a folder, unmount, remove.

rclone keeps the sign-in token in its own config (~/.config/rclone/rclone.conf); Atlas never sees it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

INSTALL = "sudo pacman -S rclone"
NAME_RE = re.compile(r"^[\w.+@-][\w.+@ -]*(?<! )$")   # what rclone accepts as a remote name


def available() -> bool:
    return bool(shutil.which("rclone"))


def _need():
    if not available():
        raise OSError(f"Google Drive needs rclone. Install it once:  {INSTALL}")


def remotes() -> dict[str, str]:
    """{name: type} of the rclone remotes that exist."""
    _need()
    r = subprocess.run(["rclone", "listremotes", "--long"], capture_output=True, text=True, timeout=20,
                       stdin=subprocess.DEVNULL)
    out = {}
    for line in r.stdout.splitlines():
        name, _, kind = line.partition(":")
        if name:
            out[name] = kind.strip()
    return out


def add(name: str, cancel=None, client_id: str = "", client_secret: str = ""):
    """Create a Google Drive remote. rclone opens Google's sign-in in the browser and waits until you have
    allowed access there. A drive remote of that name that already exists is reused. Without your own
    client_id rclone uses its shared one, which Google throttles hard (and is retiring)."""
    if not NAME_RE.match(name):
        raise OSError("Use letters, digits, spaces and . _ - + @ for the name")
    kind = remotes().get(name)
    if kind == "drive":
        return
    if kind:
        raise OSError(f"rclone already has a remote “{name}” of type {kind} – pick another name")
    own = [f"client_id={client_id}", f"client_secret={client_secret}"] if client_id else []
    p = subprocess.Popen(["rclone", "config", "create", name, "drive", "scope=drive", *own],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    end = time.monotonic() + 600
    while p.poll() is None:
        if (cancel is not None and cancel.is_set()) or time.monotonic() > end:
            p.kill()
            p.wait()
            subprocess.run(["rclone", "config", "delete", name], capture_output=True, timeout=20)
            raise OSError("Sign-in cancelled" if cancel is not None and cancel.is_set() else "Sign-in timed out")
        time.sleep(0.2)
    log = p.stdout.read() if p.stdout else ""
    if p.returncode != 0 or remotes().get(name) != "drive":
        raise OSError(_last_error(log) or "Google sign-in failed")


def log_file(name: str) -> str:
    d = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "atlas-files")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"rclone-{re.sub(r'[^\w.-]', '_', name)}.log")


def mount(name: str, path: str):
    """Mount the remote at `path` (created if missing). rclone keeps running in the background."""
    _need()
    os.makedirs(path, exist_ok=True)
    log = log_file(name)
    start = os.path.getsize(log) if os.path.exists(log) else 0
    # folder listings stay cached (Drive reports changes by polling), so browsing doesn't wait for Google each time
    # no pipes: the daemon would keep them open, and waiting for its output would never end
    r = subprocess.run(["rclone", "mount", f"{name}:", path, "--vfs-cache-mode", "full", "--dir-cache-time", "1000h",
                        "--daemon", "--log-file", log, "--log-level", "NOTICE"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    if r.returncode != 0:
        try:
            with open(log, encoding="utf-8", errors="replace") as fh:
                fh.seek(start)
                tail = fh.read()
        except OSError:
            tail = ""
        raise OSError(_last_error(tail) or "rclone mount failed")


def remove(name: str):
    """Delete the remote (and with it rclone's sign-in for it). Files on Google Drive stay untouched."""
    _need()
    r = subprocess.run(["rclone", "config", "delete", name], capture_output=True, text=True, timeout=20,
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise OSError(r.stderr.strip() or "could not remove the rclone remote")


def _last_error(text: str) -> str:
    """The most telling line of rclone's output, without the timestamp and log level."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    bad = [ln for ln in lines if re.search(r"ERROR|CRITICAL|Fatal|failed|error", ln)] or lines
    return re.sub(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d (?:\w+\s*:\s*)?", "", bad[-1]) if bad else ""
