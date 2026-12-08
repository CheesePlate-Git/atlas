"""Installed applications (.desktop files), default apps per MIME type, launching."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field


@dataclass
class App:
    id: str            # desktop file id, e.g. org.kde.okular.desktop
    path: str          # full path of the .desktop file
    name: str
    exec: str
    icon: str = ""
    mimes: list = field(default_factory=list)
    terminal: bool = False
    comment: str = ""


def data_dirs() -> list[str]:
    home = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    rest = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
    extra = [os.path.expanduser("~/.local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share"]
    out = []
    for d in [home] + rest + extra:
        if d and d not in out:
            out.append(d)
    return out


def _parse(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    entry = {}
    in_main = False
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_main = line == "[Desktop Entry]"
            continue
        if in_main and "=" in line:
            k, v = line.split("=", 1)
            entry.setdefault(k.strip(), v.strip())
    return entry


_cache: dict[str, App] | None = None


def all_apps(refresh: bool = False) -> dict[str, App]:
    """All visible applications, keyed by desktop file id (first data dir wins)."""
    global _cache
    if _cache is not None and not refresh:
        return _cache
    apps: dict[str, App] = {}
    hidden: set[str] = set()
    for d in data_dirs():
        base = os.path.join(d, "applications")
        if not os.path.isdir(base):
            continue
        for root, _dirs, files in os.walk(base):
            for fn in files:
                if not fn.endswith(".desktop"):
                    continue
                full = os.path.join(root, fn)
                did = os.path.relpath(full, base).replace(os.sep, "-")
                if did in apps or did in hidden:
                    continue
                e = _parse(full)
                if not e or e.get("Type") != "Application" or not e.get("Exec"):
                    continue
                if e.get("Hidden", "").lower() == "true":
                    hidden.add(did)
                    continue
                if e.get("NoDisplay", "").lower() == "true":
                    # still usable for its MIME types (many handlers are NoDisplay), but marked
                    pass
                apps[did] = App(
                    id=did, path=full, name=e.get("Name", did[:-8]), exec=e["Exec"], icon=e.get("Icon", ""),
                    mimes=[m for m in e.get("MimeType", "").split(";") if m],
                    terminal=e.get("Terminal", "").lower() == "true", comment=e.get("Comment", ""))
                if e.get("NoDisplay", "").lower() == "true":
                    apps[did].comment = "\x00nodisplay"
    _cache = apps
    return apps


def visible(app: App) -> bool:
    return app.comment != "\x00nodisplay"


def default_app(mime: str) -> str | None:
    if not shutil.which("xdg-mime"):
        return None
    try:
        r = subprocess.run(["xdg-mime", "query", "default", mime], capture_output=True, text=True, timeout=4)
        return r.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def set_default(app_id: str, mimes: list[str]) -> bool:
    try:
        r = subprocess.run(["xdg-mime", "default", app_id] + mimes, capture_output=True, timeout=6)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def apps_for(mimes: list[str]) -> list[App]:
    """Apps that declare one of the given MIME types (in order of the list)."""
    out = []
    seen = set()
    apps = all_apps()
    for m in mimes:
        for a in apps.values():
            if a.id not in seen and m in a.mimes:
                seen.add(a.id)
                out.append(a)
    return out


def from_file(path: str) -> App | None:
    """A .desktop file anywhere (e.g. on the desktop or in Downloads) as an App, if it describes an application."""
    e = _parse(path)
    if not e or e.get("Type", "Application") != "Application" or not e.get("Exec"):
        return None
    name = os.path.basename(path)
    return App(id=name, path=path, name=e.get("Name", name[:-8]), exec=e["Exec"], icon=e.get("Icon", ""),
               terminal=e.get("Terminal", "").lower() == "true")


def exec_args(app: App, paths: list[str]) -> list[str] | None:
    """The Exec line as argv, with the field codes expanded (None if it can't be parsed)."""
    import shlex
    try:
        parts = shlex.split(app.exec)
    except ValueError:
        return None
    args = []
    for p in parts:
        if p in ("%f", "%u"):
            if paths:
                args.append(paths[0])
        elif p in ("%F", "%U"):
            args.extend(paths)
        elif p in ("%i", "%c", "%k"):
            continue
        else:
            args.append(p.replace("%%", "%"))
    return args


def launch(app: App, paths: list[str]) -> bool:
    """Launch an app with files. Uses `gio launch`, which handles Exec field codes."""
    if shutil.which("gio"):
        try:
            subprocess.Popen(["gio", "launch", app.path] + paths, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except OSError:
            pass
    # fallback: expand the Exec line ourselves
    args = exec_args(app, paths)
    if not args:
        return False
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False
