"""Drives (via lsblk/udisksctl) and network locations (avahi, mounted network filesystems, gio/sshfs)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/efi", "/home", "/var", "/usr", "/tmp", "/srv", "/opt", "/root"}
NETWORK_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "fuse.gvfsd-fuse", "fuse.rclone", "9p", "davfs"}


@dataclass
class Drive:
    path: str           # /dev/sda1
    label: str
    size: int
    fstype: str
    mountpoint: str | None
    removable: bool
    model: str = ""

    @property
    def title(self) -> str:
        from .fmt import size as _sz
        return self.label or (f"{_sz(self.size)} {self.model}".strip() if self.model else os.path.basename(self.path))


def drives() -> list[Drive]:
    """Partitions worth showing: removable ones and data partitions that aren't system mounts."""
    try:
        r = subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,PATH,LABEL,MOUNTPOINTS,HOTPLUG,RM,SIZE,FSTYPE,TYPE,MODEL"],
                           capture_output=True, text=True, timeout=4, env={**os.environ, "LC_ALL": "C"})
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    out = []

    def walk(n, parent_model="", parent_hot=False):
        model = n.get("model") or parent_model or ""
        hot = bool(n.get("hotplug") or n.get("rm")) or parent_hot
        kids = n.get("children") or []
        for c in kids:
            walk(c, model, hot)
        if n.get("type") not in ("part", "disk", "crypt", "lvm") or not n.get("fstype"):
            return
        if n.get("type") == "disk" and kids:
            return
        if n.get("fstype") in ("swap", "crypto_LUKS", "LVM2_member") or n.get("name", "").startswith("zram"):
            return
        mps = [m for m in (n.get("mountpoints") or []) if m]
        if any(m in SYSTEM_MOUNTS or m == "[SWAP]" for m in mps):
            return
        if not hot and not mps and n.get("fstype") == "vfat" and int(n.get("size") or 0) < 2_000_000_000:
            return  # small EFI-like partitions
        out.append(Drive(n["path"], n.get("label") or "", int(n.get("size") or 0), n.get("fstype") or "",
                         mps[0] if mps else None, hot, model.strip()))

    for n in data.get("blockdevices", []):
        walk(n)
    return out


def mount(dev: str) -> str:
    """Mount a partition with udisks (polkit may ask for a password). Returns the mount point."""
    r = subprocess.run(["udisksctl", "mount", "-b", dev], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise OSError((r.stderr or r.stdout).strip() or "mount failed")
    m = re.search(r" at (.+?)\.?$", r.stdout.strip())
    if m:
        return m.group(1)
    for d in drives():
        if d.path == dev and d.mountpoint:
            return d.mountpoint
    raise OSError("mounted, but mount point unknown")


def unmount(dev: str, power_off: bool = False):
    r = subprocess.run(["udisksctl", "unmount", "-b", dev], capture_output=True, text=True, timeout=60)
    if r.returncode != 0 and "not mounted" not in (r.stderr or ""):
        raise OSError((r.stderr or r.stdout).strip() or "unmount failed")
    if power_off:
        disk = re.sub(r"(p?\d+)$", "", dev) if re.search(r"\d$", dev) else dev
        subprocess.run(["udisksctl", "power-off", "-b", disk], capture_output=True, text=True, timeout=60)


# ---------------------------------------------------------------- network
@dataclass
class NetService:
    name: str
    kind: str      # smb | sftp | nfs | web | other
    host: str
    port: int
    url: str


SERVICE_TYPES = {"_smb._tcp": "smb", "_sftp-ssh._tcp": "sftp", "_ssh._tcp": "sftp", "_nfs._tcp": "nfs",
                 "_webdav._tcp": "web", "_afpovertcp._tcp": "other"}


def discover(timeout: int = 4) -> list[NetService]:
    """File-sharing services announced on the local network (Avahi/mDNS)."""
    if not shutil.which("avahi-browse"):
        return []
    found = {}
    for st, kind in SERVICE_TYPES.items():
        try:
            r = subprocess.run(["avahi-browse", "-trp", st], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in r.stdout.splitlines():
            p = line.split(";")
            if len(p) < 9 or p[0] != "=" or p[2] != "IPv4":
                continue
            name = re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), p[3])
            host, port = p[6].rstrip("."), int(p[8] or 0)
            scheme = {"smb": "smb", "sftp": "sftp", "nfs": "nfs", "web": "davs"}.get(kind, kind)
            found[(kind, host)] = NetService(name, kind, host, port, f"{scheme}://{host}/")
    return sorted(found.values(), key=lambda s: (s.kind, s.name.lower()))


def network_mounts() -> list[tuple[str, str, str]]:
    """(mountpoint, fstype, source) for mounted network file systems, plus gvfs mounts."""
    out = []
    try:
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                src, mp, fs = line.split()[:3]
                if fs in NETWORK_FS and "gvfs" not in mp:
                    out.append((mp.replace("\\040", " "), fs, src))
    except OSError:
        pass
    gv = f"/run/user/{os.getuid()}/gvfs"
    if os.path.isdir(gv):
        try:
            for e in sorted(os.listdir(gv)):
                out.append((os.path.join(gv, e), "gvfs", e))
        except OSError:
            pass
    return out


def on_network(path: str) -> bool:
    """True for a path on a mounted network file system (SMB, SFTP, Google Drive …), where a read can take long."""
    return any(path == mp or path.startswith(mp.rstrip("/") + "/") for mp, _fs, _src in network_mounts())


def warm(path: str, limit: int = 64 << 20):
    """Read a file once (up to `limit` bytes) in the background, so the mount has it cached before the UI reads it."""
    try:
        with open(path, "rb") as fh:
            while limit > 0 and (b := fh.read(min(1 << 20, limit))):
                limit -= len(b)
    except OSError:
        pass


def can_mount_network() -> dict:
    return {"gio": bool(shutil.which("gio")) and os.path.isdir("/usr/lib/gvfs"),
            "sshfs": bool(shutil.which("sshfs"))}


def connect(url: str) -> str:
    """Mount a network location; returns a local path to browse. Raises OSError with a helpful message."""
    caps = can_mount_network()
    if caps["gio"]:
        r = subprocess.run(["gio", "mount", url], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        if r.returncode != 0 and "already mounted" not in r.stderr.lower():
            raise OSError(r.stderr.strip() or "gio mount failed")
        gv = f"/run/user/{os.getuid()}/gvfs"
        host = re.sub(r"^\w+://(?:[^@/]+@)?", "", url).split("/")[0]
        for e in sorted(os.listdir(gv)) if os.path.isdir(gv) else []:
            if host and host in e:
                return os.path.join(gv, e)
        return gv
    if url.startswith(("sftp://", "ssh://")) and caps["sshfs"]:
        rest = re.sub(r"^\w+://", "", url)
        hostpart, _, path = rest.partition("/")
        target = os.path.join(os.path.expanduser("~/.cache/atlas-files/mnt"), hostpart.replace("@", "_"))
        os.makedirs(target, exist_ok=True)
        r = subprocess.run(["sshfs", f"{hostpart}:/{path}", target], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise OSError(r.stderr.strip() or "sshfs failed")
        return target
    raise OSError("To browse network shares, install the GVFS backends:  sudo pacman -S gvfs gvfs-smb sshfs")


def describe_mount(mp: str, fs: str, src: str) -> tuple[str, str, str]:
    """(title, kind, url) for a mounted network location – "media on nas", "Windows share", "smb://nas/media"."""
    if fs == "gvfs":
        scheme, _, rest = src.partition(":")
        kv = dict(p.split("=", 1) for p in rest.split(",") if "=" in p)
        host = kv.get("server") or kv.get("host") or ""
        user = kv.get("user", "")
        if scheme == "smb-share":
            share = kv.get("share", "")
            return (f"{share} on {host}" if share else host), "Windows share", f"smb://{host}/{share}"
        if scheme == "sftp":
            return host, "SSH", f"sftp://{user + '@' if user else ''}{host}/"
        if scheme in ("dav", "davs"):
            s = "davs" if kv.get("ssl") == "true" else "dav"
            return host, "WebDAV", f"{s}://{host}{kv.get('prefix', '/').replace('%2F', '/')}"
        if scheme == "ftp":
            return host, "FTP", f"ftp://{host}/"
        if scheme == "afp-volume":
            return f"{kv.get('volume', '')} on {host}", "AFP", f"afp://{host}/{kv.get('volume', '')}"
        if scheme in ("mtp", "gphoto2"):
            return host.replace("_", " ") or "Phone", "Phone", ""
        return host or src, scheme.upper(), ""
    if fs in ("cifs", "smb3", "smbfs"):
        host, _, share = src.lstrip("/").partition("/")
        return (f"{share} on {host}" if share else host), "Windows share", f"smb://{host}/{share}"
    if fs.startswith("nfs"):
        host, _, path = src.partition(":")
        return f"{os.path.basename(path.rstrip('/')) or path} on {host}", "NFS", f"nfs://{host}{path}"
    if fs == "fuse.sshfs":
        hp, _, path = src.partition(":")
        host = hp.split("@")[-1]
        return host, "SSH", f"sftp://{hp}/{path.lstrip('/')}"
    return os.path.basename(mp.rstrip("/")) or mp, fs, ""


def unmount_network(mp: str, fs: str):
    """Disconnect a network location. Raises OSError with the reason."""
    if fs == "gvfs" or "/gvfs/" in mp:
        cmd = [["gio", "mount", "-u", mp]]
    elif fs.startswith("fuse"):
        cmd = [["fusermount3", "-u", mp], ["fusermount", "-u", mp]]
    else:
        cmd = [["umount", mp]]
    err = ""
    for c in cmd:
        if not shutil.which(c[0]):
            continue
        r = subprocess.run(c, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        if r.returncode == 0:
            return
        err = r.stderr.strip()
    raise OSError(err or "could not disconnect")
