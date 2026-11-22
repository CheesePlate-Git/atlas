"""Desktop integration: launcher entry, default file manager (inode/directory) and FileManager1 D-Bus."""
from __future__ import annotations

import os
import shutil
import subprocess

APP_ID = "atlas-files"
DESKTOP_ID = APP_ID + ".desktop"


def project_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _apps_dir() -> str:
    d = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "applications")
    os.makedirs(d, exist_ok=True)
    return d


def _dbus_file() -> str:
    d = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "dbus-1", "services")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "org.freedesktop.FileManager1.service")


def write_desktop_entry() -> str:
    root = project_dir()
    path = os.path.join(_apps_dir(), DESKTOP_ID)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"""[Desktop Entry]
Type=Application
Name=Atlas
GenericName=File Manager
Comment=Disk map, cleanup, duplicates, download sorting and malware scan
Exec={root}/atlas.sh %U
Icon={root}/atlas/assets/atlas.svg
Terminal=false
StartupWMClass={APP_ID}
MimeType=inode/directory;
Categories=Utility;FileManager;System;
Keywords=files;folders;explorer;disk;cleanup;
""")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", _apps_dir()], capture_output=True)
    return path


def current_default() -> str | None:
    try:
        r = subprocess.run(["xdg-mime", "query", "default", "inode/directory"], capture_output=True, text=True, timeout=4)
        return r.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def dbus_registered() -> bool:
    p = _dbus_file()
    try:
        with open(p, encoding="utf-8") as fh:
            return "atlas" in fh.read()
    except OSError:
        return False


def is_default() -> bool:
    return current_default() == DESKTOP_ID and dbus_registered()


def make_default() -> list[str]:
    """Make Atlas the system file manager. Returns human-readable steps that succeeded."""
    done = []
    write_desktop_entry()
    done.append("launcher entry")
    r = subprocess.run(["xdg-mime", "default", DESKTOP_ID, "inode/directory"], capture_output=True)
    if r.returncode == 0:
        done.append("opens folders")
    with open(_dbus_file(), "w", encoding="utf-8") as fh:
        fh.write(f"[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec={project_dir()}/atlas.sh --dbus\n")
    done.append("\"Show in folder\" from other apps")
    return done


def restore_default(previous: str | None):
    """Undo make_default: give folders back to the previous app and drop the D-Bus override."""
    if previous and previous != DESKTOP_ID:
        subprocess.run(["xdg-mime", "default", previous, "inode/directory"], capture_output=True)
    try:
        if dbus_registered():
            os.remove(_dbus_file())
    except OSError:
        pass
