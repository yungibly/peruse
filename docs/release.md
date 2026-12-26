## Read the printed page

Open a PDF in Kitty, Ghostty, WezTerm or iTerm2 and press **Space**. Peruse keeps the typefaces and columns, sizes the page for reading and matches plain paper to your terminal colors when available. Press **s** to hide the page number.

![The spare key, a two-column PDF in Peruse](https://raw.githubusercontent.com/yungibly/peruse/v0.5.0/docs/paper.png)

- **/** finds a phrase on the original page. **n** and **N** visit the results. **u** restores your place and zoom.
- Drag across printed words or press **v**. **Enter** highlights, **a** adds a note and **y** copies. Drag the margin or **Ctrl**-drag to pan.
- **p** switches between the printed page and reflow near the same passage. **0** fits the full sheet, **w** fills the width and **W** returns to automatic sizing. **I** restores printed colors.
- On a scanned page, **p** uses local Tesseract if installed. Recognized text is searchable and selectable while the book stays open.
- In ebooks, quiet mode gives the footer row back to the text. The default column is a little wider. Filtering Contents for *Chapter 32* works with Roman numerals. Closing galleries in illustrated editions such as *The Raven* are available when you finish the text.

## Install or update

```sh
brew install yungibly/tap/peruse
peruse --demo
```

Already installed with Homebrew? Run `brew update && brew upgrade peruse`.

For a standalone build, choose Darwin for macOS, Linux for Linux, or Windows for Windows. Apple silicon uses arm64. Intel and AMD PCs use x86_64. Extract the whole archive and run `./peruse --demo` or `.\peruse.exe --demo` in a terminal. Keep the files together. The Python runtime is included. These binaries are unsigned by a developer certificate.

[Reading guide](https://github.com/yungibly/peruse/blob/v0.5.0/docs/guide.md) · [Build instructions](https://github.com/yungibly/peruse/blob/v0.5.0/docs/development.md#standalone-builds)

Peruse is distributed under GNU AGPL version 3. Download `peruse_reader-0.5.0.tar.gz` and `dependency-sources.tar` for corresponding source, including PyMuPDF and MuPDF. Each binary archive includes license notices. `SHA256SUMS` covers the archives.
