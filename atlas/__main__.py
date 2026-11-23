"""Atlas – a keyboard-driven file manager with disk map, cleanup tools and malware scan.

Usage:
    python3 -m atlas [PATH|URI]         open an Atlas window (in the running Atlas, if there is one), optionally at PATH
    python3 -m atlas --sort-downloads   sort the Downloads folder once and exit (for cron/systemd timers)
    python3 -m atlas --install          add Atlas to the app launcher
    python3 -m atlas --make-default     make Atlas the default file manager (folders + "show in folder")
    python3 -m atlas --portal           run the file picker for other apps (started by D-Bus, see portal.py)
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

    if args and args[0] == "--portal":
        from .portal import main as portal_main
        return portal_main()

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

    # Already running? It opens another window (all windows live in one process, so they share
    # the discard pile, the history and the progress of copies).
    if ipc.send_to_running({"open": target, "new_window": True}):
        return 0

    from .ui import icons, theme
    theme.setup(app)
    app.setWindowIcon(icons.app_icon())

    from .ui.mainwindow import MainWindow, active_window

    def route(msg):
        if msg.get("new_window"):
            w = MainWindow(msg.get("open"), restore=False)
            last = active_window()
            if last is not None and last is not w:
                w.resize(last.size())
            w.show()
            w.raise_()
            w.activateWindow()
            return
        w = active_window()
        if w is not None:
            w.handle_request(msg)       # "show in folder" from other apps: a tab in the window used last

    win = MainWindow(target)
    from .core import integration
    try:
        integration.refresh_paths()     # Atlas may have been moved: keep the launcher and D-Bus files pointing here
    except OSError:
        pass
    server = ipc.IpcServer(app)
    server.request.connect(route)
    ipc.register_dbus(route)
    win.show()
    code = app.exec()
    from .ui.widgets import shutdown
    if not shutdown():
        os._exit(code)  # a worker is stuck in a slow file system call – don't wait for it
    return code


if __name__ == "__main__":
    sys.exit(main())
