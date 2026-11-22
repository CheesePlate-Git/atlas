"""Download sorting: plan, apply, undo."""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass

from . import fmt
from .paths import data_dir

TEMP_EXT = {".part", ".crdownload", ".tmp", ".download", ".opdownload", ".partial", ".!qb", ".aria2"}
UNDO_FILE = "sort_history.json"

XDG_FOR_CAT = {
    "Images": "XDG_PICTURES_DIR",
    "Videos": "XDG_VIDEOS_DIR",
    "Music": "XDG_MUSIC_DIR",
    "Documents": "XDG_DOCUMENTS_DIR",
}


def xdg_dirs() -> dict[str, str]:
    home = os.path.expanduser("~")
    res = {
        "XDG_DESKTOP_DIR": os.path.join(home, "Desktop"),
        "XDG_DOWNLOAD_DIR": os.path.join(home, "Downloads"),
        "XDG_DOCUMENTS_DIR": os.path.join(home, "Documents"),
        "XDG_MUSIC_DIR": os.path.join(home, "Music"),
        "XDG_PICTURES_DIR": os.path.join(home, "Pictures"),
        "XDG_VIDEOS_DIR": os.path.join(home, "Videos"),
    }
    cfg = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")), "user-dirs.dirs")
    try:
        with open(cfg, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip().strip('"').replace("$HOME", home)
                res[k.strip()] = v
    except OSError:
        pass
    return res


def downloads_dir() -> str:
    return xdg_dirs().get("XDG_DOWNLOAD_DIR", os.path.expanduser("~/Downloads"))


@dataclass
class Move:
    src: str
    dst: str
    category: str
    size: int


def plan(src_dir: str, use_xdg: bool = False, by_month: bool = False, min_age: float = 30.0) -> list[Move]:
    src_dir = os.path.abspath(os.path.expanduser(src_dir))
    xdg = xdg_dirs()
    category_names = set(fmt.CATEGORIES) | {fmt.OTHER}
    now = time.time()
    moves = []
    try:
        entries = sorted(os.scandir(src_dir), key=lambda e: e.name.lower())
    except OSError:
        return []
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        low = e.name.lower()
        if any(low.endswith(t) for t in TEMP_EXT):
            continue
        if now - st.st_mtime < min_age:
            continue  # probably still downloading
        cat = fmt.category(e.name)
        if cat in category_names and e.name in category_names:
            continue
        base = os.path.join(src_dir, cat)
        if use_xdg and cat in XDG_FOR_CAT:
            target = xdg.get(XDG_FOR_CAT[cat])
            if target and os.path.isdir(target):
                base = target
        if by_month:
            base = os.path.join(base, time.strftime("%Y-%m", time.localtime(st.st_mtime)))
        moves.append(Move(e.path, os.path.join(base, e.name), cat, st.st_blocks * 512))
    return moves


def unique_path(path: str) -> str:
    if not os.path.lexists(path):
        return path
    d, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    for s in fmt.DOUBLE_EXT:
        if name.lower().endswith(s):
            stem, ext = name[: -len(s)], name[-len(s):]
            break
    i = 1
    while True:
        cand = os.path.join(d, f"{stem} ({i}){ext}")
        if not os.path.lexists(cand):
            return cand
        i += 1


def apply(moves: list[Move]) -> list[tuple[str, str]]:
    done = []
    for m in moves:
        if not os.path.exists(m.src):
            continue
        try:
            os.makedirs(os.path.dirname(m.dst), exist_ok=True)
            dst = unique_path(m.dst)
            shutil.move(m.src, dst)
            done.append((m.src, dst))
        except OSError:
            continue
    if done:
        hist = _load_history()
        hist.append({"time": time.time(), "moves": done})
        _save_history(hist[-20:])
    return done


def undo_last() -> list[tuple[str, str]]:
    hist = _load_history()
    if not hist:
        return []
    entry = hist.pop()
    restored = []
    for src, dst in reversed(entry["moves"]):
        if os.path.exists(dst) and not os.path.exists(src):
            try:
                shutil.move(dst, src)
                restored.append((dst, src))
                # remove now-empty category / month folders
                d = os.path.dirname(dst)
                for _ in range(2):
                    if os.path.isdir(d) and not os.listdir(d) and d != os.path.dirname(src):
                        os.rmdir(d)
                        d = os.path.dirname(d)
            except OSError:
                pass
    _save_history(hist)
    return restored


def history_count() -> int:
    return len(_load_history())


def _hist_path():
    return os.path.join(data_dir(), UNDO_FILE)


def _load_history() -> list:
    try:
        with open(_hist_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def _save_history(h):
    with open(_hist_path(), "w", encoding="utf-8") as fh:
        json.dump(h, fh)
