## Start reading

On macOS and Linux, install with Homebrew.

```sh
brew install yungibly/tap/peruse
peruse --demo
```

You can also download the archive for your machine. Choose Darwin for macOS, Linux for Linux, or Windows for Windows. Apple silicon uses arm64. Intel and AMD PCs use x86_64. Extract the whole archive and run `./peruse --demo` or `.\peruse.exe --demo` in a terminal. Keep the files together. The Python runtime is included. These binaries are unsigned by a developer certificate.

## New in 0.3

- The opening page hides redundant progress. Verse uses available margins to keep lines intact. Orphaned illustration captions in supported EPUBs get a searchable home in the contents.
- **/** previews matches on the page. **Tab** shows the full list, **Enter** keeps the passage and one **u** returns to your original place.
- **V** focuses a paragraph or stanza. Step through it with **j k** or the arrow keys. Your bookmarks and saved position follow the active passage.
- The library shows a few lines where you left off when space allows. **g** adds a clickable progress ruler. Returning from a PDF search restores page view and zoom.
- Leaving a dictionary or OCR panel stops the helper. Scanned pages still need a local Tesseract installation for OCR.

[Reading guide](https://github.com/yungibly/peruse/blob/v0.3.0/docs/guide.md) · [Build instructions](https://github.com/yungibly/peruse/blob/v0.3.0/docs/development.md#standalone-builds)

Peruse is distributed under GNU AGPL version 3. Download `peruse_reader-0.3.0.tar.gz` and `dependency-sources.tar` for corresponding source, including PyMuPDF and MuPDF. Each binary archive includes license notices. `SHA256SUMS` covers the archives.
