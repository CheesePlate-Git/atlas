"""Create new files: built-in starters and the user's ~/Templates."""
from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass

from .organizer import unique_path, xdg_dirs


@dataclass
class Starter:
    key: str          # menu accelerator letter
    title: str
    name: str         # default file name
    icon: str
    content: str = ""
    executable: bool = False


STARTERS = [
    Starter("T", "Text File", "New Text File.txt", "doc"),
    Starter("M", "Markdown", "New Note.md", "doc", "# New Note\n\n"),
    Starter("P", "Python Script", "new_script.py", "code",
            "#!/usr/bin/env python3\n\n\ndef main():\n    pass\n\n\nif __name__ == \"__main__\":\n    main()\n",
            executable=True),
    Starter("S", "Shell Script", "new_script.sh", "code", "#!/usr/bin/env bash\nset -euo pipefail\n\n",
            executable=True),
    Starter("H", "HTML Page", "index.html", "code",
            "<!doctype html>\n<html lang=\"en\">\n<head>\n  <meta charset=\"utf-8\">\n"
            "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            "  <title>New Page</title>\n</head>\n<body>\n\n</body>\n</html>\n"),
    Starter("J", "JSON", "data.json", "code", "{\n}\n"),
    Starter("E", "Empty File", "New File", "file"),
]


def templates_dir() -> str:
    return xdg_dirs().get("XDG_TEMPLATES_DIR") or os.path.expanduser("~/Templates")


def user_templates() -> list[str]:
    """Files in ~/Templates (like Dolphin/Nautilus "Create New" templates)."""
    d = templates_dir()
    try:
        names = sorted(n for n in os.listdir(d) if not n.startswith("."))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(d, n)
        if os.path.isfile(p) and os.path.realpath(d) != os.path.realpath(os.path.expanduser("~")):
            out.append(p)
    return out[:20]


def create(folder: str, starter: Starter | None = None, template: str | None = None) -> str:
    """Create a new file in `folder` (never overwrites) and return its path."""
    if template:
        path = unique_path(os.path.join(folder, os.path.basename(template)))
        shutil.copyfile(template, path)
        return path
    s = starter or STARTERS[0]
    path = unique_path(os.path.join(folder, s.name))
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(s.content)
    if s.executable:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path
