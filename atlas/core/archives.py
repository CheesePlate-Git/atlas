"""Archives: browse zip/tar (and 7z/rar/iso via bsdtar) as virtual folders, extract, compress, Ark."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import time
import zipfile

from .model import Cancelled, Node, ScanResult
from .organizer import unique_path

TAR_EXTS = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz", ".tbz2", ".tar.xz", ".txz", ".tar.zst", ".tzst",
            ".tar.lz", ".tar.lzma")
ZIP_EXTS = (".zip", ".jar", ".apk", ".xpi", ".cbz", ".epub")
OTHER_EXTS = (".7z", ".rar", ".cbr", ".iso", ".cpio", ".xar", ".cab")   # via bsdtar (libarchive)
ARCHIVE_EXTS = TAR_EXTS + ZIP_EXTS + OTHER_EXTS


def is_archive(name: str) -> bool:
    n = name.lower()
    return n.endswith(ARCHIVE_EXTS)


def kind(path: str) -> str:
    n = path.lower()
    if n.endswith(ZIP_EXTS) or (not n.endswith(TAR_EXTS + OTHER_EXTS) and zipfile.is_zipfile(path)):
        return "zip"
    if n.endswith(TAR_EXTS):
        return "tar"
    return "other"


def stem(name: str) -> str:
    n = name.lower()
    for e in sorted(ARCHIVE_EXTS, key=len, reverse=True):
        if n.endswith(e):
            return name[: -len(e)]
    return os.path.splitext(name)[0]


def split(path: str):
    """For a path inside an archive ("/x/a.zip/dir/f.txt") return (archive, member) – else None."""
    p = os.path.abspath(path)
    cur = p
    while cur not in ("/", ""):
        if os.path.isfile(cur):
            if is_archive(os.path.basename(cur)):
                inner = p[len(cur):].lstrip("/")
                return cur, inner
            return None
        if os.path.isdir(cur):
            return None
        cur = os.path.dirname(cur)
    return None


def has_bsdtar() -> bool:
    return bool(shutil.which("bsdtar"))


def has_ark() -> bool:
    return bool(shutil.which("ark"))


# ---------------------------------------------------------------- listing
def _entries(path: str, cancel=None):
    """Yield (member_path, is_dir, size, mtime) for every entry."""
    k = kind(path)
    if k == "zip":
        with zipfile.ZipFile(path) as zf:
            for i, info in enumerate(zf.infolist()):
                if cancel is not None and not i & 1023 and cancel.is_set():
                    raise Cancelled()
                try:
                    mt = time.mktime(info.date_time + (0, 0, -1))
                except (OverflowError, ValueError):
                    mt = 0.0
                yield info.filename, info.is_dir(), info.file_size, mt
        return
    if k == "tar":
        try:
            with tarfile.open(path, "r:*") as tf:
                for i, m in enumerate(tf):
                    if cancel is not None and not i & 1023 and cancel.is_set():
                        raise Cancelled()
                    yield m.name, m.isdir(), (m.size if m.isfile() else 0), float(m.mtime or 0)
            return
        except (tarfile.TarError, OSError, EOFError, ValueError):
            if not has_bsdtar():
                raise
    yield from _bsdtar_entries(path)


_BSD_LINE = re.compile(r"^(\S+)\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\w{3}\s+\d+\s+[\d:]+)\s+(.*)$")


def _bsdtar_entries(path: str):
    if not has_bsdtar():
        raise OSError("Install libarchive (bsdtar) to open this kind of archive")
    r = subprocess.run(["bsdtar", "-tvf", path], capture_output=True, text=True, errors="surrogateescape",
                       timeout=300)
    if r.returncode != 0 and not r.stdout:
        raise OSError(r.stderr.strip() or "cannot read archive")
    for line in r.stdout.splitlines():
        m = _BSD_LINE.match(line)
        if not m:
            continue
        perms, size, _date, name = m.groups()
        if " -> " in name and perms.startswith("l"):
            name = name.split(" -> ", 1)[0]
        yield name, perms.startswith("d"), int(size), 0.0


def list_tree(path: str, progress=None, cancel=None) -> ScanResult:
    """Read an archive into a virtual Node tree rooted at the archive path (sizes are uncompressed)."""
    t0 = time.monotonic()
    path = os.path.abspath(path)
    root = Node(path, None, Node.DIR)
    try:
        st = os.stat(path)
        root.mtime = st.st_mtime
        root.atime = st.st_atime
    except OSError:
        pass
    dirs = {"": root}

    def get_dir(rel: str) -> Node:
        n = dirs.get(rel)
        if n is not None:
            return n
        parent_rel, _, name = rel.rpartition("/")
        parent = get_dir(parent_rel)
        n = Node(name, parent, Node.DIR)
        parent.children.append(n)
        dirs[rel] = n
        return n

    count = 0
    for name, is_dir, size, mtime in _entries(path, cancel):
        rel = "/".join(p for p in name.replace("\\", "/").split("/") if p not in ("", ".", ".."))
        if not rel:
            continue
        if is_dir:
            d = get_dir(rel)
            d.mtime = max(d.mtime, mtime)
            continue
        parent_rel, _, base = rel.rpartition("/")
        parent = get_dir(parent_rel)
        if rel in dirs:  # a file entry that duplicates a dir name – keep the dir
            continue
        f = Node(base, parent, 0)
        f.size = f.lsize = int(size)
        f.mtime = f.atime = mtime
        parent.children.append(f)
        count += 1
        if progress and not count % 2000:
            progress(count)

    def finish(n: Node):
        stack = [(n, False)]
        while stack:
            x, done = stack.pop()
            if not x.is_dir:
                continue
            if not done:
                stack.append((x, True))
                stack.extend((c, False) for c in x.children)
                continue
            x.size = x.lsize = sum(c.size for c in x.children)
            x.nfiles = sum(c.nfiles if c.is_dir else 1 for c in x.children)
            x.ndirs = sum(1 + c.ndirs for c in x.children if c.is_dir)
            if not x.mtime and x.children:
                x.mtime = max(c.mtime for c in x.children)
            x.children = sorted(x.children, key=lambda c: c.size, reverse=True)
    finish(root)
    return ScanResult(root, [], 0, time.monotonic() - t0, time.time())


def top_level(path: str) -> list[str]:
    names = set()
    for name, _d, _s, _m in _entries(path):
        rel = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
        if rel:
            names.add(rel[0])
        if len(names) > 1:
            break
    return sorted(names)


# ---------------------------------------------------------------- extracting
def _safe_target(dest: str, rel: str) -> str | None:
    target = os.path.abspath(os.path.join(dest, rel))
    return target if target == dest or target.startswith(os.path.abspath(dest) + os.sep) else None


def extract(path: str, dest: str, members: list[str] | None = None, strip: str = "", progress=None,
            cancel=None) -> list[str]:
    """Extract all (or the given members/folders) of an archive into dest. Never writes outside dest.

    `strip` removes a leading folder from member paths (used to extract a selection without its parents).
    Returns the top-level paths created in dest."""
    dest = os.path.abspath(dest)
    os.makedirs(dest, exist_ok=True)
    want = [m.strip("/") for m in members] if members else None

    def wanted(name: str) -> bool:
        if want is None:
            return True
        n = name.strip("/")
        return any(n == w or n.startswith(w + "/") for w in want)

    def rel_of(name: str) -> str:
        n = "/".join(p for p in name.replace("\\", "/").split("/") if p not in ("", ".", ".."))
        if strip and (n == strip or n.startswith(strip + "/")):
            n = n[len(strip):].lstrip("/")
        return n

    created: set[str] = set()
    k = kind(path)
    done = 0
    if k == "zip":
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                if not wanted(info.filename):
                    continue
                rel = rel_of(info.filename)
                target = _safe_target(dest, rel) if rel else None
                if target is None:
                    continue
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    try:
                        with zf.open(info) as src, open(target, "wb") as out:
                            shutil.copyfileobj(src, out, 1 << 20)
                    except RuntimeError as e:   # encrypted
                        raise OSError(f"{info.filename}: {e} – open it in Ark to enter the password") from e
                    mt = time.mktime(info.date_time + (0, 0, -1))
                    os.utime(target, (mt, mt))
                    mode = (info.external_attr >> 16) & 0o777
                    if mode:
                        os.chmod(target, mode | 0o600)
                created.add(os.path.join(dest, rel.split("/")[0]))
                done += 1
                if progress and not done % 50:
                    progress((done, info.filename))
        return sorted(created)
    if k == "tar":
        try:
            with tarfile.open(path, "r:*") as tf:
                for m in tf:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if not wanted(m.name):
                        continue
                    rel = rel_of(m.name)
                    if not rel or _safe_target(dest, rel) is None:
                        continue
                    m.name = rel
                    tf.extract(m, dest, filter="data")
                    created.add(os.path.join(dest, rel.split("/")[0]))
                    done += 1
                    if progress and not done % 50:
                        progress((done, m.name))
            return sorted(created)
        except (tarfile.TarError, EOFError) as e:
            if not has_bsdtar():
                raise OSError(str(e)) from e
    # bsdtar for 7z/rar/iso/…
    if not has_bsdtar():
        raise OSError("Install libarchive (bsdtar) to extract this kind of archive")
    tmp = dest if not strip else os.path.join(dest, f".atlas-extract-{os.getpid()}")
    os.makedirs(tmp, exist_ok=True)
    cmd = ["bsdtar", "-xf", path, "-C", tmp, "--no-same-owner"] + (want or [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise OSError(r.stderr.strip() or "extraction failed")
    if strip:
        base = os.path.join(tmp, strip)
        for name in os.listdir(base):
            t = unique_path(os.path.join(dest, name))
            shutil.move(os.path.join(base, name), t)
            created.add(t)
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        for name in (want or os.listdir(dest)):
            created.add(os.path.join(dest, name.split("/")[0]))
    return sorted(created)


def extract_here(path: str, progress=None, cancel=None) -> str:
    """Like Ark's "Extract here, autodetect subfolder": a single top-level folder is extracted as is,
    anything else goes into a new folder named after the archive. Returns what was created."""
    folder = os.path.dirname(os.path.abspath(path))
    tops = top_level(path)
    single_dir = len(tops) == 1 and any(
        name.strip("/").startswith(tops[0] + "/") for name, *_ in _first_entries(path, 50))
    if single_dir and not os.path.lexists(os.path.join(folder, tops[0])):
        extract(path, folder, progress=progress, cancel=cancel)
        return os.path.join(folder, tops[0])
    dest = unique_path(os.path.join(folder, stem(os.path.basename(path))))
    extract(path, dest, progress=progress, cancel=cancel)
    return dest


def _first_entries(path, n):
    out = []
    for e in _entries(path):
        out.append(e)
        if len(out) >= n:
            break
    return out


def extract_to_folder(path: str, progress=None, cancel=None) -> str:
    """Always into a new folder named after the archive."""
    dest = unique_path(os.path.join(os.path.dirname(os.path.abspath(path)), stem(os.path.basename(path))))
    extract(path, dest, progress=progress, cancel=cancel)
    return dest


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    d = os.path.join(base, "atlas-files", "archive-open")
    os.makedirs(d, exist_ok=True)
    return d


def materialize(archive: str, member: str) -> str:
    """A real file/folder for an archive member (extracted once into the cache) – to open, preview or drag."""
    try:
        st = os.stat(archive)
        key = hashlib.sha1(f"{archive}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8", "surrogateescape")).hexdigest()[:16]
    except OSError:
        key = hashlib.sha1(archive.encode("utf-8", "surrogateescape")).hexdigest()[:16]
    base = os.path.join(cache_dir(), key)
    member = member.strip("/")
    target = os.path.join(base, member)
    if not os.path.exists(target):
        extract(archive, base, [member])
    return target


def clear_cache(max_age_days: int = 2):
    d = cache_dir()
    now = time.time()
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if now - os.path.getmtime(p) > max_age_days * 86400:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def extract_members(archive: str, members: list[str], dest: str, progress=None, cancel=None) -> list[str]:
    """Extract selected members (files or folders) directly into dest, without their parent folders."""
    out = []
    groups: dict[str, list[str]] = {}
    for m in members:
        m = m.strip("/")
        parent = m.rpartition("/")[0]
        groups.setdefault(parent, []).append(m)
    for parent, ms in groups.items():
        # extract into a scratch folder, then move to unique names in dest (never overwrite)
        tmp = os.path.join(dest, f".atlas-extract-{os.getpid()}-{len(out)}")
        extract(archive, tmp, ms, strip=parent, progress=progress, cancel=cancel)
        for name in os.listdir(tmp):
            t = unique_path(os.path.join(dest, name))
            shutil.move(os.path.join(tmp, name), t)
            out.append(t)
        shutil.rmtree(tmp, ignore_errors=True)
    return out


# ---------------------------------------------------------------- compressing
def default_name(paths: list[str], ext: str) -> str:
    paths = [os.path.abspath(p) for p in paths]
    folder = os.path.dirname(paths[0])
    if len(paths) == 1:
        base = os.path.basename(paths[0].rstrip("/"))
        if not os.path.isdir(paths[0]):
            base = os.path.splitext(base)[0] or base
    else:
        base = os.path.basename(folder) or "Archive"
    return unique_path(os.path.join(folder, base + ext))


def compress(paths: list[str], out: str, progress=None, cancel=None) -> str:
    """Create a .zip or .tar.gz/.tar.xz/.tar.bz2/.tar.zst next to the files (relative names)."""
    paths = [os.path.abspath(p) for p in paths]
    base = os.path.commonpath([os.path.dirname(p) for p in paths])   # one folder, or (the shelf) several
    files: list[tuple[str, str]] = []
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p):
            for d, dirnames, names in os.walk(p):
                dirnames.sort()
                rel_d = os.path.relpath(d, base)
                files.append((d, rel_d + "/"))
                for n in sorted(names):
                    full = os.path.join(d, n)
                    files.append((full, os.path.relpath(full, base)))
        else:
            files.append((p, os.path.relpath(p, base)))
    tmp = out + ".part"
    low = out.lower()
    try:
        if low.endswith(".zip"):
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for i, (full, rel) in enumerate(files):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    zf.write(full, rel)
                    if progress and not i % 50:
                        progress((i, len(files), rel))
        else:
            mode = {".tar.gz": "w:gz", ".tgz": "w:gz", ".tar.xz": "w:xz", ".tar.bz2": "w:bz2",
                    ".tar.zst": "w:zst", ".tar": "w"}
            m = next((v for k, v in mode.items() if low.endswith(k)), "w:gz")
            with tarfile.open(tmp, m) as tf:
                for p in paths:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    tf.add(p, os.path.relpath(p, base))
        os.replace(tmp, out)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return out


# ---------------------------------------------------------------- Ark
def ark(args: list[str]) -> bool:
    if not has_ark():
        return False
    try:
        subprocess.Popen(["ark"] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except OSError:
        return False


def open_in_ark(path: str) -> bool:
    return ark([path])


def has_7z() -> bool:
    """Ark needs the 7-Zip program for multi-volume (split) archives and .7z."""
    return bool(shutil.which("7z") or shutil.which("7zz") or shutil.which("7za"))


def ark_compress_dialog(paths: list[str]) -> bool:
    """Ark's "Compress to Archive" dialog with name.zip prefilled – Ark then preselects ZIP, where compression
    method, password and (with 7-Zip installed) multi-volume are available. Without a name it starts with
    tar.gz, which supports none of them."""
    target = default_name(paths, ".zip")
    return ark(["--add-to", target, "--changetofirstpath", "--dialog"] + paths)

