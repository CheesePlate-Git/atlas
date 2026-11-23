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

Scans are saved (`~/.cache/atlas-files/scans`), so every location you've opened before shows up instantly – also
after a reboot. Each one is rescanned once per start in the background (the spinner in the top bar, "Updating …" in
the header); the fresh result replaces the old one without moving your folder, selection, scroll position or filter.
`Ctrl+R` updates the current location the same way.

**Dual view** (`F3`): a second folder next to the current one – `F5` copies and `F6` moves the selection to the
other side, `Tab` switches sides; Delete, `Ctrl+C/V`, Space, right-click and drag & drop work on both sides.

**Copying & moving** runs in the background with a progress panel (size, speed, time left, *Cancel* – nothing
half-copied is left behind). When names already exist Atlas asks: *Keep Both*, *Replace* (old ones go to the
trash) or *Skip*.

**Batch rename** (`F2` with several items): a name pattern with `{name}`, `{n}` (numbering with start and
digits), `{date}`, `{parent}`, find & replace (optionally regex), case and a new extension – with a live preview
that flags clashes. `Ctrl+Z` undoes the whole batch.

**Selecting several items**: every list has a small margin left of the names with a check circle – click it
to mark or unmark a row without losing the others, drag in it (or in the empty space below the rows) to lasso
a range; lassoing adds to what's marked, starting on a marked row unmarks. `Shift+↑/↓` marks, and when you let go
of Shift the marks stay: the arrows then only move the cursor (a blue ring) and the next `Shift+↑/↓` marks
another range on top. `Insert` marks the row under the cursor and moves on, `Ctrl+Space` toggles it, `Ctrl+Click`
works as usual, and tapping `Shift` on its own while the mouse is over a row marks that row too (tap
again to unmark). While more than one item is marked a bar shows the count and size with *All*, *Invert* and
*Clear*; `Esc` clears back to the row under the cursor.

**Git**: inside a repository the list gets a *Git* column (M modified, A added, U untracked, D deleted,
R renamed, C conflict, • folder contains changes) and the header shows the branch with ahead/behind and the
number of changed files. Click that chip (or `Ctrl+G`) for the Git panel:

- *Overview* – branch and upstream, working tree, last commit, remote, recent commits with the graph and the
  files changed most recently (double-click shows one in Atlas)
- *Changes* – stage / unstage (`Space`), diff preview, discard, stash and pop, commit (`Ctrl+Enter`),
  *Commit & Push*, amend
- *History* – the commit graph of all branches (or only the current one, or only the folder you're in), details
  of each commit; right-click to copy the hash, branch from it, check it out, revert it or open it on GitHub
- *Files* – the newest commit that touched each file and folder here
- *Branches* – switch (`Enter`), create, merge, delete; remotes with their URLs
- *Settings* – Git column on/off, count untracked files, fetch when the panel opens, pull with rebase

*Fetch*, *Pull* and *Push* are at the top (they run in the background in the operations panel; a branch without
upstream is pushed with `-u`), *Remote* opens the repository in the browser. Keys `1`–`6` switch the tabs.

**Archives** (zip, tar.gz/xz/bz2/zst, 7z, rar, iso …): `Enter` opens an archive inside Atlas like a read-only
folder – list, map, Quick Look, `Enter` opens a file from a temporary copy, drag items out or `Ctrl+C` and
`Ctrl+V` them into a folder to extract them; `Backspace` at the top leaves. `Ctrl+E` *Extract Here* unpacks into
a new folder named exactly like the archive (`name.zip` → `name/`); `Ctrl+Shift+E` *Extract and Replace* does
the same and moves the archive to the trash (`Ctrl+Z` undoes). Right-click → *Compress* packs the selection into
`.zip` or `.tar.gz`, or *With Ark …* (opens with ZIP preselected: compression method, password; split archives
and `.7z` need 7-Zip: `sudo pacman -S 7zip`). Space on an archive lists what's inside.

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
- `Shift+↑/↓` mark (marks stay after letting go of Shift), `Insert` mark and move on, `Esc` clear marks
- `Ctrl+G` Git panel (changes, commit, graph, branches, pull/push)
- `F2` rename, `Ctrl+C/X/V` copy/cut/paste (cut items are greyed out until you paste them, `Esc` cancels the cut), `Ctrl+Shift+N` new folder, `Ctrl+N` new file (type name and extension, `Enter` creates, `Esc` cancels). Right-click → *Create New* also offers starters (text, Markdown, Python/shell script, HTML, JSON) and your `~/Templates`
- `g h` home, `g d` downloads, `g o` documents, `g s` whole computer, `g g`/`G` top/bottom
- `t` treemap, `i` details panel, `Ctrl+B` sidebar, `.` hidden files (Settings → *Hidden files at the bottom*
  collects them below everything else), `Ctrl+R` rescan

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
