"""In-memory file tree and the filesystem scanner."""
from __future__ import annotations

import os
import stat
import time
from bisect import bisect_right
from array import array
from dataclasses import dataclass, field


class Cancelled(Exception):
    pass


class Node:
    __slots__ = ("name", "parent", "size", "lsize", "mtime", "atime",
                 "children", "nfiles", "ndirs", "flags", "prev")
    DIR = 1
    LINK = 2
    DENIED = 4
    SPECIAL = 8

    def __init__(self, name: str, parent: "Node | None", flags: int = 0):
        self.name = name
        self.parent = parent
        self.flags = flags
        self.size = 0      # allocated bytes (on disk)
        self.lsize = 0     # logical bytes
        self.mtime = 0.0
        self.atime = 0.0
        self.children: list[Node] | None = [] if flags & Node.DIR else None
        self.nfiles = 0
        self.ndirs = 0
        self.prev = -2     # size at the baseline scan; -1 = new since then, -2 = no baseline

    # ------------------------------------------------------------ props
    @property
    def is_dir(self) -> bool:
        return bool(self.flags & Node.DIR)

    @property
    def is_link(self) -> bool:
        return bool(self.flags & Node.LINK)

    @property
    def denied(self) -> bool:
        return bool(self.flags & Node.DENIED)

    @property
    def last_used(self) -> float:
        return max(self.atime, self.mtime)

    def path(self) -> str:
        parts = []
        n = self
        while n.parent is not None:
            parts.append(n.name)
            n = n.parent
        parts.append(n.name)
        return os.path.join(*reversed(parts))

    def root(self) -> "Node":
        n = self
        while n.parent is not None:
            n = n.parent
        return n

    def depth(self) -> int:
        d, n = 0, self
        while n.parent is not None:
            d += 1
            n = n.parent
        return d

    def ancestors(self):
        n = self.parent
        while n is not None:
            yield n
            n = n.parent

    def is_attached_to(self, root: "Node") -> bool:
        n = self
        while n.parent is not None:
            if n not in n.parent.children:  # pragma: no cover - cheap enough for few calls
                return False
            n = n.parent
        return n is root

    def child(self, name: str) -> "Node | None":
        if not self.children:
            return None
        for c in self.children:
            if c.name == name:
                return c
        return None

    def find(self, path: str) -> "Node | None":
        path = os.path.abspath(path)
        rootp = self.name if self.parent is None else self.path()
        if path == rootp:
            return self
        prefix = rootp.rstrip(os.sep) + os.sep
        if not path.startswith(prefix):
            return None
        n = self
        for part in path[len(prefix):].split(os.sep):
            if not part:
                continue
            n = n.child(part)
            if n is None:
                return None
        return n

    def iter_nodes(self):
        stack = [self]
        while stack:
            n = stack.pop()
            yield n
            if n.children:
                stack.extend(n.children)

    def iter_files(self):
        for n in self.iter_nodes():
            if not (n.flags & Node.DIR):
                yield n

    def __repr__(self):
        return f"<Node {self.name!r} {self.size}>"


# ---------------------------------------------------------------- mutation
def _propagate(node: Node | None, dsize: int, dlsize: int, dfiles: int, ddirs: int):
    while node is not None:
        node.size += dsize
        node.lsize += dlsize
        node.nfiles += dfiles
        node.ndirs += ddirs
        if node.parent is not None and node.parent.children:
            node.parent.children.sort(key=lambda c: c.size, reverse=True)
        node = node.parent


def _contrib(n: Node):
    if n.is_dir:
        return n.size, n.lsize, n.nfiles, n.ndirs + 1
    return n.size, n.lsize, 1, 0


def detach(node: Node):
    p = node.parent
    if p is None or p.children is None or node not in p.children:
        return
    p.children.remove(node)
    s, ls, f, d = _contrib(node)
    _propagate(p, -s, -ls, -f, -d)


def attach(parent: Node, node: Node):
    old = parent.child(node.name)
    if old is not None:
        detach(old)
    node.parent = parent
    parent.children.append(node)
    s, ls, f, d = _contrib(node)
    _propagate(parent, s, ls, f, d)
    parent.children.sort(key=lambda c: c.size, reverse=True)


# ---------------------------------------------------------------- scanning
PSEUDO_FS = {
    "proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "securityfs",
    "pstore", "bpf", "debugfs", "tracefs", "fusectl", "configfs", "mqueue", "hugetlbfs",
    "autofs", "efivarfs", "binfmt_misc", "nsfs", "ramfs", "rpc_pipefs", "overlay",
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "squashfs",
}
ALWAYS_SKIP = {"/proc", "/sys", "/dev", "/run"}


def skipped_mounts() -> set[str]:
    res = set(ALWAYS_SKIP)
    try:
        with open("/proc/self/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mp = parts[1].replace("\\040", " ")
                fs = parts[2]
                if fs in PSEUDO_FS or fs.startswith("fuse."):
                    res.add(mp)
    except OSError:
        pass
    return res


@dataclass
class ScanResult:
    root: Node
    warnings: list = field(default_factory=list)
    nwarnings: int = 0
    elapsed: float = 0.0
    finished_at: float = 0.0


def stat_node(path: str, parent: Node | None = None) -> Node:
    """A single node for one path (no recursion)."""
    st = os.lstat(path)
    mode = st.st_mode
    if stat.S_ISDIR(mode):
        flags = Node.DIR
    elif stat.S_ISLNK(mode):
        flags = Node.LINK
    elif stat.S_ISREG(mode):
        flags = 0
    else:
        flags = Node.SPECIAL
    name = path if parent is None else os.path.basename(path)
    n = Node(name, parent, flags)
    n.size = st.st_blocks * 512
    n.lsize = st.st_size if flags == 0 else 0
    n.mtime = st.st_mtime
    n.atime = st.st_atime
    return n


class ScanJob:
    """Live state of a running scan. The UI may read `root` while the scan is still filling it in."""

    def __init__(self, path: str):
        self.path = path
        self.root: Node | None = None
        self.files = 0
        self.current = ""
        self.warnings: list[str] = []
        self.nwarn = 0
        self.started = time.time()

    def result(self) -> ScanResult:
        return ScanResult(self.root, self.warnings, self.nwarn, time.time() - self.started, time.time())


def scan(root_path: str, progress=None, cancel=None, job: ScanJob | None = None) -> ScanResult:
    """Scan a directory tree.

    Sizes and counts are propagated to all ancestors after every directory, so a partially scanned
    tree (job.root) is always consistent and can be shown while the scan runs. Children lists are
    only ever appended to or replaced (never sorted in place), which keeps concurrent reads safe.
    """
    t0 = time.monotonic()
    root_path = os.path.abspath(os.path.expanduser(root_path))
    skip = skipped_mounts()
    skip.discard(root_path)
    root = stat_node(root_path)
    if not root.is_dir:
        raise NotADirectoryError(root_path)
    root.size = 0
    job = job or ScanJob(root_path)
    job.root = root
    stack = [(root, root_path)]
    order: list[Node] = []
    seen_inodes: set = set()
    warnings = job.warnings
    nfiles = 0
    last = 0.0
    DIR, LINK, SPECIAL = Node.DIR, Node.LINK, Node.SPECIAL
    S_ISDIR, S_ISLNK, S_ISREG = stat.S_ISDIR, stat.S_ISLNK, stat.S_ISREG
    key = lambda c: c.size  # noqa: E731

    def finish():
        for node in order:
            node.children = sorted(node.children, key=key, reverse=True)

    try:
        while stack:
            node, p = stack.pop()
            order.append(node)
            try:
                it = os.scandir(p)
            except OSError:
                node.flags |= Node.DENIED
                job.nwarn += 1
                if len(warnings) < 2000:
                    warnings.append(p)
                continue
            kids = node.children
            fsize = lsize = nf = nd = 0
            with it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    mode = st.st_mode
                    if S_ISDIR(mode):
                        full = e.path
                        if full in skip:
                            continue
                        c = Node(e.name, node, DIR)
                        c.mtime = st.st_mtime
                        c.atime = st.st_atime
                        kids.append(c)
                        stack.append((c, full))
                        nd += 1
                    else:
                        if S_ISREG(mode):
                            flags = 0
                        elif S_ISLNK(mode):
                            flags = LINK
                        else:
                            flags = SPECIAL
                        c = Node(e.name, node, flags)
                        alloc = st.st_blocks * 512
                        if st.st_nlink > 1 and flags == 0:
                            k = (st.st_dev, st.st_ino)
                            if k in seen_inodes:
                                alloc = 0
                            else:
                                seen_inodes.add(k)
                        c.size = alloc
                        c.lsize = st.st_size if flags == 0 else 0
                        c.mtime = st.st_mtime
                        c.atime = st.st_atime
                        kids.append(c)
                        fsize += alloc
                        lsize += c.lsize
                        nf += 1
            nfiles += nf
            a = node
            while a is not None:
                a.size += fsize
                a.lsize += lsize
                a.nfiles += nf
                a.ndirs += nd
                a = a.parent
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            now = time.monotonic()
            if now - last > 0.12:
                last = now
                job.files = nfiles
                job.current = p
                if progress is not None:
                    progress((nfiles, p))
    except Cancelled:
        job.files = nfiles
        finish()
        raise
    job.files = nfiles
    finish()
    return ScanResult(root, warnings, job.nwarn, time.monotonic() - t0, time.time())


def scan_item(path: str, parent: Node) -> Node:
    """Scan a single path (file or directory) and return a node to attach to parent."""
    n = stat_node(path, parent)
    if n.is_dir:
        sub = scan(path).root
        sub.name = os.path.basename(path)
        sub.parent = parent
        return sub
    return n


# ---------------------------------------------------------------- search index
class SearchIndex:
    """Fast substring search over all node names (one big lowercase string)."""

    def __init__(self, root: Node, progress=None, cancel=None):
        names = []
        nodes = []
        offsets = array("Q")
        pos = 0
        for i, n in enumerate(root.iter_nodes()):
            if n.parent is None:
                continue
            low = n.name.lower()
            names.append(low)
            nodes.append(n)
            offsets.append(pos)
            pos += len(low) + 1
            if cancel is not None and (i & 0xFFFF) == 0 and cancel.is_set():
                raise Cancelled()
        offsets.append(pos)
        self.blob = "\n".join(names) + "\n"
        self.nodes = nodes
        self.offsets = offsets
        self.root = root

    def search(self, query: str, limit: int = 60, scan_cap: int = 4000):
        words = query.lower().split()
        if not words:
            return []
        first = max(words, key=len)
        rest = [w for w in words if w is not first]
        blob, offsets, nodes = self.blob, self.offsets, self.nodes
        hits = []
        pos = 0
        while len(hits) < scan_cap:
            i = blob.find(first, pos)
            if i < 0:
                break
            idx = bisect_right(offsets, i) - 1
            if idx >= len(nodes):
                break
            n = nodes[idx]
            ok = True
            if rest:
                path_low = n.path().lower()
                ok = all(w in path_low for w in rest)
            if ok:
                start = offsets[idx]
                prefix = i == start
                exact = prefix and blob[start + len(first)] == "\n"
                hidden = "/." in n.path()
                hits.append((hidden, 0 if exact else 1 if prefix else 2, -n.size, idx))
            pos = offsets[idx + 1]
        hits.sort()
        return [nodes[h[3]] for h in hits[:limit]]
