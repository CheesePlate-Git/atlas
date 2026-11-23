# Atlas

A keyboard-driven file manager for Linux with a disk map (treemap), cleanup suggestions,
duplicate finder, large/unused file finder, automatic download sorting and a malware scanner.

Built with Python 3 + PySide6 (Qt 6). No other dependencies.

## Start

```sh
./atlas.sh            # scans your last location (home by default)
./atlas.sh ~/Projects # scan a specific folder
./install-desktop-entry.sh                 # add "Atlas" to your app launcher
./install-desktop-entry.sh --make-default  # make Atlas your default file manager
```

Only one Atlas window runs at a time: launching again (Super+Shift+F, opening a folder from another app,
"Show in folder" in a browser via `org.freedesktop.FileManager1`) jumps to that window.

## Views (keys 1–8)

| Key | View | What it does |
|-----|------|--------------|
| 1 | Overview | Treemap of where your space goes, file list, details panel |
| 2 | Clean Up | Ranked suggestions: trash, caches, pacman cache, journal, dev artifacts, logs, old downloads, empty folders, broken links |
| 3 | Duplicates | Content-based (size → partial hash → full BLAKE2 hash), hardlinks excluded, auto-mark all but one copy |
| 4 | Large & Unused | Filter by size, last use and kind |
| 5 | Sort Downloads | Preview + sort by kind (optionally by month or into ~/Pictures etc.), undo, auto-sort while running |
| 6 | Virus Scan | Built-in heuristics + EICAR signature; uses ClamAV automatically if installed; quarantine with restore |
| 7 | Discard Pile | Everything marked with `x` anywhere – review, then trash or delete together |
| 8 | Network | Mounted network shares, file servers found on the LAN, connect via `smb://` / `sftp://` (needs `gvfs gvfs-smb` or `sshfs`) |

The sidebar also lists drives (USB disks, extra partitions): click to mount and open, the ⏏ button (or the
Eject button in the header, or Ctrl+K → "Eject …") unmounts them.

Scans run in the background, one per location: results appear while scanning, you can switch to other
locations meanwhile (the scan keeps going), and cancel with Esc / the Cancel button / the spinner in the top bar. Quick Look (`Space`) plays videos and audio and shows all pages of PDFs; `Shift+↑↓`, `PgUp/PgDn`, `Home/End` scroll
PDFs, text and folder previews.

**Changes lens** (`c`, or *Size | Changes* next to the title): the treemap shows what changed instead of what is
big – new files glow red-orange, grown folders amber, shrunk ones teal, everything unchanged fades to grey, and
tiles read "+2.1 GB". A bar sums it up ("Home +4.2 GB since Nov 22 · 1,204 new files · 88 removed") and offers
one-click chips that jump straight to where the growth actually happened; the list gets a sortable *Change*
column and the details panel shows each item's change. Atlas compares against a baseline snapshot that moves
forward at most every 12 hours, so "since" usually means yesterday.

Scans are saved (`~/.cache/atlas-files/scans`), so every location you've opened before shows up instantly – also
after a reboot. Each one is rescanned once per start in the background (the spinner in the top bar, "Updating …" in
the header); the fresh result replaces the old one without moving your folder, selection, scroll position or filter.
`Ctrl+R` updates the current location the same way.

Tabs work like in Dolphin: `Ctrl+T` new tab, `Ctrl+W` close, `Ctrl+Tab` / `Ctrl+PgUp/PgDn` switch,
`Alt+1…9` jump, `Ctrl+Shift+T` reopen; middle-click a folder (list, treemap, sidebar) to open it in a background
tab, drop files on a tab to copy/move them there. Each tab keeps its own scan, folder and history, and the tabs
are reopened on the next start (Settings → Reopen tabs).

Files open with your default app (from `mimeapps.list`, no app chooser popping up). Drag files from the list or
the treemap into other apps; drop files onto Atlas (a folder row, a treemap tile or the list) to copy or move them
(`Ctrl` = copy, `Shift` = move, otherwise Atlas asks). The right-click menu offers the default app, an
*Open With* submenu, *Open Terminal Here*, paste and *Delete Permanently*.

## Keyboard

Press `?` in the app for the full list. The essentials:

- `j`/`k` move, `l`/Enter open, `h`/Backspace up, `Alt+←/→` back/forward
- `Ctrl+K` command palette & file search across the whole scan, `Ctrl+L` type a path
- `/` filter, `Space` Quick Look, `Enter`/`o` open, `Ctrl+Enter` open with … (with "always use this app"),
  `e` show in folder, `y` copy path
- `Ctrl+,` settings (content preview in treemap tiles and details panel, hidden files, layout, default file manager)
- `x` discard pile, `Del` trash (undo with `Ctrl+Z`), `Shift+Del` delete permanently
- `F2` rename, `Ctrl+C/X/V` copy/cut/paste, `Ctrl+Shift+N` new folder
- `g h` home, `g d` downloads, `g o` documents, `g s` whole computer, `g g`/`G` top/bottom
- `t` treemap, `i` details panel, `Ctrl+B` sidebar, `.` hidden files, `Ctrl+R` rescan

## Command line

```sh
python3 -m atlas --sort-downloads   # sort ~/Downloads once (useful for a systemd timer / cron)
```

## Virus scanning

The built-in engine flags disguised executables (double extensions, Windows programs with fake
extensions), dangerous script patterns (`curl … | sh`, reverse shells, miners), macro documents,
PDFs with launch actions, suspicious archives and autostart/shell-config persistence. For full
signature-based detection install ClamAV – Atlas picks it up automatically:

```sh
sudo pacman -S clamav && sudo freshclam
```

Extra SHA-256 signatures can be added to `~/.local/share/atlas-files/signatures.txt`
(`<sha256> <name>` per line).

## Data

Settings: `~/.config/atlas-files/atlas.conf` · Quarantine, sort history: `~/.local/share/atlas-files/`
