# Reading with Peruse

## First session

Launch `peruse` with no arguments. Press **Enter** to browse or **d** to try *The Night Ferry*. The sample includes a footnote on its first page in a typical 80×24 terminal. Press **Enter** on that page to read the note, then **Esc** to return.

Peruse saves your position periodically and when you leave a book. A plain `peruse` resumes your most recent available book, or shows the library if you finished it. To go straight to the shelf, run `peruse -l`.

## Getting around

| In a book | Action |
| --- | --- |
| **Space**, **→**, **l**, **PgDn**, **Ctrl+F** | Next page |
| **←**, **h**, **Backspace**, **PgUp**, **Ctrl+B** | Previous page |
| **↓**, **j** / **↑**, **k** | Next or previous line |
| **Ctrl+D** / **Ctrl+U** | Half a screen down or up |
| **Home** / **End** or **G** | Beginning or end |
| **t** | Contents. Type **/** to filter entries |
| **L** or **]** / **H** or **[** | Next or previous chapter |
| **g** | Jump. Enter a chapter number, a physical page number for paged files, or a percentage such as `42%` |
| **/** | Search the whole book, including illustration captions. Press **Ctrl+R** to switch between text and regular expressions |
| **n** / **N** | Next or previous match, wrapping at the ends |
| **u** or **Ctrl+O** / **U** | Go back or forward through jumps |
| **Enter** or **f** | Follow a visible link, inspect a footnote or open a figure. A list appears when several are visible |
| **p** | View the original page or choose an illustration |
| **O** | Recognize text on the current scan or open picture with Tesseract |
| **i** | Metadata, file location, shelves and reading time |
| **r** | Reload the file at the current location |
| **Tab** / **o** | Library or file browser |
| **?**, **:** or **F1** | Searchable command list in the reader, library or browser |
| **Esc** | Back out of the current view or clear a search highlight |
| **q** | Quit from the book or library. Inside most panels, this returns to the previous view |
| **Ctrl+C** | Exit even while typing |
| **Ctrl+L** | Repaint the terminal |

In a text field, use **↑** and **↓** to choose a result, **Enter** to accept and **Esc** to cancel. Use **Ctrl+U** to clear back to the start, **Ctrl+W** to remove a word, and **Home** or **End** to move the cursor. You can paste a path, query or note.

### Page view and pictures

Use **+** and **−** to zoom and **0** to fit the image again. Arrow keys or **h j k l** pan while zoomed. **Space** and **Backspace** turn full pages. At fit size, **←** and **→** also turn full pages. **p** or **Esc** returns to text or closes the illustration. Open a short footnote with **Enter** or click its reference. External web links ask before opening a browser.

PDF reading order, repeated headers, columns and notes are inferred from the text layer. Switch to the original page for unusual layouts, formulas, diagrams and scans. A scanned cover automatically gives way to reflowed text on the next readable page. An explicitly selected page view stays on until you change it. Office and slide files are read as text, tables, images and notes. Their original page designs are not reproduced. Some math is simplified to Unicode or kept as source. Static SVG support excludes scripts and external references in embedded diagrams.

### Annotations

- **b** toggles a bookmark at your place. **a** writes a note on the first visible line or the active search result.
- **v** starts a selection. Move with **↑ ↓** and use **← →** to select individual words. Press **Space** to anchor one end and move to extend. **Enter** highlights, **a** annotates, **d** looks up a word and **y** sends the passage to your terminal clipboard with OSC 52. Some terminals disable clipboard access.
- **B** opens marks in the book. **Enter** jumps, **i** shows the full note, **e** edits, **D** asks before deletion, and **x** exports Markdown to a new file. In the library, **B** combines all books.
- **d** outside selection mode opens a dictionary prompt. This uses local dictionaries and the optional `sdcv` program.

Selections refer to the source passage across line wraps. If a resize makes a selection too large to fit, Peruse clears it with a warning. Search operates on individual text blocks, ignores case and starts near your current position. Large searches use compact location records, with a limit of one million hits. Expensive regular expressions time out.

## The library

Use **o** to open the file browser. **Enter** descends into a folder or opens a book. **←** goes up one level, **~** jumps home, **.** toggles hidden files, and **g** accepts a path. To follow a folder, go inside and press **a**, then confirm. Folder imports skip standalone images so cover art stays out of the library. Open any image directly to add it.

| On the shelf | Action |
| --- | --- |
| **Enter** / **c** | Read the selection or continue your most recent book |
| **/** | Match words in title, author, series or path. **Tab** keeps the results while you use shelf commands. **Esc** clears the filter |
| **s** | Sort by recent, title, author, series, progress or date added |
| **f** | Show all, in progress, new, favorites, finished, missing or a named shelf |
| **S** | Create a shelf or toggle membership. A book can belong to several. Empty shelves disappear |
| **\*** / **F** | Toggle favorite or finished status. Also works while reading |
| **i** / **I** | Book details or collection totals and reading time |
| **r** / **R** | Refresh tracked locations or stop tracking a folder |
| **E** | Review the latest import errors |
| **D** | Forget a book, including its reading history and notes, after confirmation |

A tracked book that disappears stays in the library marked missing. If the original path is gone, a rescan or direct open can reconnect an identical file by its contents. Separate copies stay separate while both exist. An edit in place preserves existing history. If the document's structure changes, old positions may point to different text. A forgotten path is excluded from automatic imports until you open or add that file explicitly. Forgetting or untracking never deletes book files.

Turning past the final page marks a book finished. Choose the next volume in series order if available, return to the shelf, stay on the last page, or start again. Reading time excludes menus and pauses after three minutes without input, except while automatic scrolling is on.

## Appearance

**s** or **z** hides the footer. **c** cycles Terminal, Dusk, Paper and Midnight. **+** and **−** set column width, and **2** enables two columns when at least 100 cells are available. **m** shows time remaining based on your selected pace. **A** toggles automatic line scrolling.

Press **,** to change these defaults, paragraph spacing, justification, illustrations, mouse capture or pace. Use the arrows and **Esc**. A single restore option brings the defaults back. For one session, try `peruse --quiet --no-mouse --width 60`.

Set `NO_COLOR=1` for monochrome output. Set `PERUSE_GRAPHICS` to `kitty`, `iterm`, `ansi` or `mono` to override detection. Peruse prefers character graphics under tmux and screen. Detailed scans are hard to read as character art. Use a graphics terminal or local OCR for those pages.

## Optional tools

Only install the helpers you need. They run locally when you open the relevant file or invoke the feature. Use trusted documents with third-party converters.

| Tool | Adds |
| --- | --- |
| Calibre's `ebook-convert` | Some Kindle variants, AZW4, CHM, LIT, LRF, PML, PMLZ, RB, SNB and TCR |
| DjVuLibre, including `ddjvu`, `djvused` and optionally `djvutxt` | DJV and DJVU pages, plus text where present |
| System libarchive with the Python `comics` extra | CBR and CB7 if supported by your libarchive build |
| `antiword` | Older binary DOC files |
| Pandoc with `--sandbox` | Org, reStructuredText, LaTeX, Typst, Textile, MediaWiki, OPML, Muse, txt2tags, DocBook and Jupyter notebooks, depending on version |
| Tesseract with language data | On-demand OCR for the current page, displayed without modifying the file |
| `sdcv` plus StarDict dictionaries | Offline definitions |

For the comics extra, install libarchive through your OS, then use `uv tool install 'peruse-reader[comics] @ git+https://github.com/yungibly/peruse'`. The complete extension list is available through `peruse --formats`. DRM-protected and encrypted books require a readable, unprotected copy.

## Scripting and data

```sh
peruse --add ~/Books "One more.epub"
peruse --refresh
peruse --list austen
peruse --print "One more.epub"
peruse --export "One more.epub" > book-notes.md
peruse --export > all-notes.md
```

The list command writes tab-separated status, percentage, title, author and path. Text extraction leaves reading history untouched. Shell redirection can overwrite files, while **x** in the marks view requires a new file.

Peruse stores paths, metadata, progress, preferences, marks and notes locally in `$XDG_DATA_HOME/peruse/library.sqlite3`, defaulting to `~/.local/share/peruse/library.sqlite3`. Set `PERUSE_HOME` to use a separate directory. Close all instances before copying the directory for backup. The database contains readable text, including your quotations and notes.
