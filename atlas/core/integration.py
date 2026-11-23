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


# ---------------------------------------------------------------------------- file picker (xdg-desktop-portal)
PORTAL_NAME = "org.freedesktop.impl.portal.desktop.atlas"
PICKER_LINE = "org.freedesktop.impl.portal.FileChooser=atlas"


def _data_home() -> str:
    return os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))


def _portal_service_file() -> str:
    return os.path.join(_data_home(), "dbus-1", "services", PORTAL_NAME + ".service")


def _portal_file() -> str:
    return os.path.join(_data_home(), "xdg-desktop-portal", "portals", "atlas.portal")


def _portal_conf() -> tuple[str, str]:
    """(user config file, system file it starts from) for the current desktop, e.g. hyprland-portals.conf."""
    desk = (os.environ.get("XDG_CURRENT_DESKTOP", "") or "").split(":")[0].lower()
    name = f"{desk}-portals.conf" if desk else "portals.conf"
    cfg = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "xdg-desktop-portal")
    return os.path.join(cfg, name), os.path.join("/usr/share/xdg-desktop-portal", name)


def picker_enabled() -> bool:
    conf, _ = _portal_conf()
    try:
        with open(conf, encoding="utf-8") as fh:
            return any(l.strip() == PICKER_LINE for l in fh) and os.path.exists(_portal_file())
    except OSError:
        return False


def _write_portal_files():
    os.makedirs(os.path.dirname(_portal_service_file()), exist_ok=True)
    with open(_portal_service_file(), "w", encoding="utf-8") as fh:
        fh.write(f"[D-BUS Service]\nName={PORTAL_NAME}\nExec={project_dir()}/atlas.sh --portal\n")
    os.makedirs(os.path.dirname(_portal_file()), exist_ok=True)
    with open(_portal_file(), "w", encoding="utf-8") as fh:
        fh.write(f"[portal]\nDBusName={PORTAL_NAME}\nInterfaces=org.freedesktop.impl.portal.FileChooser\n")


def _restart_portal():
    for cmd in (["busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                 "ReloadConfig"],
                ["systemctl", "--user", "restart", "xdg-desktop-portal.service"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def enable_picker():
    """Other apps' "Open / Save / Select Folder" dialogs open Atlas's picker (see atlas/portal.py)."""
    _write_portal_files()
    conf, system = _portal_conf()
    lines = []
    if os.path.exists(conf):
        with open(conf, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    elif os.path.exists(system):
        with open(system, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    lines = [l for l in lines if not l.strip().startswith("org.freedesktop.impl.portal.FileChooser=")]
    if not any(l.strip() == "[preferred]" for l in lines):
        lines = ["[preferred]", "default=gtk"] + lines
    i = next(i for i, l in enumerate(lines) if l.strip() == "[preferred]")
    lines.insert(i + 1, PICKER_LINE)
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    with open(conf, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    _restart_portal()


def disable_picker():
    conf, _ = _portal_conf()
    try:
        with open(conf, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write("\n".join(l for l in lines if l.strip() != PICKER_LINE) + "\n")
    except OSError:
        pass
    _restart_portal()


def refresh_paths():
    """After Atlas was moved to another folder: point the launcher and D-Bus files that exist to the new place."""
    root = project_dir()
    desk = os.path.join(_apps_dir(), DESKTOP_ID)
    try:
        with open(desk, encoding="utf-8") as fh:
            if f"Exec={root}/atlas.sh" not in fh.read():
                write_desktop_entry()
    except OSError:
        pass
    for path, exec_line in ((_dbus_file(), f"Exec={root}/atlas.sh --dbus"),
                            (_portal_service_file(), f"Exec={root}/atlas.sh --portal")):
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        if "atlas.sh" in text and exec_line not in text:
            lines = [exec_line if l.startswith("Exec=") else l for l in text.splitlines()]
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
