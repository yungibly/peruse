# Working on Peruse

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/). The development group includes the terminal emulator and test tools.

```sh
git clone https://github.com/yungibly/peruse
cd peruse
uv sync --locked --all-extras
uv run peruse --demo
uv run pytest -q
uv run ruff check src tests docs packaging
uv run ruff format --check src tests docs packaging
uv build
```

Use a temporary `PERUSE_HOME` to test reading history separately from your daily library.

## Walk through the terminal

[tuipeek](https://github.com/yungibly/tuipeek) drives the installed reader in a pseudo-terminal. To match CI, build the pinned revision with Ghostty graphics support. With Cargo’s bin directory on your path, run the following from the repository root.

```sh
cargo install --locked --git https://github.com/yungibly/tuipeek --rev ffa7b69dc1a8ef015a662c48c7d2ea712b09e7be tuipeek
uv run python docs/capture.py
```

The [walkthrough](capture.py) creates a temporary library, reads the bundled story, follows a footnote, changes views, drags a passage, writes a note and searches across paragraphs. It tries different window sizes and color modes, opens a generated illustrated PDF without terminal brand information, follows a page link, checks all eight thumbnails, pans and turns a page at fit width, toggles night view, reopens the book and checks text fallback and clean exit. It also opens [a two-column story](press.py) on dark and light backgrounds, previews search hits on the printed page and saves a selection. Look in `build/captures/` for the screenshots, or download the **terminal-screens** artifact from the **Terminal walkthrough** job in GitHub Actions.

Inspect the results at small and large sizes before updating the documentation. To refresh the published frames, run `cp build/captures/{reading,library,footnote,search,pdf,covers,pages,paper,paper-search}.png docs/` in Bash.

## How it fits together

- [The importers](../src/peruse/formats/) turn files into a [book](../src/peruse/model.py) with sections, styled blocks, links and positions. PDF, comic and other paged sources can load pages on demand. MuPDF operations share a lock.
- [Layout](../src/peruse/layout.py) wraps grapheme clusters by cell width. A position is a section, block and Unicode character offset. The database, annotations and jump history use these coordinates independently of the current window size.
- [Reading](../src/peruse/reading.py) composes a page or spread, overlays highlights and matches, and works with the [picture viewer](../src/peruse/pictures.py). The [screen](../src/peruse/screen.py) renders changed rows. The [terminal adapter](../src/peruse/terminal.py) owns raw input, the alternate screen and cleanup.
- [Paper](../src/peruse/paper.py) estimates a readable scale, finds breaks between lines and adapts paper colors. [Document geometry](../src/peruse/formats/doc_geometry.py) maps between source positions and normalized rectangles on the rotated page. Detailed glyph coordinates are loaded on demand. Explicit [OCR](../src/peruse/ocr.py) adds a temporary text layer to the open book.
- [The controller](../src/peruse/app.py) routes keys to the reader, library or a temporary panel. [The command catalog](../src/peruse/commands.py) powers the command finder. Update both when introducing a key.
- [The library](../src/peruse/library.py) keeps a SQLite index. Scanning and searching run outside the terminal input loop. Format metadata readers should stay cheap and avoid invoking external converters.

## Verification

CI installs the project on Linux, macOS and Windows. POSIX tests launch the actual entry point in a pseudo-terminal, feed keystrokes, resize it and inspect both the screen and restored terminal attributes. Controller tests cover reading interactions across platforms. Generated fixtures exercise parsers without placing ebook files in the repository.

The optional-tools job installs local converters and runs their integration tests. Unavailable optional helpers cause individual tests to skip locally. Graphics tests check output protocol framing and fallback cells. A native terminal check is still useful for cursor, color, mouse, zoom and display behavior in a particular emulator.

## Standalone builds

Peruse is licensed under the [GNU AGPL, version 3](../LICENSE). Every [release](https://github.com/yungibly/peruse/releases) includes an sdist with the code, lockfile, sample and build scripts. `dependency-sources.tar` includes the matching PyMuPDF and MuPDF sources, the Python packages used by the reader and Nuitka. We use the standard CPython 3.12 runtime. See `NOTICE.txt` and `licenses/` in a binary archive for the precise versions and license texts. Checksums for all downloads are in `SHA256SUMS`.

Use a clean checkout of the release tag, Python 3.12, a C compiler, uv and the commands below. The [native workflow](../.github/workflows/release.yml) records the host and target matrix. Build on the target operating system and architecture. On Windows, use the Visual Studio C++ build tools. On macOS, use the Xcode command line tools.

```sh
uv sync --locked --no-dev --group native --extra comics --no-editable --reinstall-package peruse-reader --python 3.12
uv run --no-sync python packaging/compile.py
uv run --no-sync python packaging/smoke.py build/native/launcher.dist/peruse
uv run --no-sync python packaging/archive.py Linux-x86_64
```

On Windows, use `peruse.exe` in the smoke test. Substitute the correct target label for the last command. Keep the entire resulting folder together. To generate corresponding source downloads, run `uv build --sdist` and `uv run --no-sync python packaging/archive.py sources`.

Pull requests exercise the unpacked programs and the generated Homebrew formula. A matching `vX.Y.Z` tag publishes these files after the checks pass. Only the tap job uses the repository secret `BREW_TAP_TOKEN` to check out and update `yungibly/homebrew-tap`. The final job installs the published formula from the public tap.
