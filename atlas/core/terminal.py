"""Open a terminal in a folder, and build shell commands for the selection."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess

# name, args to start in a folder (cwd is set too), args that run a command (followed by the argv)
TERMINALS = [
    ("kitty", ["--directory", "{dir}"], []),
    ("alacritty", ["--working-directory", "{dir}"], ["-e"]),
    ("foot", ["-D", "{dir}"], []),
    ("wezterm", ["start", "--cwd", "{dir}"], ["--"]),
    ("ghostty", ["--working-directory={dir}"], ["-e"]),
    ("konsole", ["--workdir", "{dir}"], ["-e"]),
    ("gnome-terminal", ["--working-directory={dir}"], ["--"]),
    ("xfce4-terminal", ["--working-directory", "{dir}"], ["-x"]),
    ("xterm", [], ["-e"]),
]


def find() -> tuple[str, list[str], list[str]] | None:
    """The terminal to use: $TERMINAL if it is one we know (or any program), else the first one installed."""
    env = os.environ.get("TERMINAL", "").strip()
    if env:
        prog = shlex.split(env)[0]
        for name, start, run in TERMINALS:
            if os.path.basename(prog) == name and shutil.which(prog):
                return shutil.which(prog), start, run
        if shutil.which(prog):
            return shutil.which(prog), [], ["-e"]
    for name, start, run in TERMINALS:
        exe = shutil.which(name)
        if exe:
            return exe, start, run
    return None


def argv(folder: str, command: list[str] | None = None) -> list[str] | None:
    t = find()
    if t is None:
        return None
    exe, start, run = t
    out = [exe] + [a.replace("{dir}", folder) for a in start]
    if command:
        out += run + command
    return out


def open_in(folder: str, command: list[str] | None = None) -> bool:
    cmd = argv(folder, command)
    if cmd is None:
        return False
    try:
        subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def expand(command: str, paths: list[str], folder: str) -> str:
    """{} → the selected paths (quoted), {n} → their names, {dir} → the folder. Without any of them the
    command runs as typed."""
    quoted = " ".join(shlex.quote(p) for p in paths)
    names = " ".join(shlex.quote(os.path.basename(p.rstrip("/"))) for p in paths)
    return command.replace("{}", quoted).replace("{n}", names).replace("{dir}", shlex.quote(folder))
