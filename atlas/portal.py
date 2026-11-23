"""Atlas as the file picker of other apps: an xdg-desktop-portal FileChooser backend.

Apps that ask the portal for "Open File" / "Save As" / "Select Folder" (Chromium and Electron apps such as Claude,
Firefox, Flatpaks, Qt apps with the portal theme …) get Atlas's compact picker window (ui/picker.py) instead of
the GTK dialog. Started on demand by D-Bus (`atlas.sh --portal`), exits after a while without requests.
Switched on and off in Atlas → Settings → "File picker for other apps" (core/integration.py writes the files).
"""
from __future__ import annotations

import os
import sys
from urllib.parse import quote, unquote, urlparse

BUS_NAME = "org.freedesktop.impl.portal.desktop.atlas"
OBJ_PATH = "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.impl.portal.FileChooser"
REQUEST_IFACE = "org.freedesktop.impl.portal.Request"
IDLE_EXIT_MS = 10 * 60 * 1000


def _bytes_path(v) -> str:
    if v is None:
        return ""
    try:
        return bytes(bytearray(v)).rstrip(b"\0").decode("utf-8", "replace")
    except (TypeError, ValueError):
        return str(v)


def _uri(path: str) -> str:
    return "file://" + quote(path)


def _globs(filters) -> list[tuple[str, list[str]]]:
    """Portal filters a(sa(us)) – 0 = glob, 1 = MIME type – as (name, [glob, …])."""
    from PySide6.QtCore import QMimeDatabase
    db = QMimeDatabase()
    out = []
    for name, rules in filters or []:
        pats = []
        for kind, value in rules:
            if int(kind) == 0:
                pats.append(str(value))
            else:
                mt = db.mimeTypeForName(str(value))
                pats += [g for g in mt.globPatterns()] if mt.isValid() else []
                if str(value).endswith("/*"):   # e.g. image/*
                    top = str(value)[:-2]
                    for m in db.allMimeTypes():
                        if m.name().startswith(top + "/"):
                            pats += m.globPatterns()
        out.append((str(name), sorted(set(pats), key=pats.index) if pats else []))
    return out


def main() -> int:
    try:
        import dbus
        import dbus.service
        from dbus.mainloop.glib import DBusGMainLoop
    except ImportError:
        print("atlas --portal needs dbus-python (pacman -S python-dbus)", file=sys.stderr)
        return 1
    DBusGMainLoop(set_as_default=True)   # Qt runs the GLib main loop on Linux, so dbus-python's events get served

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Atlas")
    app.setOrganizationName("atlas-files")
    app.setDesktopFileName("atlas-files")
    app.setQuitOnLastWindowClosed(False)
    from .ui import icons, theme
    theme.setup(app)
    app.setWindowIcon(icons.app_icon())
    from .ui.picker import Picker

    bus = dbus.SessionBus()
    open_pickers: dict[str, Picker] = {}
    idle = QTimer(singleShot=True, interval=IDLE_EXIT_MS)
    idle.timeout.connect(lambda: app.quit() if not open_pickers else None)
    idle.start()

    class Request(dbus.service.Object):
        """The handle the portal gives every call: it can close our window when the app gives up."""

        def __init__(self, handle):
            super().__init__(bus, handle)
            self.handle = handle

        @dbus.service.method(REQUEST_IFACE, in_signature="", out_signature="")
        def Close(self):
            p = open_pickers.get(self.handle)
            if p is not None:
                p.cancel()

    class FileChooser(dbus.service.Object):
        def _run(self, mode, handle, app_id, title, options, ok):
            o = dict(options)
            filters = _globs(o.get("filters"))
            cur = o.get("current_filter")
            cur_i = 0
            if cur is not None and filters:
                cname = str(cur[0])
                cur_i = next((i for i, f in enumerate(filters) if f[0] == cname), 0)
            folder = _bytes_path(o.get("current_folder"))
            name = str(o.get("current_name", ""))
            cfile = _bytes_path(o.get("current_file"))
            if cfile:
                folder = folder or os.path.dirname(cfile)
                name = name or os.path.basename(cfile)
            if mode == "open" and bool(o.get("directory", False)):
                mode = "folder"
            if not folder:
                from .ui.state import settings
                folder = settings().value(f"picker/app/{app_id or 'unknown'}", "")
            picker = Picker(mode, str(title), multiple=bool(o.get("multiple", False)),
                            accept_label=str(o.get("accept_label", "")), filters=filters, current_filter=cur_i,
                            folder=folder, name=name)
            req = Request(handle) if handle else None
            open_pickers[str(handle)] = picker
            files = [_bytes_path(f) for f in o.get("files", [])] if mode == "save_files" else []

            def done(paths, fidx):
                open_pickers.pop(str(handle), None)
                if req is not None:
                    try:
                        req.remove_from_connection()
                    except Exception:  # noqa: BLE001 - already gone
                        pass
                idle.start()
                if not paths:
                    ok(dbus.UInt32(1), dbus.Dictionary({}, signature="sv"))
                    return
                if mode == "save_files":
                    paths = [os.path.join(paths[0], os.path.basename(f)) for f in files]
                from .ui.state import settings
                first = paths[0] if mode == "folder" else os.path.dirname(paths[0])
                settings().setValue(f"picker/app/{app_id or 'unknown'}", first)
                res = {"uris": dbus.Array([_uri(p) for p in paths], signature="s"),
                       "choices": dbus.Array([], signature="(ss)")}
                if filters and 0 <= fidx < len(filters):
                    raw = list(o.get("filters"))[fidx]
                    res["current_filter"] = dbus.Struct((raw[0], raw[1]), signature="sa(us)")
                ok(dbus.UInt32(0), dbus.Dictionary(res, signature="sv"))

            picker.finished.connect(done)
            idle.stop()
            picker.show()
            picker.raise_()
            picker.activateWindow()
            if os.environ.get("ATLAS_PICKER_AUTOTEST"):            # tests: pick right away
                QTimer.singleShot(200, lambda: getattr(picker, os.environ["ATLAS_PICKER_AUTOTEST"])())

        @dbus.service.method(IFACE, in_signature="osssa{sv}", out_signature="ua{sv}",
                             async_callbacks=("ok", "err"))
        def OpenFile(self, handle, app_id, parent_window, title, options, ok, err):
            self._run("open", handle, str(app_id), title, options, ok)

        @dbus.service.method(IFACE, in_signature="osssa{sv}", out_signature="ua{sv}",
                             async_callbacks=("ok", "err"))
        def SaveFile(self, handle, app_id, parent_window, title, options, ok, err):
            self._run("save", handle, str(app_id), title, options, ok)

        @dbus.service.method(IFACE, in_signature="osssa{sv}", out_signature="ua{sv}",
                             async_callbacks=("ok", "err"))
        def SaveFiles(self, handle, app_id, parent_window, title, options, ok, err):
            self._run("save_files", handle, str(app_id), title, options, ok)

    name = dbus.service.BusName(BUS_NAME, bus, do_not_queue=True)  # noqa: F841 - keeps the name
    chooser = FileChooser(bus, OBJ_PATH)  # noqa: F841
    return app.exec()


def to_path(uri: str) -> str:
    return unquote(urlparse(uri).path) if uri.startswith("file://") else uri
