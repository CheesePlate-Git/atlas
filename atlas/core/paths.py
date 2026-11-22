import os


def data_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    d = os.path.join(base, "atlas-files")
    os.makedirs(d, exist_ok=True)
    return d


def home() -> str:
    return os.path.expanduser("~")
