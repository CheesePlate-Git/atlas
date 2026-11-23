"""Atlas – a keyboard-driven file manager with disk map, cleanup tools and malware scan.

Usage:
    python3 -m atlas [PATH|URI]         open Atlas (reuses a running window), optionally at PATH
    python3 -m atlas --sort-downloads   sort the Downloads folder once and exit (for cron/systemd timers)
    python3 -m atlas --install          add Atlas to the app launcher
    python3 -m atlas --make-default     make Atlas the default file manager (folders + "show in folder")
"""
import os
import sys


def main():
    args = sys.argv[1:]
    if args and args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args and args[0] == "--sort-downloads":
        from .core import organizer
        src = args[1] if len(args) > 1 else organizer.downloads_dir()
        done = organizer.apply(organizer.plan(src))
        for s, d in done:
            print(f"{s} -> {d}")
        print(f"{len(done)} file(s) sorted.")
        return 0

    if args and args[0] in ("--install", "--make-default"):
        from .core import integration
        if args[0] == "--install":
            print("Installed", integration.write_desktop_entry())
            return 0
        from PySide6.QtCore import QSettings
        prev = integration.current_default()
        if prev and prev != integration.DESKTOP_ID:
            QSettings("atlas-files", "atlas").setValue("previous_file_manager", prev)
        print("Atlas is now the default file manager:", ", ".join(integration.make_default()))
        return 0

    paths = [a for a in args if not a.startswith("--")]

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from .ui import ipc
    target = ipc.to_path(paths[0]) if paths else None

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Atlas")
    app.setOrganizationName("atlas-files")
    app.setDesktopFileName(ipc.APP_ID)

    # Already running? Hand over the request and bring that window to the front.
    if ipc.send_to_running({"open": target}):
        ipc.focus_window()
        return 0

    from .ui import icons, theme
    theme.setup(app)
    app.setWindowIcon(icons.app_icon())

    from .ui.mainwindow import MainWindow
    win = MainWindow(target)
    server = ipc.IpcServer(app)
    server.request.connect(win.handle_request)
    ipc.register_dbus(win.handle_request)
    win.show()
    code = app.exec()
    from .ui.widgets import shutdown
    if not shutdown():
        os._exit(code)  # a worker is stuck in a slow file system call – don't wait for it
    return code


if __name__ == "__main__":
    sys.exit(main())
