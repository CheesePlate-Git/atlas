# Changes

What changed and why, newest first.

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
