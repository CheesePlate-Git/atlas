"""Git operations for the Git panel: history with a graph, branches, remotes, staging, commits, stashes.

Everything shells out to `git` without prompts (GIT_TERMINAL_PROMPT=0, ssh in batch mode), so a missing
credential fails with a message instead of hanging."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field


class GitError(Exception):
    pass


def _env():
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}
    if "GIT_SSH_COMMAND" not in env:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return env


def run(root: str, *args, timeout=60, check=True, input=None) -> str:
    r = subprocess.run(["git", "-C", root, "-c", "core.quotePath=false", *args], capture_output=True,
                       timeout=timeout, env=_env(), input=input)
    out = r.stdout.decode("utf-8", "replace")
    if check and r.returncode != 0:
        err = (r.stderr.decode("utf-8", "replace").strip() or out.strip() or f"git {args[0]} failed")
        raise GitError(err)
    return out


# ------------------------------------------------------------------ history + graph
@dataclass
class Commit:
    hash: str
    parents: list
    author: str
    email: str
    time: int
    subject: str
    refs: list = field(default_factory=list)
    # graph layout
    col: int = 0
    top: list = field(default_factory=list)      # lane -> expected hash entering the row from above
    bottom: list = field(default_factory=list)   # lane -> expected hash leaving the row below
    merges: list = field(default_factory=list)   # lanes the extra parents go to

    @property
    def short(self):
        return self.hash[:8]


def log(root: str, limit=400, all_refs=True, path=None, progress=None, cancel=None) -> list[Commit]:
    args = ["log", f"--max-count={limit}", "--date-order",
            "--format=%H%x1f%P%x1f%an%x1f%ae%x1f%at%x1f%s%x1f%D%x1e"]
    if all_refs:
        args += ["--branches", "--remotes", "--tags", "HEAD"]
    if path:
        args += ["--", path]
    try:
        out = run(root, *args)
    except GitError as e:
        if "does not have any commits" in str(e) or "bad default revision" in str(e) or "unknown revision" in str(e):
            return []
        raise
    commits = []
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        f = rec.split("\x1f")
        if len(f) < 7:
            continue
        refs = [r.strip() for r in f[6].split(",") if r.strip()]
        commits.append(Commit(f[0], f[1].split() if f[1] else [], f[2], f[3], int(f[4] or 0), f[5], refs))
    layout(commits)
    return commits


def layout(commits: list[Commit]):
    """Assign graph lanes. Lanes stay in their column; a lane ends where branches join."""
    lanes: list = []
    known = {c.hash for c in commits}
    for c in commits:
        fresh = c.hash not in lanes          # a branch tip: nothing comes in from above
        if not fresh:
            col = lanes.index(c.hash)
        else:
            col = lanes.index(None) if None in lanes else len(lanes)
            if col == len(lanes):
                lanes.append(None)
            lanes[col] = c.hash
        c.col = col
        c.top = list(lanes)
        if fresh:
            c.top[col] = None
        for i, h in enumerate(lanes):
            if h == c.hash and i != col:
                lanes[i] = None
        parents = [p for p in c.parents if p in known] or []
        lanes[col] = parents[0] if parents else None
        c.merges = []
        for p in parents[1:]:
            if p in lanes:
                j = lanes.index(p)
            else:
                j = lanes.index(None) if None in lanes else len(lanes)
                if j == len(lanes):
                    lanes.append(None)
                lanes[j] = p
            c.merges.append(j)
        while lanes and lanes[-1] is None:
            lanes.pop()
        c.bottom = list(lanes)


def show(root: str, rev: str) -> str:
    return run(root, "show", "--stat", "--format=commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%B", "--date=local", rev)


def commit_files(root: str, rev: str) -> list[tuple[str, str]]:
    out = run(root, "show", "--name-status", "--format=", rev)
    res = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            res.append((parts[0][0], parts[-1]))
    return res


# ------------------------------------------------------------------ last commit per entry
@dataclass
class LastChange:
    hash: str
    time: int
    author: str
    subject: str


def last_changes(folder: str, names: list[str], max_commits=4000, progress=None, cancel=None) -> dict:
    """For each entry of `folder`: the newest commit that touched it (folders: anything inside)."""
    want = set(names)
    found: dict[str, LastChange] = {}
    cmd = ["git", "-C", folder, "-c", "core.quotePath=false", "log", f"--max-count={max_commits}", "--relative",
           "--name-only", "--no-renames", "--format=%x1e%H%x1f%at%x1f%an%x1f%s", "--", "."]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_env())
    cur = None
    try:
        for raw in p.stdout:
            if cancel is not None and cancel.is_set():
                break
            line = raw.decode("utf-8", "replace").rstrip("\n")
            if line.startswith("\x1e"):
                f = line[1:].split("\x1f")
                cur = LastChange(f[0], int(f[1] or 0), f[2], f[3] if len(f) > 3 else "") if len(f) >= 3 else None
                continue
            if not line or cur is None:
                continue
            top = line.split("/", 1)[0]
            if top in want and top not in found:
                found[top] = cur
                if len(found) == len(want):
                    break
    finally:
        p.kill()
        p.wait()
    return found


# ------------------------------------------------------------------ branches, remotes
@dataclass
class Branch:
    name: str
    remote: bool
    hash: str
    upstream: str
    track: str
    time: int
    subject: str
    current: bool = False


def branches(root: str) -> list[Branch]:
    out = run(root, "for-each-ref", "--sort=-committerdate",
              "--format=%(HEAD)%1f%(refname)%1f%(refname:short)%1f%(objectname:short)%1f%(upstream:short)%1f"
              "%(upstream:track)%1f%(committerdate:unix)%1f%(subject)", "refs/heads", "refs/remotes")
    res = []
    for line in out.splitlines():
        f = line.split("\x1f")
        if len(f) < 8 or f[1].endswith("/HEAD"):
            continue
        res.append(Branch(f[2], f[1].startswith("refs/remotes/"), f[3], f[4], f[5].strip("[]"), int(f[6] or 0),
                          f[7], f[0] == "*"))
    return res


def remotes(root: str) -> dict[str, str]:
    res = {}
    for line in run(root, "remote", "-v").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] not in res:
            res[parts[0]] = parts[1]
    return res


def web_url(url: str) -> str | None:
    """Browser URL for a remote (GitHub, GitLab, Codeberg, … in ssh or https form)."""
    url = url.strip()
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+?)(?:\.git)?/?$", url)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    m = re.match(r"^https?://(?:[^@/]+@)?([^/]+)/(.+?)(?:\.git)?/?$", url)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    return None


def current_branch(root: str) -> str:
    return run(root, "branch", "--show-current", check=False).strip()


def has_upstream(root: str) -> bool:
    return bool(run(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False).strip())


def switch(root: str, name: str, remote=False):
    if remote:
        local = name.split("/", 1)[1] if "/" in name else name
        existing = run(root, "branch", "--list", local).strip()
        if existing:
            return run(root, "switch", local)
        return run(root, "switch", "--track", name)
    return run(root, "switch", name)


def create_branch(root: str, name: str, start: str | None = None, checkout=True):
    if checkout:
        return run(root, "switch", "-c", name, *([start] if start else []))
    return run(root, "branch", name, *([start] if start else []))


def delete_branch(root: str, name: str, force=False):
    return run(root, "branch", "-D" if force else "-d", name)


# ------------------------------------------------------------------ network (run in the background)
def fetch(root: str, progress=None, cancel=None):
    return run(root, "fetch", "--all", "--prune", timeout=180)


def pull(root: str, progress=None, cancel=None, rebase=False):
    return run(root, "pull", "--rebase" if rebase else "--ff-only", timeout=180)


def push(root: str, progress=None, cancel=None):
    if has_upstream(root):
        return run(root, "push", timeout=180)
    rems = remotes(root)
    if not rems:
        raise GitError("This repository has no remote to push to.")
    remote = "origin" if "origin" in rems else next(iter(rems))
    return run(root, "push", "-u", remote, "HEAD", timeout=180)


# ------------------------------------------------------------------ working tree
@dataclass
class Change:
    path: str           # relative to the repository root
    x: str              # index (staged) state
    y: str              # worktree state

    @property
    def staged(self):
        return self.x not in (" ", "?")

    @property
    def unstaged(self):
        return self.y != " " or self.x == "?"

    @property
    def untracked(self):
        return self.x == "?"


def changes(root: str, untracked=True) -> list[Change]:
    out = run(root, "status", "--porcelain=v1", "-z", f"--untracked-files={'all' if untracked else 'no'}")
    parts = out.split("\0")
    res = []
    i = 0
    while i < len(parts):
        e = parts[i]
        i += 1
        if len(e) < 4:
            continue
        xy, rel = e[:2], e[3:]
        if xy[0] in "RC":
            i += 1
        res.append(Change(rel, xy[0], xy[1]))
    return res


def stage(root: str, paths: list[str]):
    return run(root, "add", "-A", "--", *paths)


def unstage(root: str, paths: list[str]):
    if run(root, "rev-parse", "--verify", "-q", "HEAD", check=False).strip():
        return run(root, "restore", "--staged", "--", *paths)
    return run(root, "rm", "--cached", "-r", "-q", "--", *paths)


def discard(root: str, paths: list[str]):
    """Throw away unstaged edits of tracked files (cannot be undone)."""
    return run(root, "restore", "--worktree", "--", *paths)


def commit(root: str, message: str, all_changes=False, amend=False):
    if all_changes:
        run(root, "add", "-A")
    args = ["commit", "-F", "-"]
    if amend:
        args.append("--amend")
    return run(root, *args, input=message.encode())


def diff(root: str, ch: Change, limit=400_000) -> str:
    if ch.untracked:
        p = os.path.join(root, ch.path)
        try:
            if os.path.isdir(p):
                return f"New folder: {ch.path}"
            with open(p, "rb") as f:
                data = f.read(limit)
            if b"\0" in data[:8000]:
                return f"New binary file: {ch.path} ({os.path.getsize(p)} bytes)"
            text = data.decode("utf-8", "replace")
            return f"New file: {ch.path}\n" + "\n".join("+" + line for line in text.splitlines())
        except OSError as e:
            return str(e)
    parts = []
    if ch.staged:
        parts.append(run(root, "diff", "--cached", "--", ch.path, check=False))
    if ch.y not in (" ", "?"):
        parts.append(run(root, "diff", "--", ch.path, check=False))
    return ("\n".join(x for x in parts if x) or "(no textual changes)")[:limit]


def stash_list(root: str) -> list[str]:
    return [l for l in run(root, "stash", "list", "--format=%gd%x1f%s%x1f%ct", check=False).splitlines() if l]


def stash(root: str, message=""):
    return run(root, "stash", "push", "-u", *(["-m", message] if message else []))


def stash_pop(root: str):
    return run(root, "stash", "pop")


def recent_files(root: str, commits=40) -> list[tuple[str, int, str]]:
    """Files touched by the latest commits, newest first: (path, time, subject)."""
    out = run(root, "log", f"--max-count={commits}", "--name-only", "--no-renames", "--format=%x1e%at%x1f%s",
              check=False)
    seen, res = set(), []
    t, subj = 0, ""
    for line in out.split("\n"):          # not splitlines(): that also splits at the \x1e marker
        if line.startswith("\x1e"):
            f = line[1:].split("\x1f")
            t, subj = int(f[0] or 0), f[1] if len(f) > 1 else ""
        elif line and line not in seen:
            seen.add(line)
            res.append((line, t, subj))
    return res
