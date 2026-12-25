# Peruse

A quiet terminal reader for books, documents and comics. Open a file, turn the page with **Space**, and quit with **q**. Run `peruse` tomorrow and the same passage is waiting, even if your terminal has changed size.

![The opening page of The Night Ferry in Peruse, with a centered column and a small progress line](docs/reading.svg)

## Try it

With [uv](https://docs.astral.sh/uv/), read the included short story in one command.

```sh
uvx --from git+https://github.com/yungibly/peruse peruse --demo
```

To keep the command, install it with `uv tool install git+https://github.com/yungibly/peruse` or `pipx install git+https://github.com/yungibly/peruse`. Peruse uses Python 3.11 or later. Use a modern VT-compatible terminal on Linux, macOS or Windows.

```sh
peruse "A Room of One’s Own.epub"
peruse research.pdf
peruse ~/Books
peruse -l
peruse woolf room
peruse
```

Opening a book adds it to your library in place. Opening a folder tracks it, including subfolders. The library refreshes when you visit it. A few words from the title, author, series or path open a unique match or show a short list.

## While reading

| Key | Action |
| --- | --- |
| **Space** / **←** | Turn the page forward or back |
| **↓** / **↑** | Move one line |
| **Tab** | Open your library |
| **t** / **g** | Browse contents or jump to a chapter, a PDF page or a percentage |
| **/** | Search the book. Move through matches with **n** and **N** |
| **Enter** / **u** | Follow a link or peek at a footnote, then jump back with **u** |
| **p** | See an illustration or switch between PDF text and the original page |
| **b** / **B** | Bookmark your place or browse marks and export notes |
| **v** / **a** | Select a passage or write a note |
| **s** | Hide or restore the progress line |
| **,** | Adjust reading preferences |
| **?** | Find a command by name and press **Enter** to run it |
| **q** | Save and quit |

Peruse starts with your terminal colors, a centered 68-cell column, and a single line for the chapter and progress. The screenshots use the optional Dusk colors. Try **2** for a two-page spread in a wide terminal, **+** or **−** to adjust the width, and **m** for estimated time left.

## Your library

![An example Peruse library with five titles, authors, formats and reading progress](docs/library.svg)

Press **o** to browse. Inside a folder, **a** adds its books. Use **/** to find a book, **\*** to favorite it, **S** to put it on a named shelf and **f** to filter. When you finish a volume, Peruse can offer the next one in the series.

State lives in a local SQLite database. No account or configuration file is needed. Books stay where you put them. Renamed files can recover their notes and position by content when the old path is gone.

## What opens

| Included | Formats |
| --- | --- |
| Books | EPUB 2 and 3, FictionBook and zipped FB2, compatible DRM-free MOBI, PalmDOC, PRC, AZW and AZW3 |
| Documents | PDF, XPS, OpenXPS, DOCX, DOCM, ODT, FODT and RTF |
| Text | HTML, XHTML, Markdown and plain text, including gzip and bzip2 text files |
| Slides | PowerPoint Open XML and OpenDocument presentations |
| Comics and images | CBZ, CBT, JPEG, PNG, WebP, GIF, TIFF, BMP, JPEG 2000, AVIF and static SVG |

Optional local tools add DjVu, CBR, CB7, legacy Word and ebook formats, Org, LaTeX, notebooks and more. Run `peruse --formats` for the extension list. [The guide](docs/guide.md#optional-tools) maps each format to its helper.

PDF text reflows in ordinary terminals. Scans open in page view. Kitty graphics and iTerm2 display full images in supported terminals. Elsewhere Peruse uses colored half blocks or monochrome characters. Press **O** for local OCR if Tesseract is installed.

[Reading guide](docs/guide.md) · [Development and tests](docs/development.md) · [CI](https://github.com/yungibly/peruse/actions/workflows/ci.yml)
