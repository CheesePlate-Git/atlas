"""Single instance (local socket), org.freedesktop.FileManager1 D-Bus service, window focusing."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from urllib.parse import unquote, urlparse

from PySide6.QtCore import ClassInfo, QObject, Signal, Slot
from PySide6.QtNetwork import QLocalServer, QLocalSocket

SERVER_NAME = f"atlas-files-{os.getuid()}"
APP_ID = "atlas-files"


def to_path(arg: str) -> str:
    """Accept plain paths and file:// URIs."""
    if arg.startswith("file://"):
        return unquote(urlparse(arg).path)
    return os.path.abspath(os.path.expanduser(arg))


def send_to_running(msg: dict) -> bool:
    """Hand a request to an already running Atlas. Returns False if none is running."""
    s = QLocalSocket()
    s.connectToServer(SERVER_NAME)
    if not s.waitForConnected(400):
        return False
    s.write((json.dumps(msg) + "\n").encode())
    s.flush()
    s.waitForBytesWritten(1000)
    s.disconnectFromServer()
    return True


def focus_window():
    """Raise the Atlas window (Wayland apps can't steal focus themselves; ask Hyprland)."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not shutil.which("hyprctl"):
        return
    for cmd in ([f'hl.dsp.focus({{ window = "class:^({APP_ID})$" }})'], ["focuswindow", f"class:^({APP_ID})$"]):
        try:
            r = subprocess.run(["hyprctl", "dispatch", *cmd], capture_output=True, text=True, timeout=2)
            if r.returncode == 0 and "error" not in (r.stdout + r.stderr).lower():
                return
        except (OSError, subprocess.TimeoutExpired):
            return


class IpcServer(QObject):
    request = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        QLocalServer.removeServer(SERVER_NAME)  # stale socket from a crash
        self.ok = self.server.listen(SERVER_NAME)
        self.server.newConnection.connect(self._accept)

    def _accept(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))

    def _read(self, sock):
        while sock.canReadLine():
            line = bytes(sock.readLine()).decode(errors="replace").strip()
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self.request.emit(msg)


@ClassInfo({"D-Bus Interface": "org.freedesktop.FileManager1"})
class FileManager1(QObject):
    """Lets other apps ("Show in folder" in browsers, IDEs …) open Atlas."""

    request = Signal(dict)

    @Slot("QStringList", str)
    def ShowFolders(self, uris, startup_id):
        if uris:
            self.request.emit({"open": to_path(uris[0])})

    @Slot("QStringList", str)
    def ShowItems(self, uris, startup_id):
        if uris:
            self.request.emit({"open": to_path(uris[0])})

    @Slot("QStringList", str)
    def ShowItemProperties(self, uris, startup_id):
        if uris:
            self.request.emit({"open": to_path(uris[0])})


def register_dbus(handler) -> bool:
    try:
        from PySide6.QtDBus import QDBusConnection
    except ImportError:
        return False
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return False
    obj = FileManager1()
    obj.request.connect(handler)
    register_dbus.obj = obj  # keep alive
    if not bus.registerObject("/org/freedesktop/FileManager1", obj, QDBusConnection.ExportAllSlots):
        return False
    return bus.registerService("org.freedesktop.FileManager1")
