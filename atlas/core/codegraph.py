"""Code graphs of a folder, built by the external `graphify` tool from the source code alone (no LLM).

The output goes to ~/.cache/atlas-files/graphify/<hash of the folder>/graphify-out/, never into the folder itself.
Atlas only reads graph.json: nodes are files, classes and functions (each with its source file and line),
links are imports, calls, inheritance … between them."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
from collections import Counter, defaultdict

from .model import Cancelled

CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "atlas-files", "graphify")


def available() -> bool:
    return shutil.which("graphify") is not None


def out_dir(root: str) -> str:
    return os.path.join(CACHE, hashlib.sha1(os.path.abspath(root).encode()).hexdigest()[:16])


def graph_file(root: str) -> str:
    return os.path.join(out_dir(root), "graphify-out", "graph.json")


def html_file(root: str) -> str:
    return os.path.join(out_dir(root), "graphify-out", "graph.html")


def report_file(root: str) -> str:
    return os.path.join(out_dir(root), "graphify-out", "GRAPH_REPORT.md")


def find_root(path: str) -> str | None:
    """The innermost folder at or above path that has a graph."""
    p = os.path.abspath(path)
    while True:
        if os.path.isfile(graph_file(p)):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


def _run(args: list[str], cancel) -> tuple[int, str]:
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, start_new_session=True)
    while True:
        try:
            out, _ = proc.communicate(timeout=0.2)
            return proc.returncode, out
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                os.killpg(proc.pid, signal.SIGTERM)
                proc.communicate()
                raise Cancelled from None


def _last_line(log: str) -> str:
    lines = [l for l in log.splitlines() if l.strip()]
    return lines[-1].strip() if lines else "graphify failed"


def build(root: str, progress=None, cancel=None) -> dict:
    """Build (or rebuild) the graph of root. {"code": n code files, "skipped": n other files, "nodes", "edges"};
    code == 0 means there was nothing to build."""
    out = out_dir(root)
    os.makedirs(out, exist_ok=True)
    rc, log = _run(["graphify", "extract", root, "--code-only", "--force", "--out", out], cancel)
    m = re.search(r"skipping (\d+) non-code", log)
    skipped = int(m.group(1)) if m else 0
    m = re.search(r"found (\d+) code", log)
    code = int(m.group(1)) if m else 0
    if code == 0:
        return {"code": 0, "skipped": skipped}
    if rc != 0:
        raise RuntimeError(_last_line(log))
    rc, log = _run(["graphify", "cluster-only", out, "--no-label"], cancel)
    if rc != 0:
        raise RuntimeError(_last_line(log))
    g = load(root)
    return {"code": code, "skipped": skipped, "nodes": g.n_nodes if g else 0, "edges": g.n_edges if g else 0}


class CodeGraph:
    """graph.json folded to what a file manager needs: which files are linked, and where each symbol is."""

    def __init__(self, root: str, data: dict):
        self.root = root
        nodes, links = data.get("nodes", []), data.get("links", [])
        self.n_nodes, self.n_edges = len(nodes), len(links)
        file_of: dict[str, str] = {}
        comm: dict[str, Counter] = defaultdict(Counter)
        self.symbols: list[tuple[str, str, int]] = []      # (label, absolute path, line)
        for n in nodes:
            f = n.get("source_file")
            if not f:
                continue
            path = os.path.join(root, f)
            file_of[n["id"]] = path
            comm[path][n.get("community")] += 1
            if n.get("file_type") == "code" and n.get("label") != os.path.basename(f):
                loc = n.get("source_location") or ""
                self.symbols.append((n.get("label", ""), path, int(loc[1:]) if loc[1:].isdigit() else 0))
        self.community = {p: c.most_common(1)[0][0] for p, c in comm.items()}
        self.links: dict[str, Counter] = defaultdict(Counter)              # file -> other file -> n links
        self.relations: dict[tuple[str, str], Counter] = defaultdict(Counter)
        for l in links:
            a, b = file_of.get(l.get("source")), file_of.get(l.get("target"))
            if a and b and a != b:
                self.links[a][b] += 1
                self.links[b][a] += 1
                self.relations[(a, b) if a < b else (b, a)][l.get("relation", "")] += 1

    def has(self, path: str) -> bool:
        return path in self.community

    def connected(self, path: str, limit: int = 0) -> list[tuple[str, int]]:
        """Files linked to path, most links first."""
        items = self.links.get(path, Counter()).most_common()
        return items[:limit] if limit else items

    def relation_text(self, a: str, b: str) -> str:
        """'4 calls · imports' for the links between two files."""
        rel = self.relations.get((a, b) if a < b else (b, a), Counter())
        return " · ".join(f"{n} {r}" if n > 1 else r for r, n in rel.most_common(3))

    def files_under(self, folder: str) -> list[str]:
        """The files at or below folder, best-connected first."""
        pre = folder.rstrip("/") + "/"
        files = [p for p in self.community if p.startswith(pre)]
        files.sort(key=lambda p: -sum(self.links.get(p, Counter()).values()))
        return files

    def search(self, query: str, limit: int = 60) -> list[tuple[str, str, int]]:
        q = query.lower()
        hits = [s for s in self.symbols if q in s[0].lower()]
        hits.sort(key=lambda s: (not s[0].lower().startswith(q), len(s[0])))
        return hits[:limit]


_loaded: dict[str, tuple[float, CodeGraph]] = {}


def load(root: str) -> CodeGraph | None:
    """The graph of root (re-read only when graph.json changed)."""
    f = graph_file(root)
    try:
        mtime = os.path.getmtime(f)
    except OSError:
        return None
    hit = _loaded.get(f)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    try:
        with open(f, encoding="utf-8") as fh:
            g = CodeGraph(root, json.load(fh))
    except (OSError, ValueError):
        return None
    _loaded[f] = (mtime, g)
    return g


def for_path(path: str) -> CodeGraph | None:
    root = find_root(path)
    return load(root) if root else None
