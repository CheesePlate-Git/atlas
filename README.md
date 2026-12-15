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

Launching Atlas again (or `Ctrl+Alt+N`, or right-click a folder → *Open in New Window*) opens another window.
All windows run in one process: a copy started in one window shows its progress bar in every window, and they
share the discard pile and the recent folders. "Show in folder" from other apps (via
`org.freedesktop.FileManager1`) opens a tab in the window you used last. The first window's tabs come back
on the next start.

**File picker for other apps**: Settings → *File picker for other apps* → *Use Atlas*. From then on “Open
File”, “Save As” and “Select Folder” in apps that use the desktop portal (Chromium/Electron apps like Claude,
Firefox, Flatpaks, Qt apps with the portal theme) open a small Atlas window instead of the GTK dialog – places
and your recent folders on the left, a preview of the file under the cursor on the right (images, first page of
PDFs and office documents, video frames, text), `Space` Quick Look, `Enter` opens a folder or picks, `Backspace` goes up, `/` filters, `Ctrl+L`
types a path, `.` shows hidden files, `Esc` cancels. In *Save As* the extension sits in grey at the end of the name
field; its menu lists the file types the app offers. It is an `xdg-desktop-portal` FileChooser backend
(`atlas.sh --portal`, started by D-Bus when needed); *Use standard picker* switches back.

## Views (keys 1–9)

| Key | View | What it does |
|-----|------|--------------|
| 1 | Overview | Treemap of where your space goes, file list, details panel |
| 2 | Clean Up | Ranked suggestions: trash, caches, pacman cache, journal, dev artifacts, logs, old downloads, empty folders, broken links |
| 3 | Duplicates | Content-based (size → partial hash → full BLAKE2 hash), hardlinks excluded, auto-mark all but one copy |
| 4 | Large & Unused | Filter by size, last use and kind |
| 5 | Sort Downloads | Preview + sort by kind (optionally by month or into ~/Pictures etc.), undo, auto-sort while running |
| 6 | Virus Scan | Built-in heuristics + EICAR signature; uses ClamAV automatically if installed; quarantine with restore |
| 7 | Discard Pile | Everything marked with `x` or `Del` anywhere – review, then delete it permanently together (or clear the pile) |
| 8 | Network | Mounted network shares, file servers found on the LAN, connect via `smb://` / `sftp://` (needs `gvfs gvfs-smb` or `sshfs`) |
| 9 | Shelf | Files collected from anywhere with `s` – copy or move them all into the current folder (`Ctrl+Shift+V`), or zip them |

Keys `1`–`9` switch views; in the sidebar the tools sit in the *Tools* row above the discard pile, which
unfolds a small panel upwards. `Ctrl+K` also lists the folders you visited
last (passing through in under two seconds doesn't count).

**Live updates**: the folder on screen (and the other side in dual view) is watched – when another program
creates, deletes or renames something there, the list changes right away.

**Path bar**: click next to the path (or `Ctrl+Shift+L`) to type a path – it starts selected, so `Ctrl+C`
copies it; `Enter` goes there (a file: its folder, with the file selected). Right-click copies the path.

**Dragging**: drag files or folders onto a folder row to put them there; hover a folder for a moment and it
opens, so you can keep going into sub-folders. Within Atlas on the same disk this moves (`Ctrl` copies);
from other apps Atlas asks.

**No trash**: deleting goes through the **Discard Pile** instead. `Del` or `x` puts things on it, nothing is
gone until you press *Delete permanently* on the pile; *Clear pile* takes everything off it again. While something is on the pile, the Overview header shows a
*Delete Pile* button with the count and size – it deletes all of it. Deleting the pile never asks again: putting
things on it was the confirmation. `Shift+Del` deletes the selection permanently without asking.

**The sidebar** has three sections; click a heading to fold it (Atlas remembers).

- **Locations** are yours to arrange. `Ctrl+D` (or right-click a folder → *Add to Sidebar*, or the `+` next to
  the heading) adds the folder you're in; drag a folder from the list between two rows to put it exactly there.
  Drag rows to reorder them, right-click to rename, move or remove one, or to restore the default places.
  Dropping files *onto* a place copies or moves them into it (Ctrl copies, Shift moves, otherwise Atlas asks).
  A place that isn't there right now (an unplugged disk, a deleted folder) stays, greyed out, until you remove it.
- **Devices** lists drives (USB disks, extra partitions): click to mount and open, the ⏏ button (or the
  Eject button in the header, or Ctrl+K → "Eject …") unmounts them.
- **Network** shows what's connected right now (SMB shares, SFTP, WebDAV, phones – with ⏏ to disconnect) and
  the servers you connected to before, so the next time it's one click. `+` (or Ctrl+K → *Connect to
  Server*) opens the address field; *Browse Network* (`8`) finds file servers on your network.

Scans run in the background, one per location: results appear while scanning, you can switch to other
locations meanwhile (the scan keeps going), and cancel with Esc / the Cancel button / the spinner in the top bar. Quick Look (`Space`) previews nearly everything:

- **Images** – JPEG, PNG, GIF and animated WebP/GIF, SVG, PSD, XCF, camera RAW, JPEG XL … and the formats Qt can't
  read itself on your system (WebP, TIFF, HEIC, AVIF) through `vipsthumbnail` or ImageMagick. The size is shown.
- **Documents** – all pages of PDFs; Word, Excel, PowerPoint, OpenDocument, RTF via LibreOffice (converted once,
  cached); EPUB books with cover and the start of the text.
- **Rendered** – Markdown, HTML and Jupyter notebooks (`S` toggles the source), CSV/TSV as a table, JSON pretty
  printed, fonts as type samples, torrents with their file list.
- **Media** – videos and audio play, with resolution/codec/length; music shows its cover and tags.
- Everything else: text as text, binaries as a hex dump. `Shift+↑↓`, `PgUp/PgDn`, `Home/End` scroll.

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

**Selecting several items** works with the keyboard: `Shift+↑/↓` marks, and when you let go of Shift the
marks stay – the arrows then only move the cursor (a blue ring) and the next `Shift+↑/↓` marks another range
on top. Tapping `Shift` on its own marks the row under the cursor (or the row under the mouse, if you just moved
it there) – it stays marked when you move on; tap again to unmark. `Insert` marks and moves on, `Ctrl+Space`
toggles, `Ctrl+Click` works as usual. A bar shows the count and size with *All*, *Invert* and *Clear*; `Esc`
clears back to the row under the cursor. The mouse drags files: press on any of the marked rows and all of them
go along – into the other side of the dual view, another Atlas window or another app.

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
the same and puts the archive on the discard pile. Right-click → *Compress* packs the selection into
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

**Filtering** (`/`): words match names – from two letters on also in all subfolders below, matched against the
relative path (`hypr binds` finds `hypr/config/binds.lua`). Operators narrow it down: `ext:lua,py`,
`type:image` (video, audio, doc, code, archive, font, program), `>100M` / `<4K`, `today`, `yesterday`, `7d` / `2w` /
`3mo` / `1y` (changed within), `>1y` (not changed for a year), `dir:` / `file:`. Operators alone (`>1G`) list
everything below that matches.

**Search inside files**: start the filter (`/`) or `Ctrl+K` with `?` (`?bind = SUPER`) – ripgrep (or grep) searches the contents
below the current folder, `.git` skipped. The filter lists the matching files by relative path; in `Ctrl+K`
`Enter` opens a hit, `Ctrl+Enter` shows it in Atlas.

**Code graph**: with [graphify](https://github.com/safishamsi/graphify) installed (`uv tool install graphifyy`),
`Ctrl+K` → *Build Code Graph* (or right-click a folder) maps the source code of the folder – locally, no LLM;
other files are skipped. Monkey C (Garmin) is read by Atlas itself, the rest by graphify. The graph lives in `~/.cache/atlas-files/graphify/`; a project's own `graphify-out/` is
shown too. Then the Overview shows the graph beside the treemap (all files clustered by how they're linked, the
selected file and its links picked out; the button at its top centre fills the page, `Esc` goes back), the details panel lists *Connected files*, and `Ctrl+K` with `$` finds classes and functions.
*Open Code Graph in Browser* and *Code Graph Report* show graphify's own views.

**Terminal and commands**: `T` opens a terminal in the current folder (`$TERMINAL`, else kitty, alacritty, foot,
wezterm, ghostty, konsole …). `!` runs a shell command there: `{}` becomes the selected paths, `{n}` their names,
`{dir}` the folder – e.g. `chmod +x {}` or `ffmpeg -i {} out.mp3`. The output shows when it is done; tick *In a
terminal* for interactive commands. Commands are remembered.

**Undo**: `Ctrl+Z` undoes the last operation, `U` opens the undo history where any entry can be undone: renames,
moves (moved back), copies, new files and folders, extracting (the results go on the discard pile – nothing is
deleted outright), and the discard pile and shelf themselves. Permanent deletes can't be undone.

## Keyboard

Press `?` in the app for the full list. The essentials:

- `j`/`k` move, `l`/Enter open, `h`/Backspace up, `Alt+←/→` back/forward
- `Ctrl+K` command palette & file search across the whole scan (with a preview of the highlighted file), `Ctrl+L` type a path; `$name` finds classes and
  functions in the code graph
- `/` filter (from two letters on it also lists matches in all subfolders below, by their relative path), `Space` Quick Look, `Enter`/`o` open (a `.desktop` file starts its program), `Ctrl+Enter` open with … (with "always use this app"),
  `e` show in folder, `y` copy path
- `Ctrl+,` settings (content preview in treemap tiles and details panel, hidden files, layout, default file manager)
- `x` toggles an item on the discard pile, `Del` puts it there, `Shift+Del` deletes permanently right away
- `T` terminal here, `!` run a command, `s` shelf, `Ctrl+Shift+V` copy the shelf here,
  `Ctrl+Z` undo, `U` undo history, `?…` in the filter or `Ctrl+K` searches inside files
- `Shift+↑/↓` mark (marks stay after letting go of Shift), `Insert` mark and move on, `Esc` clear marks
- `Ctrl+G` Git panel (changes, commit, graph, branches, pull/push)
- `F2` rename (the extension sits apart in grey at the end; click it for a menu of file types of the same kind, or all types – typing `name.ext` works too), `Ctrl+C/X/V` copy/cut/paste (cut items are greyed out until you paste them, `Esc` cancels the cut), `Ctrl+Shift+N` new folder, `Ctrl+N` new file (type name and extension, `Enter` creates, `Esc` cancels). Right-click → *Create New* also offers starters (text, Markdown, Python/shell script, HTML, JSON) and your `~/Templates`
- `g h` home, `g d` downloads, `g o` documents, `g s` whole computer, `g g`/`G` top/bottom, `Ctrl+D` add the
  folder to the sidebar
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

## Google Drive

Atlas mounts Google Drive as a normal folder through [rclone](https://rclone.org). Install it once:

```sh
sudo pacman -S rclone
```

In the Network view (`8`) press *Add Google Drive …* (`G`), pick a name and an empty folder (default
`~/GoogleDrive`), and sign in with Google in the browser that opens. rclone keeps the sign-in in
`~/.config/rclone/rclone.conf`; Atlas never sees your password or token. The drive then shows under
*Google Drive* in the Network view and in the sidebar: click to connect and open it, ⏏ to disconnect.
Right-click it in the Network view to turn *Connect When Atlas Starts* on or off, or to remove it
(`Delete`) – that disconnects it and deletes rclone's sign-in, your files on Google Drive stay. You can
add several accounts, each with its own folder.

The mount uses rclone's full VFS cache, so files open like local ones; the mount keeps running after
Atlas closes until you disconnect or log out. Folder listings stay cached (Drive reports changes), and
previews of files on any network drive are read in the background first, so Atlas doesn't freeze while
a file downloads. rclone's log: `~/.cache/atlas-files/rclone-<name>.log`.

**Use your own client ID.** Without one, rclone uses its shared Google client, which Google throttles
hard (listing a folder can take 20 s or more) and is retiring. Create one as described in
[rclone's guide](https://rclone.org/drive/#making-your-own-client-id) and enter the client ID and
secret in the *Add Google Drive* dialog. For a drive you already added, remove it and add it again
with the ID.

## Data

Settings: `~/.config/atlas-files/atlas.conf` · Quarantine, sort history: `~/.local/share/atlas-files/`
