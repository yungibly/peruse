# Reading with Peruse

## First session

Launch `peruse` with no arguments. Press **Enter** to browse or **d** to try *The Night Ferry*. The sample includes a footnote on its first page in a typical 80×24 terminal. Press **Enter** on that page to read the note, then **Esc** to return.

![A footnote opens underneath its reference while the paragraph stays visible](footnote.png)

Peruse saves your position periodically and when you leave a book. A plain `peruse` resumes your most recent available book, or shows the library if you finished it. Once you’ve added your own books, they take priority over the sample. To go straight to the shelf, run `peruse -l`.

On the first open, Peruse looks for the EPUB start-of-text landmark or guide. It can also recognize the opening of many Project Gutenberg books and separate a trailing license from reading progress. **Home** goes to the front, **J** to the start of the text. You can still search the whole file, browse the contents and read the license from the completion menu.

Some illustrated editions include the captions but omit the plates. When Peruse can identify these detached captions, it puts them in **Illustration captions** in the contents. Follow a caption with **Enter** to return to the relevant passage. For books with a separate gallery after the ending, such as the illustrated Gutenberg edition of *The Raven*, choose **View illustrations** when you finish. The pictures are also available from **P**.

Press **t** then **/** to filter the contents. Searching for `Chapter 32` or `32` uses the same chapter numbering as **g**. This works even when the book prints chapter numbers in Roman numerals.

## Getting around

| In a book | Action |
| --- | --- |
| **Space**, **→**, **l**, **PgDn**, **Ctrl+F** | Next page |
| **←**, **h**, **Backspace**, **PgUp**, **Ctrl+B** | Previous page |
| **↓**, **j** / **↑**, **k** | Next or previous line |
| **Ctrl+D** / **Ctrl+U** | Half a screen down or up |
| **Home** / **J** / **End** or **G** | Beginning of file, start of text or last page of the text |
| **t** | Preview chapters in the contents. Type **/** to filter entries |
| **L** or **]** / **H** or **[** | Next or previous chapter |
| **g** | Jump. Enter a chapter number, a physical page number for paged files, or a percentage such as `42%` |
| **/** | Search the whole book, including illustration captions. Press **Ctrl+R** to switch between text and regular expressions |
| **n** / **N** | Next or previous match, wrapping at the ends |
| **u** or **Ctrl+O** / **U** | Go back or forward through jumps |
| **Enter** or **f** | Follow a visible link, inspect a footnote or open a figure. A list appears when several are visible |
| **p** | View the original page or choose an illustration |
| **P** | Browse pages or illustrations |
| **O** | Recognize text on the current scan or open picture with Tesseract |
| **i** | Metadata, file location, shelves and reading time |
| **r** | Reload the file at the current location |
| **Ctrl+P** | Switch books. Press **Enter** to go back to the previous book or type to filter |
| **Tab** / **o** / **.** | Library, file browser or the current book’s folder |
| **?**, **:** or **F1** | Searchable command list in the reader, library or browser |
| **Esc** | Back out of the current view or clear a search highlight |
| **q** | Quit from the book or library. Inside most panels, this returns to the previous view |
| **Ctrl+C** | Exit even while typing |
| **Ctrl+L** | Repaint the terminal |

In a text field, use **↑** and **↓** to choose a result or move between lines in a note. **Enter** accepts and **Esc** cancels. Use **Ctrl+U** to clear back to the start, **Ctrl+W** to remove a word, and **Home** or **End** to move the cursor. You can paste a path, query or note.

The wheel scrolls the book. In terminals at least 72 cells wide, click the outer two cells on either side of a text page to turn back or forward. Footer shortcuts are clickable. Right-click the margin for commands.

**g** opens a ruler showing your current position. Click anywhere along it to jump, or type a chapter number, a page number for a paged document, or a percentage such as `45%`. **u** takes you back.

### Keep your place

Press **V** to bring one paragraph or stanza into focus. Use **↓ ↑** or **j k** to step through it, including shorter stops in long paragraphs. **Space** still turns a whole page. **V** returns to normal reading. If you leave while focused, Peruse saves that passage. Dimming only lasts for this session.

### Finding a passage

![Search results for keeper with the selected passage in context](search.png)

Press **/** and type a few words. Results begin near your current place. Use **↑ ↓** to preview a match on the page and **Tab** to switch between the page and the result list. Standalone illustrations and very short windows use the list. **Esc** cancels the preview without moving you or replacing your last search.

Press **Enter** to keep reading at a match. **n** and **N** step through the results. One **u** returns to your original passage even after visiting several matches. **/** reopens the last search so you can browse it again or type a new one.

Plain search ignores case, Latin accents, discretionary hyphens and differences in whitespace. It matches straight and curly quotation marks, canonically equivalent Unicode spellings and phrases across paragraphs in the same section. Regular expressions run on individual source blocks. Large searches use compact position records, with a limit of one million hits. Expensive regular expressions time out.

### Page view and pictures

In a graphics terminal a new PDF opens on the printed page. Peruse measures the type and tries to break between lines. **Space** moves through the page with a little overlap and skips empty bottom margins. **0** shows the full sheet, including printed page numbers. In a text terminal, Peruse opens reflowed text when available. **p** switches between the two near the same words. Each book remembers the view, position, zoom and colors. Marking it unread resets the view.

![A search for station on the printed page, with the current result highlighted and another underlined](paper-search.png)

When Peruse can locate the letters, searching, selecting and annotating work directly on the PDF. **/** highlights the active hit in amber and underlines nearby matches. **u** restores the original page and zoom. Some files provide text without reliable positions. In those cases, search opens the passage in text view.

Plain paper follows the current Peruse theme or the terminal’s reported foreground and background. Photos and color plates usually keep their printed colors. **I** restores the original palette for diagrams, charts or pages you want to inspect exactly as printed.

| On a page | Action |
| --- | --- |
| **w**, **0** | Fit to width, fit the whole page |
| **W** | Return to automatic sizing on a document |
| **I** | Switch between the original colors and automatic paper |
| **Space**, **Backspace** | Move down or up one screen with a little overlap. At the edge, continue to the adjacent page |
| **PgDn**, **PgUp** | Turn a whole page at any zoom |
| **+**, **−** | Zoom in or out |
| **Arrow keys**, **h j k l** | Pan when enlarged. At fit size, turn pages |
| **D** | Switch between light and dark paper |
| **s** | Hide or show the footer |
| **O** | Recognize scanned text with local Tesseract |

Drag across words to select, or right-click a word to see available actions. For keyboard selection, press **v**, move with the arrows and press **Space** to start extending the selection. **Enter** saves a highlight, **a** adds a note and **y** copies through the terminal clipboard. Saved highlights appear as gold underlines. **B** lists your marks.

Drag a blank area to pan, or **Ctrl**-drag anywhere. Scroll to move vertically and hold **Ctrl** while scrolling to zoom around a point if your terminal forwards those events. Click an internal PDF link or press **Enter** to follow a visible link. External web links ask before opening a browser. **Esc** clears a match or resets manual zoom first, then closes the picture or returns to text.

On a scan with no text layer, **p** asks local Tesseract to recognize the current page and opens the result in text view. **O** shows a preview with actions to read, find or copy. Recognized pages are searchable for as long as the book stays open. The source file is unchanged. After reopening a scan, recognize the page again to see its highlights. Saved quotations remain in **B**.

Press **P** to see thumbnails. Arrows move between them, **PgDn** and **PgUp** move a screenful, and typing a number selects it directly. **Enter** opens the selected page. **Esc** cancels. A diamond marks a bookmarked page. Text terminals show excerpts for pages with a text layer.

Inline illustrations default to Auto. A compatible graphics terminal displays pictures alongside the prose. Other terminals show captions. Choose On in preferences for previews made of terminal characters. **p** inspects an illustration on the current page. **P** opens the book’s illustrations in reading order. Choose one with **Enter**, then use **←** and **→** to browse, **Esc** to return to your place or **Enter** again to read at the illustration.

Open a footnote with **Enter** or click its reference. Use **↑ ↓** to read long notes and **Esc** to close. External web links ask before opening a browser.

PDF reading order, repeated headers, columns and notes are inferred from the text layer. Try the original page for unusual layouts, formulas, diagrams and scans. In text view, a scanned cover gives way to reflowed text on the next readable page. Office and slide files are read as text, tables, images and notes. Their original page designs are not reproduced. Some math is simplified to Unicode or kept as source. Static SVG support excludes scripts and external references in embedded diagrams.

### Annotations

- **b** toggles a bookmark at your place. **a** writes a note on the first visible line or the active search result.
- **v** starts a selection. Move with **↑ ↓** and use **← →** to select individual words. Press **Space** to anchor one end and move to extend. You can also drag across a passage or right-click a word. **?** shows selection actions.
- **Enter** highlights, **a** annotates, **/** finds the selected text, **d** looks up a word and **y** sends the passage to your terminal clipboard with OSC 52. Some terminals disable clipboard access.
- **B** opens marks in the book and focuses the mark you just saved. Use **/** to find a quotation or note and **Tab** to leave the search field on a match. **Enter** jumps, **i** shows the full note, **e** edits, **D** asks before deletion, and **x** exports Markdown to a new file. In the library, **B** combines all books.
- **d** outside selection mode opens a dictionary prompt. This uses local dictionaries and the optional `sdcv` program.

Selections refer to the source passage across line wraps. If a resize makes a selection too large to fit, Peruse clears it with a warning.

## The library

When there’s room, a graphics terminal shows the selected book’s cover and reading progress. Click the cover to open the book. The preview disappears on narrow screens, during multi-select or when illustrations are set to Off.

Use **o** to open the file browser. **Enter** descends into a folder or opens a book. **←** goes up one level, **~** jumps home, **.** toggles hidden files, and **g** accepts a path. You can also paste a path on the welcome screen. To follow a folder, go inside and press **a**, then confirm. Folder imports skip hidden files, hidden folders and standalone images so cover art stays out of the library. Open any of these files directly to add it.

| On the shelf | Action |
| --- | --- |
| **Enter** / **c** | Read the selection or continue your most recent book |
| **/** | Match words in title, author, series or path. **Tab** keeps the results while you use shelf commands. **Esc** clears the filter |
| **s** | Sort by recent, title, author, series, progress or date added |
| **f** | Browse by status, favorites, shelf, author, series, format or folder |
| **e** or right-click | Actions for the current book or selection. Also works on a file or folder in the browser |
| **x** / **X** | Select one book and move down, or select or clear all results. **Esc** clears your selection before clearing filters |
| **S** | Create a shelf or toggle membership. Choose a shelf and press **r** to rename or **D** to remove it. Books and notes stay in the library |
| **\*** / **F** | Toggle favorite or finished status. Also works while reading |
| **i** / **I** | Book details or collection totals and reading time |
| **r** / **R** | Refresh locations or manage tracked folders. In the folder list, **m** relocates an offline folder and **D** stops tracking |
| **E** | Review the latest import errors |
| **D** | Forget a book, including its reading history and notes, after confirmation |

To organize a series, press **f**, choose the series, press **X** and then **S**. Favorites, finished status and forgetting also work on selections. **e** → **Mark unread** resets progress while keeping notes, bookmarks and reading time. A book can belong to several shelves. Empty shelves disappear.

If there’s space, the library shows a few lines from the selected book where you stopped. Peruse saves this short excerpt locally with your reading position. It never needs to open a book or run OCR to fill in the library. Marking a book unread clears its saved excerpt.

A book that disappears stays in the library marked missing. If it has moved outside the tracked folders, press **Enter** on the missing entry and paste its new path. Peruse verifies that the contents match before moving your history. A rescan can find an identical file in a tracked folder or beside the original. Separate copies stay separate while both exist.

An edit in place keeps existing history. When a file at the same path changes and Peruse cannot find the original, it treats the change as an edit. If the document’s structure changes, old positions may point to different text. A forgotten path is excluded from automatic imports until you open or add that file explicitly. Forgetting or untracking never deletes book files.

Turning past the final page marks a book finished. Choose the next volume in series order if available, return to the shelf, stay on the last page, or start again. Reading time excludes menus and pauses after three minutes without input, except while automatic scrolling is on.

## Appearance

**s** or **z** hides the footer and gives the line back to the text. **c** cycles Terminal, Dusk, Paper and Midnight. **+** and **−** set column width, initially 74 cells where space permits. **2** enables two columns when at least 100 cells are available. **m** shows time remaining based on your selected pace. **A** toggles automatic line scrolling.

Press **,** to preview these settings on the page and adjust paragraph spacing, justification, illustrations, mouse capture or pace. The time estimate can cover a book or the current chapter. The pace counts roughly two Han or kana characters per word. Use the arrow keys to make changes and **Esc** to return. **Restore defaults** asks before resetting. For one session, try `peruse --quiet --no-mouse --width 60`.

Peruse detects Kitty graphics (including Ghostty and WezTerm) and iTerm2. It can also ask an unidentified terminal directly without pausing startup. Under tmux, Kitty graphics require passthrough on the outer terminal. If tmux blocks the query, Peruse falls back to text or character art. GNU Screen uses the fallback too.

Set `NO_COLOR=1` for monochrome output. To override detection, set `PERUSE_GRAPHICS` to `kitty`, `iterm`, `ansi` or `mono`. Detailed scans are hard to read as character art. Use a graphics terminal or local OCR for those pages.

Peruse uses the terminal’s palette on displays with 16 or fewer colors. Font coverage, right-to-left shaping and some emoji widths depend on the terminal. Search, selections and exported quotations use the text’s logical order.

## Compressed text and ebooks

The built-in loaders accept `.kepub`, `.kepub.epub`, `.fbz` and `.fb2.zip`. For a single HTML or text document in a ZIP file, use `.htmlz`, `.html.zip`, `.txtz` or `.txt.zip`. The archive can include relative images and `metadata.opf`. Files ending in `.txt`, `.md` or `.html` can also be compressed with gzip, bzip2 or xz.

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
