# Peruse

A quiet terminal reader for books, documents and comics. Press **Space** to turn the page, **q** to leave, then run `peruse` tomorrow. You’ll be at the same passage, even in a different-sized terminal.

![The first page of The Night Ferry in Peruse](docs/reading.png)

## Start reading

On macOS or Linux with [Homebrew](https://brew.sh), install Peruse and open the included short story.

```sh
brew install yungibly/tap/peruse
peruse --demo
```

Press **Enter** on the first page to read the footnote. **Esc** brings the whole page back. If you forget a shortcut, press **?** and type what you want to do.

[Download a standalone build](https://github.com/yungibly/peruse/releases/latest) for Windows, macOS or Linux. Extract the whole archive, keep its files together and run `peruse` or `.\peruse.exe` in your terminal. The runtime is included.

With [uv](https://docs.astral.sh/uv/), try it directly using `uvx --from git+https://github.com/yungibly/peruse peruse --demo`. To install from source, use `uv tool install git+https://github.com/yungibly/peruse` or `pipx install git+https://github.com/yungibly/peruse`. Source installs need Python 3.11 or later.

```sh
peruse "A Room of One’s Own.epub"
peruse research.pdf
peruse ~/Books
peruse woolf room
peruse -l
peruse
```

## Settle in

Peruse uses your terminal colors and centers one column of text. The chapter and progress appear quietly at the foot of the page when there’s something to show. **s** hides that line. Press **,** to try a different width, spacing or theme and see the change on the page. No configuration file is needed.

| To… | Press |
| --- | --- |
| Turn forward or back | **Space** or **←** |
| Move one line | **↓** or **↑** |
| Focus on one paragraph or stanza at a time | **V** then **↓** or **↑** |
| Look through the contents or jump to a page, chapter or percentage | **t** or **g** |
| Preview matches on the page or see them in a list | **/** then **↓ ↑** or **Tab** |
| Keep reading at a match and step between hits | **Enter** then **n** or **N** |
| Follow a link or read a footnote | **Enter** |
| Backtrack after a jump | **u** |
| Inspect an illustration or switch between original and reflowed pages | **p** |
| Browse thumbnails of pages or illustrations | **P** |
| Bookmark this spot or open your marks | **b** or **B** |
| Highlight, copy or annotate a passage | **v** or drag across text |
| Write a note | **a** |
| Switch books or see the whole library | **Ctrl+P** or **Tab** |

New EPUBs open at the start of the text when the book identifies it. **Home** takes you to the very front and **J** brings you back to the text. On a wide screen, try **2** for facing pages. For an estimate of time left, press **m**.

## Reading a PDF

![The original two-column page of The spare key, set against the terminal background](docs/paper.png)

In Kitty, Ghostty, WezTerm or iTerm2, open a PDF and press **Space**. Peruse sizes the type for your screen, keeps the printed layout and matches plain paper to your terminal when it can read its colors. Color plates open whole. Press **s** to hide the page number.

Use **/** to find a phrase on the page. Drag over words or press **v** to select them, then **Enter** to highlight, **a** to annotate or **y** to copy. **p** switches to reflowed text near the same passage.

For a closer look, **w** fills the width. **0** fits the entire page and **I** shows the original colors. **W** restores automatic sizing. Each book remembers its own view.

## Illustrated books

Press **P** for a visual index. Click a page or type its number and press **Enter**. In an illustrated EPUB, browse the pictures with **← →** and press **Esc** to return to the passage you left.

![Eight thumbnails in the page browser](docs/pages.png)

## Your library

![The library with titles, authors, progress and the selected book’s cover](docs/covers.png)

Open a file to add it in place. Open a folder to track it and its subfolders. On your next visit to the library, Peruse checks for changes. When there’s space below the books, you can see the passage where you stopped. A few words from a title, author, series or path open a unique match or show a short list.

Press **f** to browse by author, series, format, folder or reading status. Use **e** or right-click to see what you can do with a book. To organize several at once, press **x** on each and **S** to put them on a shelf. When you finish a volume, Peruse can offer the next one in the series.

Books stay where you put them. Your place, notes, shelves and preferences live in a local SQLite database. Export your notes to Markdown from **B** or run `peruse --export`.

## What opens

| Included | Formats |
| --- | --- |
| Books | EPUB 2 and 3, Kobo KEPUB, FictionBook and zipped FB2, compatible DRM-free MOBI, PalmDOC, PRC, AZW and AZW3 |
| Documents | PDF, XPS, OpenXPS, DOCX, DOCM, ODT, FODT and RTF |
| Text | HTML, XHTML, Markdown, plain text, TXTz and HTMLz, plus gzip, bzip2 and xz variants |
| Slides | PowerPoint Open XML and OpenDocument presentations |
| Comics and images | CBZ, CBT, JPEG, PNG, WebP, GIF, TIFF, BMP, JPEG 2000, AVIF and static SVG |

Run `peruse --formats` to check extensions and installed helpers. [Optional local tools](docs/guide.md#optional-tools) add DjVu, CBR, CB7, older Word and ebook formats, Org, LaTeX, notebooks and more. Encrypted books require an unprotected copy.

In text terminals, readable PDFs open as reflowed text. Scans and comics use character art when pixels are unavailable. Press **O** for local OCR with Tesseract. See [page view and pictures](docs/guide.md#page-view-and-pictures) for mouse controls, terminal support and overrides.

[Reading guide](docs/guide.md) · [Development and tests](docs/development.md) · [CI](https://github.com/yungibly/peruse/actions/workflows/ci.yml)

Screens captured with [tuipeek](https://github.com/yungibly/tuipeek).

Peruse is distributed under the [GNU Affero General Public License, version 3](LICENSE). [Build instructions and corresponding source](docs/development.md#standalone-builds) are available for the compiled releases.
