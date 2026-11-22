"""Malware scanner: built-in heuristics + signatures, plus ClamAV when installed."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
import uuid
import zipfile
from dataclasses import dataclass

from . import fmt
from .model import Cancelled
from .paths import data_dir, home

HIGH, MEDIUM, LOW = 3, 2, 1
SEVERITY_LABEL = {HIGH: "High", MEDIUM: "Medium", LOW: "Low"}

# The EICAR test string, split so this source file is not itself detected.
_EICAR = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-" + "ANTIVIRUS-TEST-FILE!$H+H*").encode()

WIN_EXEC = {"exe", "scr", "pif", "com", "bat", "cmd", "vbs", "vbe", "js", "jse", "wsf", "wsh",
            "msi", "ps1", "hta", "lnk", "cpl", "jar", "reg", "iso"}
SCRIPT_EXT = {"sh", "bash", "zsh", "fish", "py", "pl", "rb", "desktop", "service", "ps1", "bat", "cmd", "vbs", "js"}
DOC_MACRO = {"docm", "xlsm", "pptm", "dotm", "xltm"}
DECOY_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png", "gif", "mp3", "mp4", "txt", "zip", "rar"}

SUSPICIOUS_PATTERNS = [
    (re.compile(rb"(curl|wget)[^\n|;]{0,200}\|\s*(sudo\s+)?(ba|z|da)?sh\b"), HIGH, "Downloads code from the internet and runs it directly"),
    (re.compile(rb"base64\s+(-d|--decode)[^\n]{0,80}\|\s*(ba)?sh"), HIGH, "Runs obfuscated (Base64) code"),
    (re.compile(rb"/dev/tcp/\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d+"), HIGH, "Reverse shell (remote access) via /dev/tcp"),
    (re.compile(rb"\bnc(at)?\s+[^\n]{0,60}-e\s+/bin/(ba)?sh"), HIGH, "Reverse shell using netcat"),
    (re.compile(rb"stratum\+tcp://|xmrig|cryptonight|minerd\b"), HIGH, "Signs of a crypto miner"),
    (re.compile(rb"rm\s+-rf\s+(--no-preserve-root\s+)?/(\s|$|\*)"), HIGH, "Wipes the whole system (rm -rf /)"),
    (re.compile(rb":\(\)\s*\{\s*:\|:&\s*\};:"), MEDIUM, "Fork bomb"),
    (re.compile(rb"chmod\s+[0-7]*s|chmod\s+u\+s"), MEDIUM, "Sets SUID permissions"),
    (re.compile(rb"(crontab\s+-|/etc/cron|\.config/autostart|systemctl\s+--user\s+enable)"), LOW, "Sets up automatic startup"),
    (re.compile(rb"powershell[^\n]{0,80}(-enc|-encodedcommand|downloadstring|iex)", re.I), HIGH, "Obfuscated PowerShell download"),
    (re.compile(rb"eval\s*\(\s*(base64_decode|gzinflate|atob)\s*\(", re.I), MEDIUM, "Runs obfuscated code (eval/base64)"),
]

RISKY_DIR_PARTS = ("/Downloads", "/Desktop", "/Schreibtisch", "/tmp", "/.local/share/Trash")


@dataclass
class Finding:
    path: str
    threat: str
    severity: int
    engine: str
    detail: str = ""


@dataclass
class ScanReport:
    findings: list
    files: int
    elapsed: float
    clamav: bool
    targets: list


# ---------------------------------------------------------------- engine info
def clamav_binary() -> str | None:
    for b in ("clamdscan", "clamscan"):
        p = shutil.which(b)
        if p:
            return p
    return None


def clamav_status() -> tuple[bool, str]:
    b = clamav_binary()
    if not b:
        return False, "not installed"
    dbs = glob.glob("/var/lib/clamav/*.c[vl]d")
    if not dbs:
        return True, f"{os.path.basename(b)} found, but no signatures (sudo freshclam)"
    newest = max(os.path.getmtime(p) for p in dbs)
    return True, f"{os.path.basename(b)} · signatures updated {fmt.ago(newest)}"


def _signature_db() -> dict[str, str]:
    sigs = {
        hashlib.sha256(_EICAR).hexdigest(): "EICAR test file",
        hashlib.sha256(_EICAR + b"\r\n").hexdigest(): "EICAR test file",
        hashlib.sha256(_EICAR + b"\n").hexdigest(): "EICAR test file",
    }
    user = os.path.join(data_dir(), "signatures.txt")
    try:
        with open(user, encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split(None, 1)
                if parts and len(parts[0]) == 64:
                    sigs[parts[0].lower()] = parts[1] if len(parts) > 1 else "User signature"
    except OSError:
        pass
    return sigs


# ---------------------------------------------------------------- heuristics
def _check_file(path: str, name: str, st, sigs: dict, risky_location: bool) -> list[Finding]:
    out = []
    low = name.lower()
    parts = low.split(".")
    e = parts[-1] if len(parts) > 1 else ""
    size = st.st_size

    # double extension like rechnung.pdf.exe
    if len(parts) >= 3 and parts[-2] in DECOY_EXT and (e in WIN_EXEC or e in {"sh", "desktop", "appimage", "run"}):
        out.append(Finding(path, "Disguised program (double extension)", HIGH, "Heuristic",
                           f"The file looks like a .{parts[-2]} but is actually an executable .{e}."))

    head = b""
    if size > 0:
        try:
            with open(path, "rb") as fh:
                head = fh.read(min(size, 1024 * 1024))
        except OSError:
            return out

    if _EICAR in head[:4096]:
        out.append(Finding(path, "EICAR test virus", HIGH, "Signature",
                           "Harmless standard test file for antivirus software – it shows that the scanner works."))
        return out

    if size <= 25 * 1024 * 1024 and (e in WIN_EXEC or e in SCRIPT_EXT or e in {"zip", "elf", "bin", "run", "appimage", ""} or size < 4096):
        try:
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            name_sig = sigs.get(h.hexdigest())
            if name_sig:
                out.append(Finding(path, name_sig, HIGH, "Signature", "SHA-256 matches known malware."))
        except OSError:
            pass

    # magic-number mismatches
    if head[:2] == b"MZ" and e not in WIN_EXEC and e not in {"dll", "sys", "efi", "mui", "ocx", "drv", "cab", "msp", "acm", "ax", "tlb", "winmd", "pyd", "node", "xpi", "dat", "bin", ""}:
        out.append(Finding(path, "Windows program with a fake extension", HIGH, "Heuristic",
                           f"The content is a Windows executable; the .{e} extension pretends otherwise."))
    elif head[:4] == b"\x7fELF" and risky_location and (st.st_mode & stat.S_IXUSR):
        out.append(Finding(path, "Executable from an untrusted location", LOW, "Heuristic",
                           "Executable Linux program in Downloads/Desktop. Only run it if you trust the source."))

    if risky_location and e in WIN_EXEC and e not in {"jar", "iso", "js"}:
        out.append(Finding(path, "Windows program / script", LOW, "Heuristic",
                           "Harmless on Linux unless run with Wine or passed on to Windows PCs."))

    if e in DOC_MACRO:
        out.append(Finding(path, "Office document with macros", MEDIUM, "Heuristic",
                           "Macros are a common way to deliver malware. Only open it if you know the sender."))

    # scripts: dangerous patterns
    is_script = e in SCRIPT_EXT or head[:2] == b"#!"
    if is_script and head:
        for rx, sev, desc in SUSPICIOUS_PATTERNS:
            if rx.search(head):
                out.append(Finding(path, desc, sev if risky_location or sev == HIGH else LOW, "Heuristic",
                                   "Suspicious pattern found in script."))
                break
        if e == "desktop" and risky_location and b"Exec=" in head:
            out.append(Finding(path, "Launcher file (.desktop) from the internet", MEDIUM, "Heuristic",
                               "Desktop launchers can run arbitrary commands."))

    # PDF with auto actions
    if e == "pdf" and head.startswith(b"%PDF"):
        if re.search(rb"/(Launch|OpenAction\s*<<[^>]{0,200}/JS|JavaScript)\b", head):
            sev = MEDIUM if b"/Launch" in head else LOW
            out.append(Finding(path, "PDF with active content", sev, "Heuristic",
                               "The PDF contains JavaScript or launch actions. Usually harmless (forms), but a known attack vector."))

    # zip containing disguised executables
    if e in {"zip", "jar"} and head[:2] == b"PK" and size < 500 * 1024 * 1024 and e == "zip":
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()[:5000]
            bad = [n for n in names if n.lower().rsplit(".", 1)[-1] in {"exe", "scr", "vbs", "bat", "cmd", "js", "hta", "lnk", "ps1"}]
            dbl = [n for n in bad if len(n.lower().split(".")) >= 3 and n.lower().split(".")[-2] in DECOY_EXT]
            if dbl:
                out.append(Finding(path, "Archive contains disguised programs", HIGH, "Heuristic", "Contains: " + ", ".join(dbl[:3])))
            elif bad and risky_location:
                out.append(Finding(path, "Archive contains Windows programs/scripts", LOW, "Heuristic", "Contains: " + ", ".join(bad[:3])))
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
            pass
    return out


def _persistence_checks() -> list[Finding]:
    """Look at autostart entries and shell configs for suspicious commands."""
    h = home()
    out = []
    files = []
    files += glob.glob(os.path.join(h, ".config/autostart/*.desktop"))
    files += glob.glob(os.path.join(h, ".config/systemd/user/*.service"))
    files += glob.glob(os.path.join(h, ".config/systemd/user/*.timer"))
    for rc in (".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".config/fish/config.fish", ".xprofile"):
        p = os.path.join(h, rc)
        if os.path.isfile(p):
            files.append(p)
    hidden_exec = re.compile(rb"Exec(Start)?=\s*\"?(/tmp/|/dev/shm/|/var/tmp/|%s/\.[^/\s]+/[^/\s]*$)" % re.escape(h.encode()), re.M)
    for p in files:
        try:
            with open(p, "rb") as fh:
                data = fh.read(512 * 1024)
        except OSError:
            continue
        for rx, sev, desc in SUSPICIOUS_PATTERNS:
            if sev < MEDIUM:
                continue
            if rx.search(data):
                out.append(Finding(p, f"Autostart/shell: {desc}", sev, "Persistence",
                                   "This command runs on every login / terminal start."))
                break
        else:
            if hidden_exec.search(data):
                out.append(Finding(p, "Autostart launches a program from a hidden/temp folder", MEDIUM, "Persistence",
                                   "Malware often hides in /tmp or hidden folders."))
    return out


def _clamav_scan(targets: list[str], progress, cancel) -> list[Finding]:
    b = clamav_binary()
    if not b:
        return []
    args = [b, "--infected", "--no-summary"]
    if os.path.basename(b) == "clamdscan":
        args += ["--fdpass", "--multiscan"]
    else:
        args += ["-r"]
    args += targets
    out = []
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return []
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise Cancelled()
            line = line.rstrip("\n")
            if line.endswith(" FOUND") and ": " in line:
                path, sig = line[:-6].rsplit(": ", 1)
                out.append(Finding(path, sig, HIGH, "ClamAV", "Malware signature detected by ClamAV."))
                if progress:
                    progress(("ClamAV", 0, path))
    finally:
        proc.wait()
    return out


def scan(targets: list[str], check_persistence: bool = True, use_clamav: bool = True,
         ignored: set | None = None, progress=None, cancel=None) -> ScanReport:
    t0 = time.monotonic()
    sigs = _signature_db()
    ignored = ignored or set()
    findings: list[Finding] = []
    files = 0
    last = 0.0
    qdir = quarantine_dir()
    for target in targets:
        target = os.path.abspath(os.path.expanduser(target))
        for dirpath, dirnames, filenames in os.walk(target):
            if dirpath.startswith(qdir):
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in {".cache", "node_modules", ".git", "proc", "sys"}]
            risky = any(part in dirpath for part in RISKY_DIR_PARTS)
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                files += 1
                if p in ignored:
                    continue
                findings.extend(_check_file(p, fn, st, sigs, risky))
                now = time.monotonic()
                if now - last > 0.08:
                    last = now
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if progress:
                        progress(("Heuristic", files, p))
    if check_persistence:
        findings.extend(f for f in _persistence_checks() if f.path not in ignored)
    clam = False
    if use_clamav and clamav_binary():
        clam = True
        if progress:
            progress(("ClamAV", files, "ClamAV is checking signatures …"))
        found = _clamav_scan(targets, progress, cancel)
        findings.extend(f for f in found if f.path not in ignored)
    # one finding per (path, threat); sort by severity
    uniq = {}
    for f in findings:
        uniq.setdefault((f.path, f.threat), f)
    res = sorted(uniq.values(), key=lambda f: (-f.severity, f.path))
    return ScanReport(res, files, time.monotonic() - t0, clam, targets)


# ---------------------------------------------------------------- quarantine
def quarantine_dir() -> str:
    d = os.path.join(data_dir(), "quarantine")
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _qindex_path():
    return os.path.join(quarantine_dir(), "index.json")


def quarantine_list() -> list[dict]:
    try:
        with open(_qindex_path(), encoding="utf-8") as fh:
            items = json.load(fh)
    except (OSError, ValueError):
        return []
    return [i for i in items if os.path.exists(i["stored"])]


def _save_qindex(items):
    with open(_qindex_path(), "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=1)


def quarantine(path: str, threat: str) -> dict:
    qd = quarantine_dir()
    qid = uuid.uuid4().hex[:12]
    stored = os.path.join(qd, f"{qid}.quarantined")
    st = os.lstat(path)
    shutil.move(path, stored)
    os.chmod(stored, 0o000)
    item = {"id": qid, "original": path, "stored": stored, "threat": threat,
            "time": time.time(), "mode": stat.S_IMODE(st.st_mode), "size": st.st_size}
    items = quarantine_list()
    items.append(item)
    _save_qindex(items)
    return item


def restore(qid: str) -> str | None:
    items = quarantine_list()
    for it in items:
        if it["id"] == qid:
            from .organizer import unique_path
            dst = unique_path(it["original"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.chmod(it["stored"], it.get("mode", 0o644) & ~0o111)
            shutil.move(it["stored"], dst)
            items.remove(it)
            _save_qindex(items)
            return dst
    return None


def delete_quarantined(qid: str) -> bool:
    items = quarantine_list()
    for it in items:
        if it["id"] == qid:
            try:
                os.chmod(it["stored"], 0o600)
                os.remove(it["stored"])
            except OSError:
                pass
            items.remove(it)
            _save_qindex(items)
            return True
    return False


def eicar_bytes() -> bytes:
    return _EICAR
