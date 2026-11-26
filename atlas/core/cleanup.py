"""Cleanup suggestions based on the scan tree and well-known locations."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field

from . import fmt
from .model import Cancelled, Node, scan
from .organizer import downloads_dir, xdg_dirs
from .paths import home

DAY = 86400


@dataclass
class Item:
    path: str
    size: int
    note: str = ""


@dataclass
class Suggestion:
    key: str
    title: str
    desc: str
    icon: str
    size: int = 0
    items: list = field(default_factory=list)
    action: str = "pile"          # delete | pile | command | goto
    action_label: str = "Add to discard pile"
    risk: str = "safe"            # safe | review
    command: str = ""
    goto: int = -1


def _size_of(path: str, tree: Node | None) -> int:
    if tree is not None:
        n = tree.find(path)
        if n is not None:
            return n.size
    if not os.path.isdir(path):
        return 0
    try:
        return scan(path).root.size
    except OSError:
        return 0


def _children_sizes(path: str, tree: Node | None) -> list[Item]:
    node = tree.find(path) if tree is not None else None
    if node is None and os.path.isdir(path):
        try:
            node = scan(path).root
            node.name = path
            node.parent = None
        except OSError:
            node = None
    if node is None or not node.children:
        return []
    base = path
    return [Item(os.path.join(base, c.name), c.size) for c in node.children if c.size > 0]


def analyze(tree: Node | None, dup_wasted: int | None = None, progress=None, cancel=None) -> list[Suggestion]:
    h = home()
    out: list[Suggestion] = []

    def step(msg):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if progress:
            progress(msg)

    # 1) Trash ------------------------------------------------------------
    step("Trash")
    trash = os.path.join(h, ".local/share/Trash")
    tsize = _size_of(trash, tree)
    if tsize > 0:
        files = _children_sizes(os.path.join(trash, "files"), tree)
        out.append(Suggestion(
            "trash", "The system trash", "Files other programs moved to the trash still take up disk space. "
            "Put them on the discard pile to delete them there.", "trash", tsize, files, "pile", "Add to pile",
            "review"))

    # 2) Cache -------------------------------------------------------------
    step("Application cache")
    cache = os.environ.get("XDG_CACHE_HOME", os.path.join(h, ".cache"))
    items = sorted(_children_sizes(cache, tree), key=lambda i: i.size, reverse=True)
    items = [i for i in items if i.size > 5_000_000]
    for i in items:
        nm = os.path.basename(i.path)
        i.note = {"thumbnails": "Thumbnails", "paru": "AUR-Builds (paru)", "yay": "AUR-Builds (yay)",
                  "pip": "Python packages", "mozilla": "Firefox", "google-chrome": "Chrome", "spotify": "Spotify",
                  "go-build": "Go build cache", "JetBrains": "JetBrains IDEs", "yarn": "Yarn",
                  "typescript": "TypeScript", "electron": "Electron"}.get(nm, "")
    csize = sum(i.size for i in items)
    if csize > 50_000_000:
        out.append(Suggestion(
            "cache", "Clear application caches", "Apps keep temporary data in ~/.cache. It is recreated "
            "when needed – deleting it is safe, apps may just start a bit slower once. "
            "Pick below which caches to delete.", "sparkles", csize, items, "delete",
            "Delete selected", "safe"))

    # 3) pacman cache --------------------------------------------------------
    step("Package cache")
    pkg = "/var/cache/pacman/pkg"
    if os.path.isdir(pkg):
        try:
            psize = 0
            count = 0
            with os.scandir(pkg) as it:
                for e in it:
                    try:
                        psize += e.stat(follow_symlinks=False).st_blocks * 512
                        count += 1
                    except OSError:
                        pass
        except OSError:
            psize = 0
        if psize > 500_000_000:
            cmd = "sudo paccache -rk1" if shutil.which("paccache") else "sudo pacman -Sc"
            out.append(Suggestion(
                "pacman", "Shrink the pacman package cache",
                f"pacman keeps old versions of every installed package ({fmt.num(count)} files). "
                "This command keeps only the latest version of each. Needs admin rights – "
                "copy the command and run it in a terminal.", "archive", int(psize * 0.6), [],
                "command", "Copy command", "safe", command=cmd))

    # 4) journal -------------------------------------------------------------
    step("System logs")
    jdir = "/var/log/journal"
    if os.path.isdir(jdir):
        jsize = 0
        for dp, _dn, fns in os.walk(jdir):
            for f in fns:
                try:
                    jsize += os.lstat(os.path.join(dp, f)).st_blocks * 512
                except OSError:
                    pass
        if jsize > 300_000_000:
            out.append(Suggestion(
                "journal", "Limit the system journal",
                "The systemd journal stores logs from all programs. This command deletes old entries "
                "until it is at most 200 MB.", "file", max(0, jsize - 200_000_000), [],
                "command", "Copy command", "safe", command="sudo journalctl --vacuum-size=200M"))

    if tree is not None:
        step("Developer artifacts")
        dev_items: list[Item] = []
        empty_dirs: list[Item] = []
        broken: list[Item] = []
        logs: list[Item] = []
        xdg_set = set(xdg_dirs().values())
        stack = [tree]
        n_seen = 0
        while stack:
            n = stack.pop()
            n_seen += 1
            if n_seen % 100000 == 0:
                step("Walking file tree")
            if not n.is_dir:
                continue
            for c in n.children:
                if c.is_dir:
                    nm = c.name
                    if nm == "node_modules" or nm in ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".parcel-cache", ".next", ".gradle"):
                        if c.size > 1_000_000:
                            dev_items.append(Item(c.path(), c.size, nm))
                        continue  # don't descend
                    if nm == "target" and n.child("Cargo.toml") is not None:
                        if c.size > 1_000_000:
                            dev_items.append(Item(c.path(), c.size, "Rust build (cargo)"))
                        continue
                    if (not c.children and not c.denied and not nm.startswith(".")
                            and "/." not in c.path()):
                        p = c.path()
                        if p not in xdg_set:
                            empty_dirs.append(Item(p, 0, "empty"))
                    if nm.startswith(".") and nm in (".cache", ".local", ".cargo", ".rustup", ".npm", ".var"):
                        # still look for logs inside .local/state, but skip caches (handled above)
                        if nm == ".cache":
                            continue
                    stack.append(c)
                else:
                    if c.is_link:
                        p = c.path()
                        if "/." not in p and not os.path.exists(p):
                            broken.append(Item(p, 0, "target missing: " + (os.readlink(p) if os.path.islink(p) else "?")))
                    elif c.lsize > 50_000_000 and (c.name.endswith(".log") or ".log." in c.name or c.name == ".xsession-errors"):
                        logs.append(Item(c.path(), c.size, "log file"))
        if dev_items:
            dev_items.sort(key=lambda i: i.size, reverse=True)
            out.append(Suggestion(
                "dev", "Developer artifacts", "node_modules, build folders and Python caches can always be "
                "recreated (npm install, cargo build …). Delete them for projects you are not working on right now.",
                "code", sum(i.size for i in dev_items), dev_items, "delete", "Delete selected", "review"))
        if logs:
            out.append(Suggestion(
                "logs", "Large log files", "These log files are larger than 50 MB. They are usually "
                "no longer needed.", "file", sum(i.size for i in logs), logs, "delete", "Delete selected", "review"))

        # old downloads
        step("Old downloads")
        dl = tree.find(downloads_dir())
        if dl is not None and dl.children:
            cutoff = time.time() - 90 * DAY
            old = [Item(c.path(), c.size, "last used " + fmt.ago(c.last_used))
                   for c in dl.children if c.last_used < cutoff and c.size > 0]
            if old:
                old.sort(key=lambda i: i.size, reverse=True)
                out.append(Suggestion(
                    "olddl", "Old downloads", "These files have been sitting unused in your Downloads folder for over 3 months. "
                    "Review them and add them to the discard pile or sort them away.", "download",
                    sum(i.size for i in old), old, "pile", "Add to discard pile", "review"))

        # big & unused
        step("Large unused files")
        cutoff = time.time() - 180 * DAY
        big = []
        for f in tree.iter_files():
            if f.size >= 300_000_000 and f.last_used < cutoff:
                p = f.path()
                if "/." in p:
                    continue
                big.append(Item(p, f.size, "last used " + fmt.ago(f.last_used)))
        if big:
            big.sort(key=lambda i: i.size, reverse=True)
            out.append(Suggestion(
                "bigold", "Large files you haven't used in a while", "Files over 300 MB that have not been opened "
                "in more than 6 months. Archive them externally or delete them.", "clock",
                sum(i.size for i in big), big[:200], "pile", "Add to discard pile", "review", goto=3))

        if empty_dirs:
            out.append(Suggestion(
                "empty", "Empty folders", "These folders contain nothing. Removing them reduces clutter (no space saved).",
                "folder", 0, empty_dirs[:500], "delete", "Delete selected", "safe"))
        if broken:
            out.append(Suggestion(
                "broken", "Broken symlinks", "Symbolic links whose target no longer exists.",
                "link", 0, broken[:500], "delete", "Delete selected", "safe"))

    if dup_wasted:
        out.append(Suggestion(
            "dups", "Duplicate files", "Several identical copies of the same file. Open the duplicates view to "
            "automatically mark all but one copy.", "copy", dup_wasted, [], "goto",
            "Open duplicates", "review", goto=2))
    elif tree is not None:
        out.append(Suggestion(
            "dups", "Look for duplicate files", "Not checked yet. The duplicate finder compares file contents "
            "and finds identical copies.", "copy", 0, [], "goto", "Open duplicate finder", "review", goto=2))

    out.sort(key=lambda s: s.size, reverse=True)
    return out


def journal_disk_usage() -> str:
    try:
        r = subprocess.run(["journalctl", "--disk-usage"], capture_output=True, text=True, timeout=3)
        return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""
