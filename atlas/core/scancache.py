"""Saved scans: a finished scan is written to ~/.cache/atlas-files/scans so a location opens instantly
next time (also after a reboot). Compact binary format: one header, all names, and packed arrays."""
from __future__ import annotations

import hashlib
import marshal
import os
import time
import zlib
from array import array

from .model import Node, ScanResult

VERSION = 1
MAX_FILES = 40
BASELINE_EVERY = 12 * 3600   # the snapshot "Changes" compares against moves forward at most this often
MAX_AGE = 120 * 86400


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    d = os.path.join(base, "atlas-files", "scans")
    os.makedirs(d, exist_ok=True)
    return d


def _file(path: str) -> str:
    key = hashlib.sha1(os.path.abspath(path).encode("utf-8", "surrogateescape")).hexdigest()
    return os.path.join(cache_dir(), key + ".scan")


def _baseline_file(path: str) -> str:
    return _file(path)[:-5] + ".base.scan"


def exists(path: str) -> bool:
    return os.path.exists(_file(path))


def saved_at(path: str) -> float | None:
    try:
        return os.path.getmtime(_file(path))
    except OSError:
        return None


def save(res: ScanResult, progress=None, cancel=None) -> str:
    """Write a scan to disk (atomically). Safe to call from a worker thread."""
    root = res.root
    names: list[str] = []
    flags = array("B")
    nch = array("I")
    size = array("q")
    lsize = array("q")
    mtime = array("d")
    atime = array("d")
    nfiles = array("q")
    ndirs = array("q")
    stack = [root]
    while stack:
        n = stack.pop()
        kids = list(n.children) if n.children else []
        names.append(n.name)
        flags.append(n.flags & 0xFF)
        nch.append(len(kids))
        size.append(int(n.size))
        lsize.append(int(n.lsize))
        mtime.append(float(n.mtime))
        atime.append(float(n.atime))
        nfiles.append(int(n.nfiles))
        ndirs.append(int(n.ndirs))
        stack.extend(reversed(kids))  # pre-order, children keep their order
    header = {"v": VERSION, "path": root.name, "count": len(names), "warnings": list(res.warnings[:300]),
              "nwarn": res.nwarnings, "elapsed": res.elapsed, "finished": res.finished_at}
    blob = marshal.dumps([header, "\0".join(names).encode("utf-8", "surrogateescape"),
                          flags.tobytes(), nch.tobytes(), size.tobytes(), lsize.tobytes(), mtime.tobytes(),
                          atime.tobytes(), nfiles.tobytes(), ndirs.tobytes()])
    out = _file(root.name)
    _rotate(out, _baseline_file(root.name))
    tmp = out + f".{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(zlib.compress(blob, 1))
    os.replace(tmp, out)
    prune()
    return out


def _rotate(current: str, base: str):
    """Before a new snapshot is written: keep the previous one as the baseline for "Changes" when there is
    no baseline yet or the previous snapshot is old enough (so changes read as "since yesterday")."""
    try:
        if not os.path.exists(current):
            return
        if not os.path.exists(base) or time.time() - os.path.getmtime(current) >= BASELINE_EVERY:
            os.replace(current, base)
    except OSError:
        pass


def load(path: str, progress=None, cancel=None, baseline: bool = False) -> ScanResult | None:
    """Read a saved scan (or its baseline), or None if there is none (or it is unreadable/outdated)."""
    try:
        with open(_baseline_file(path) if baseline else _file(path), "rb") as fh:
            parts = marshal.loads(zlib.decompress(fh.read()))
    except (OSError, ValueError, EOFError, TypeError, zlib.error):
        return None
    header = parts[0]
    if not isinstance(header, dict) or header.get("v") != VERSION or header.get("path") != os.path.abspath(path):
        return None
    names = parts[1].decode("utf-8", "surrogateescape").split("\0")
    arrs = []
    for code, raw in zip("BIqqddqq", parts[2:10]):
        a = array(code)
        a.frombytes(raw)
        arrs.append(a)
    flags, nch, size, lsize, mtime, atime, nfiles, ndirs = arrs
    count = header["count"]
    if not (len(names) == len(flags) == count):
        return None
    new = Node.__new__
    DIR = Node.DIR

    def make(i, parent):
        n = new(Node)
        n.name = names[i]
        n.parent = parent
        f = flags[i]
        n.flags = f
        n.size = size[i]
        n.lsize = lsize[i]
        n.mtime = mtime[i]
        n.atime = atime[i]
        n.children = [] if f & DIR else None
        n.nfiles = nfiles[i]
        n.ndirs = ndirs[i]
        n.prev = -2
        return n

    root = make(0, None)
    parents = [root]
    remaining = [nch[0]]
    for i in range(1, count):
        while remaining[-1] == 0:
            parents.pop()
            remaining.pop()
        p = parents[-1]
        remaining[-1] -= 1
        n = make(i, p)
        p.children.append(n)
        if nch[i]:
            parents.append(n)
            remaining.append(nch[i])
        if cancel is not None and not i & 0xFFFF and cancel.is_set():
            return None
    return ScanResult(root, header.get("warnings", []), header.get("nwarn", 0), header.get("elapsed", 0.0),
                      header.get("finished", 0.0))


def forget(path: str):
    for f in (_file(path), _baseline_file(path)):
        try:
            os.remove(f)
        except OSError:
            pass


def prune():
    """Keep the cache small: newest MAX_FILES files, none older than MAX_AGE."""
    try:
        d = cache_dir()
        files = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".scan")]
        # a baseline goes together with its snapshot
        keep = {f[:-5] for f in files if not f.endswith(".base.scan")}
        for f in files:
            if f.endswith(".base.scan") and f[:-10] not in keep:
                os.remove(f)
        files = [f for f in files if not f.endswith(".base.scan") and os.path.exists(f)]
        files.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        now = time.time()
        for i, f in enumerate(files):
            if i >= MAX_FILES or now - os.path.getmtime(f) > MAX_AGE:
                os.remove(f)
        for f in os.listdir(d):
            if f.endswith(".tmp") and now - os.path.getmtime(os.path.join(d, f)) > 3600:
                os.remove(os.path.join(d, f))
    except OSError:
        pass
