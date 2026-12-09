"""Code graphs of a folder, built by the external `graphify` tool from the source code alone (no LLM).

The output goes to ~/.cache/atlas-files/graphify/<hash of the folder>/graphify-out/, never into the folder itself.
A graphify-out/ the project already has (made by graphify itself) is shown too; the newer of the two wins.
Atlas only reads graph.json: nodes are files, classes and functions (each with its source file and line),
links are imports, calls, inheritance … between them."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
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


def _mtime(f: str) -> float:
    try:
        return os.path.getmtime(f)
    except OSError:
        return -1.0


def graph_dir(root: str) -> str:
    """root's graphify-out: Atlas's cached one or the project's own, whichever was built last."""
    mine = os.path.join(out_dir(root), "graphify-out")
    own = os.path.join(root, "graphify-out")
    return own if _mtime(os.path.join(own, "graph.json")) > _mtime(os.path.join(mine, "graph.json")) else mine


def graph_file(root: str) -> str:
    return os.path.join(graph_dir(root), "graph.json")


def html_file(root: str) -> str:
    return os.path.join(graph_dir(root), "graph.html")


def report_file(root: str) -> str:
    return os.path.join(graph_dir(root), "GRAPH_REPORT.md")


def find_root(path: str) -> str | None:
    """The innermost folder at or above path that has a graph."""
    p = os.path.abspath(path)
    while True:
        if os.path.isfile(os.path.join(p, "graphify-out", "graph.json")) or \
                os.path.isfile(os.path.join(out_dir(p), "graphify-out", "graph.json")):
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
    if code and rc != 0:
        raise RuntimeError(_last_line(log))
    gf = os.path.join(out, "graphify-out", "graph.json")
    extra = add_other_languages(root, gf, code > 0)
    code += extra
    if code == 0:
        return {"code": 0, "skipped": skipped}
    rc, log = _run(["graphify", "cluster-only", out, "--no-label"], cancel)
    if rc != 0:
        raise RuntimeError(_last_line(log))
    g = _read(os.path.join(out, "graphify-out", "graph.json"), root)
    return {"code": code, "skipped": skipped, "nodes": g.n_nodes if g else 0, "edges": g.n_edges if g else 0}


# ------------------------------------------------------------ languages graphify can't read
# Monkey C (Garmin Connect IQ): classes, modules and functions, and which file uses which, from a light scan.

SKIP_DIRS = {"bin", "build", "node_modules", "graphify-out", "__pycache__", "gen"}
_MC_DEF = re.compile(r"^\s*(?:\(:\w+\)\s*)?(?:(?:public|private|protected|static|hidden)\s+)*"
                     r"(class|module|function)\s+(\w+)(?:\s+extends\s+([\w.]+))?")
_MC_NOISE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', re.S)


def _monkeyc(text: str):
    """(definitions [(kind, name, line, extends, top-level)], code without comments and strings)."""
    defs, depth = [], 0
    for i, line in enumerate(text.splitlines(), 1):
        code = _MC_NOISE.sub("", line)
        m = _MC_DEF.match(code)
        if m:
            defs.append((m.group(1), m.group(2), i, (m.group(3) or "").split(".")[-1], depth == 0))
        depth += code.count("{") - code.count("}")
    return defs, _MC_NOISE.sub(" ", text)


def add_other_languages(root: str, graph_json: str, have_graph: bool) -> int:
    """Add Monkey C files below root to graphify's graph.json (creating it if graphify found no code).
    Returns how many files were added."""
    files = []
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x not in SKIP_DIRS]
        files += [os.path.join(d, n) for n in names if n.endswith(".mc")]
    if not files:
        return 0
    if have_graph:
        with open(graph_json, encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        data = {"directed": False, "multigraph": False, "graph": {}, "nodes": [], "links": [], "hyperedges": []}
    parsed = {}
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                parsed[os.path.relpath(f, root)] = _monkeyc(fh.read())
        except OSError:
            pass
    owners: dict[str, list[str]] = defaultdict(list)      # top-level name -> files defining it
    for rel, (defs, _) in parsed.items():
        for kind, name, line, ext, top in defs:
            if top:
                owners[name].append(rel)

    def fid(rel):
        return "monkeyc:" + rel

    def owner(name, rel):           # the definition nearest to the file using it (same app before another)
        cands = [o for o in owners.get(name, ()) if o != rel]
        return max(cands, key=lambda o: len(os.path.commonpath([o, rel]))) if cands else None

    nodes, links = data["nodes"], data["links"]
    for rel, (defs, code) in parsed.items():
        nodes.append({"id": fid(rel), "label": os.path.basename(rel), "file_type": "code",
                      "source_file": rel, "source_location": "L1", "norm_label": os.path.basename(rel).lower()})
        for kind, name, line, ext, top in defs:
            sid = f"{fid(rel)}:{name}:{line}"
            nodes.append({"id": sid, "label": name + ("()" if kind == "function" else ""), "file_type": "code",
                          "source_file": rel, "source_location": f"L{line}", "norm_label": name.lower()})
            links.append({"source": fid(rel), "target": sid, "relation": "contains"})
            o = owner(ext, rel) if ext else None
            if o:
                links.append({"source": sid, "target": fid(o), "relation": "inherits"})
        for m in re.finditer(r"(\bnew\s+)?\b([A-Za-z_]\w*)\b(\s*[.(])?", code):
            o = owner(m.group(2), rel)
            if o:
                rel_kind = "calls" if m.group(1) or (m.group(3) or "").strip() in ("(", ".") else "uses"
                links.append({"source": fid(rel), "target": fid(o), "relation": rel_kind})
    os.makedirs(os.path.dirname(graph_json), exist_ok=True)
    with open(graph_json, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return len(parsed)


def layout(files: list[str], links: dict[str, Counter], seed: str) -> dict[str, tuple[float, float]]:
    """Force-directed positions in 0..1 (Fruchterman-Reingold; repulsion only between nearby files, via a grid,
    so it stays fast for large projects). Same graph, same picture."""
    n = len(files)
    if n == 0:
        return {}
    rnd = random.Random(seed)
    idx = {p: i for i, p in enumerate(files)}
    x = [rnd.random() for _ in files]
    y = [rnd.random() for _ in files]
    edges = [(idx[a], idx[b], 1 + math.log(w)) for a in files for b, w in links.get(a, {}).items()
             if b in idx and a < b]
    k = math.sqrt(1.0 / n)
    cell = 2 * k
    t = 0.1
    steps = max(50, min(120, 60000 // n))      # fewer rounds for big projects
    for step in range(steps):
        dx = [0.0] * n
        dy = [0.0] * n
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i in range(n):
            grid[(int(x[i] / cell), int(y[i] / cell))].append(i)
        for (gx, gy), members in grid.items():
            near = [j for ox in (-1, 0, 1) for oy in (-1, 0, 1) for j in grid.get((gx + ox, gy + oy), ())]
            for i in members:
                xi, yi = x[i], y[i]
                fx = fy = 0.0
                for j in near:
                    if j != i:
                        ex, ey = xi - x[j], yi - y[j]
                        d2 = ex * ex + ey * ey or 1e-9
                        if d2 < cell * cell:
                            f = k * k / d2
                            fx += ex * f
                            fy += ey * f
                dx[i] += fx
                dy[i] += fy
        for i, j, w in edges:
            ex, ey = x[i] - x[j], y[i] - y[j]
            d = math.sqrt(ex * ex + ey * ey) or 1e-9
            f = d * w / k
            dx[i] -= ex * f
            dy[i] -= ey * f
            dx[j] += ex * f
            dy[j] += ey * f
        for i in range(n):                  # a little gravity keeps loose files from drifting off
            dx[i] += (0.5 - x[i]) * 0.1 * n * k
            dy[i] += (0.5 - y[i]) * 0.1 * n * k
            d = math.sqrt(dx[i] * dx[i] + dy[i] * dy[i]) or 1e-9
            m = min(d, t) / d
            x[i] += dx[i] * m
            y[i] += dy[i] * m
        t = 0.1 * (1 - (step + 1) / steps) + 0.002
    x0, x1, y0, y1 = min(x), max(x), min(y), max(y)
    sx, sy = (x1 - x0) or 1, (y1 - y0) or 1
    return {p: ((x[i] - x0) / sx, (y[i] - y0) / sy) for p, i in idx.items()}


class CodeGraph:
    """graph.json folded to what a file manager needs: which files are linked, and where each symbol is."""

    def __init__(self, root: str, data: dict):
        self.root = root
        nodes, links = data.get("nodes", []), data.get("links", [])
        self.n_nodes, self.n_edges = len(nodes), len(links)
        file_of: dict[str, str] = {}
        self.size: Counter = Counter()                       # file -> number of nodes in it
        comm: dict[str, Counter] = defaultdict(Counter)
        self.symbols: list[tuple[str, str, int]] = []      # (label, absolute path, line)
        for n in nodes:
            f = n.get("source_file")
            if not f:
                continue
            path = os.path.join(root, f)
            file_of[n["id"]] = path
            self.size[path] += 1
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

        self.positions: dict[str, tuple[float, float]] | None = None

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


def _read(f: str, root: str) -> CodeGraph | None:
    try:
        with open(f, encoding="utf-8") as fh:
            return CodeGraph(root, json.load(fh))
    except (OSError, ValueError):
        return None


def load(root: str) -> CodeGraph | None:
    """The graph of root (re-read only when graph.json changed)."""
    f = graph_file(root)
    mtime = _mtime(f)
    if mtime < 0:
        return None
    hit = _loaded.get(f)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    g = _read(f, root)
    if g is None:
        return None
    _loaded[f] = (mtime, g)
    return g


def positions(g: CodeGraph, compute: bool = True) -> dict[str, tuple[float, float]] | None:
    """g's force layout, cached beside Atlas's copy of the graph so it's computed once per build
    (None if it isn't and compute is off). Slow on big graphs the first time: compute in a worker thread."""
    if g.positions is not None:
        return g.positions
    f = graph_file(g.root)
    stamp = f"{f}:{_mtime(f)}"
    cache = os.path.join(out_dir(g.root), "layout.json")
    try:
        with open(cache, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("stamp") == stamp:
            g.positions = {os.path.join(g.root, p): tuple(xy) for p, xy in data["pos"].items()}
            return g.positions
    except (OSError, ValueError, KeyError):
        pass
    if not compute:
        return None
    files = sorted(g.community)
    g.positions = layout(files, g.links, stamp)
    try:
        os.makedirs(out_dir(g.root), exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"stamp": stamp, "pos": {os.path.relpath(p, g.root): xy for p, xy in g.positions.items()}}, fh)
    except OSError:
        pass
    return g.positions


def for_path(path: str) -> CodeGraph | None:
    root = find_root(path)
    return load(root) if root else None
