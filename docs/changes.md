# Changes

What changed and why, newest first.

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
