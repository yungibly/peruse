## Printed pages in your terminal

Open a PDF in Kitty or another supported graphics terminal. Press **w** to fill the width, then **Space** to move down the page with a little overlap. Use **D** for night reading and **p** to switch to reflowed text. Peruse remembers the view and where you stopped in each book.

![A PDF in Peruse](https://raw.githubusercontent.com/yungibly/peruse/v0.4.0/docs/pdf.png)

- Press **P** for a visual index of pages or illustrations. Open a thumbnail, type a page number or click a bookmarked page. In an illustrated book, **Esc** returns to your passage and **Enter** takes you to the illustration in the text.
- Drag a page to pan or use Ctrl with the scroll wheel to zoom around the pointer. PDF links work directly on the printed page. **u** jumps back.
- The library shows the selected book’s cover when there’s room. EPUB thumbnails open the full plate when the book provides one.
- Peruse checks for Kitty graphics and measures the terminal’s cells. Panning can reuse a page already in terminal memory. Graphics also work through tmux when passthrough is enabled. Text terminals still get reflow, captions and character art. OCR needs local Tesseract.

## Install or update

```sh
brew install yungibly/tap/peruse
peruse --demo
```

Already installed with Homebrew? Run `brew update && brew upgrade peruse`.

For a standalone build, choose Darwin for macOS, Linux for Linux, or Windows for Windows. Apple silicon uses arm64. Intel and AMD PCs use x86_64. Extract the whole archive and run `./peruse --demo` or `.\peruse.exe --demo` in a terminal. Keep the files together. The Python runtime is included. These binaries are unsigned by a developer certificate.

[Reading guide](https://github.com/yungibly/peruse/blob/v0.4.0/docs/guide.md) · [Build instructions](https://github.com/yungibly/peruse/blob/v0.4.0/docs/development.md#standalone-builds)

Peruse is distributed under GNU AGPL version 3. Download `peruse_reader-0.4.0.tar.gz` and `dependency-sources.tar` for corresponding source, including PyMuPDF and MuPDF. Each binary archive includes license notices. `SHA256SUMS` covers the archives.
