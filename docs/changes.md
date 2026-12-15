# Changes

What changed and why, newest first.

## Name fields show the extension apart, with a type menu

When renaming (`F2`), naming a new file (`Ctrl+N`) and in the picker's *Save As*, the name field holds only the
name; the extension (with its dot) sits in grey at the right end. Clicking it opens a menu: types of the same kind
as the file (or, in *Save As*, the types the app offers – this replaces the separate type dropdown there), *No
extension*, and *All types* by category. Typing `notes.md` into the name still works: on `Enter` or when leaving the
field the typed extension takes the grey one's place. The point is that editing a name no longer risks breaking the
extension, and changing the type is one click. Changing the extension only renames; it does not convert the file.
One widget (`ui/nameedit.py`) serves all three places; in lists it is the editor of the name column.

## Previews in the file picker, in Ctrl+K and on more pages

The file picker (Open/Save dialogs of other apps) shows a preview of the file under the cursor on the right –
images, the first page of PDFs (with the page count) and office documents, a video frame, album and e-book covers,
the first lines of text – and `Space` opens the full Quick Look there too. `Ctrl+K` shows the same preview beside
the results for files, folders and `?` hits. The details panel now also appears on *Sort Downloads* and in the dual
view when the window is at least 1700 px wide. Before, you had to pick a file blind or leave the dialog to look.
The preview lives in one widget (`ui/previewbox.py`) that the details panel, picker and palette share. *Clean Up*
keeps its own detail panel, and *Virus Scan* gets no preview on purpose: rendering a flagged file would run
pdftoppm/ffmpeg on possibly malicious input.

## Code graph: Monkey C (Garmin Connect IQ)

graphify has no reader for Monkey C, so `.mc` files were left out of the graph (in cy, the whole Garmin part).
Atlas now reads them itself while building: classes, modules and functions (also for `$` search), and which file
uses, calls (`new X`, `X.y(…)`) or extends a name defined in another file. They're added to graphify's graph before
it clusters, so they also show in graphify's browser view and report. A folder with only Monkey C gets a graph
too. Java, Kotlin, C/C++, JS/TS, Go, Rust … were already covered by graphify (tested on the Minecraft mods).

## Code graph: whole-project picture, and graphify-out/ of the project

The graph beside the treemap now shows every file of the project, laid out force-directed so linked files
cluster, coloured by community, each ringed by small specks for its classes and functions. The selected file's
links (or the folder you're in) are picked out, the rest dimmed; names that would overlap are left out. A
`graphify-out/` the project already has (from running graphify yourself) is used too – the newer of it and
Atlas's cached copy wins.

Why: the ring of neighbours didn't show how the project hangs together. Loading stays fast: the layout is computed
once per graph (about 0.1 s for 100 files, in a worker thread) and cached next to Atlas's copy as `layout.json`;
the drawing is cached in a pixmap, so hovering only repaints the highlight.

## Code graph (graphify)

Atlas can map how the code in a folder hangs together, using the separately installed
[graphify](https://github.com/safishamsi/graphify) tool (`uv tool install graphifyy`). Only source code is read, locally
and without an LLM, so nothing leaves the machine; documents, PDFs and images are skipped and counted. The result goes
to `~/.cache/atlas-files/graphify/`, never into the folder itself. Everything below is hidden when graphify is missing.

- *Build Code Graph* (`Ctrl+K`, or right-click a folder) runs graphify in the background (cancellable in the
  progress panel). The toast offers *Open in Browser* (graphify's interactive `graph.html`, which loads its drawing
  library from the internet); *Code Graph Report* shows graphify's report in Quick Look.
- The Overview shows a mini graph beside the treemap wherever a graph covers the folder: the selected file in the
  middle with the files it imports, calls or inherits from around it, or the best-connected files of the folder.
  Click a file (or `←/→` then `Enter` while the graph has focus) to go there. The button at its top centre lets the
  graph fill the page; `Esc` brings the treemap and file list back.
- The details panel lists *Connected files* for a selected code file, most links first.
- `Ctrl+K` with `$` searches classes and functions of the graph: `Enter` opens the file, `Ctrl+Enter` shows it in
  Atlas (like `?` hits).

Why: a quick, keyboard-friendly way to see the structure of a code folder from the file manager, without sending
file contents to an API. QtWebEngine isn't available, so the mini graph is drawn with QPainter like the treemap.

## `.desktop` files start their program

`Enter`, double-click or right-click → *Launch …* on a `.desktop` file of type Application starts the program
(through `gio launch`; programs marked `Terminal=true` run in your terminal). Other `.desktop` files, such as
links, still open with their default app, and *Open with …* still opens the file itself for editing. Before,
Enter opened launchers from Downloads or a project folder in a text editor.

## Deleting the discard pile no longer asks

*Delete Pile* in the Overview header and *Delete permanently* on the pile page delete right away. Putting
something on the pile already is the deliberate step, and the pile page is where it gets reviewed, so a second
"are you sure?" only got in the way. Deleting a selection directly (right-click → *Delete Permanently …*) still
asks; `Shift+Del` still doesn't.

## `?text` in the Overview filter searches inside files

Typing `?` and a text into *Filter current contents* lists the files below the current folder whose contents
contain it, by relative path (ripgrep, else grep, in the background; at most 300 files). Before, content search
was only in `Ctrl+K`, so it couldn't be combined with the folder you are looking at.

## Built-in viewers and editors removed

The F4 windows (text/code editor, CSV editor, image viewer, media player) are gone, with their menu entry and
palette command. Files open in their default apps; `?` hits in `Ctrl+K` open the same way. They duplicated apps
the user already has and added a lot of code to maintain.
