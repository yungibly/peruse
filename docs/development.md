# Working on Peruse

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/). The development group includes the terminal emulator and test tools.

```sh
git clone https://github.com/yungibly/peruse
cd peruse
uv sync --locked --all-extras
uv run peruse --demo
uv run pytest -q
uv run ruff check src tests docs
uv run ruff format --check src tests docs
uv build
```

Use a temporary `PERUSE_HOME` to test reading history separately from your daily library.

## Walk through the terminal

[tuipeek](https://github.com/yungibly/tuipeek) drives the installed reader in a pseudo-terminal. To match CI, build the pinned revision with Ghostty graphics support. With Cargo’s bin directory on your path, run the following from the repository root.

```sh
cargo install --locked --git https://github.com/yungibly/tuipeek --rev ffa7b69dc1a8ef015a662c48c7d2ea712b09e7be tuipeek
uv run python docs/capture.py
```

The [walkthrough](capture.py) creates a temporary library, reads the bundled story, follows a footnote, changes views, drags a passage, writes a note and searches across paragraphs. It tries different window sizes and color modes, opens a generated PDF, turns a page at fit width and checks clean exit. Look in `build/captures/` for the screenshots, or download the **terminal-screens** artifact from the **Terminal walkthrough** job in GitHub Actions.

Inspect the results at small and large sizes before updating the documentation. To refresh the four published frames, run `cp build/captures/{reading,library,footnote,search}.png docs/` in Bash.

## How it fits together

- [The importers](../src/peruse/formats/) turn files into a [book](../src/peruse/model.py) with sections, styled blocks, links and positions. PDF, comic and other paged sources can load pages on demand. MuPDF operations share a lock.
- [Layout](../src/peruse/layout.py) wraps grapheme clusters by cell width. A position is a section, block and Unicode character offset. The database, annotations and jump history use these coordinates independently of the current window size.
- [Reading](../src/peruse/reading.py) composes a page or spread, overlays highlights and matches, and works with the [picture viewer](../src/peruse/pictures.py). The [screen](../src/peruse/screen.py) renders changed rows. The [terminal adapter](../src/peruse/terminal.py) owns raw input, the alternate screen and cleanup.
- [The controller](../src/peruse/app.py) routes keys to the reader, library or a temporary panel. [The command catalog](../src/peruse/commands.py) powers the command finder. Update both when introducing a key.
- [The library](../src/peruse/library.py) keeps a SQLite index. Scanning and searching run outside the terminal input loop. Format metadata readers should stay cheap and avoid invoking external converters.

## Verification

CI installs the project on Linux, macOS and Windows. POSIX tests launch the actual entry point in a pseudo-terminal, feed keystrokes, resize it and inspect both the screen and restored terminal attributes. Controller tests cover reading interactions across platforms. Generated fixtures exercise parsers without placing ebook files in the repository.

The optional-tools job installs local converters and runs their integration tests. Unavailable optional helpers cause individual tests to skip locally. Graphics tests check output protocol framing and fallback cells. A native terminal check is still useful for cursor, color, mouse, zoom and display behavior in a particular emulator.

Before distributing a build, review the licenses of all dependencies. In particular, [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license) is available under the GNU AGPL or a commercial license. This repository has no project license assigned.
