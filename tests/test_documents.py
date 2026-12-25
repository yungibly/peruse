"""Tiny local documents exercise both text and pixel representations."""

from __future__ import annotations

import io
import shutil
import struct
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

import pymupdf
import pytest
from PIL import Image

from peruse.formats import documents, metadata, open_book, supported
from peruse.model import BookError, Entry, Metadata, Position


def _image(color="red", fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (64, 32), color).save(buf, fmt)
    return buf.getvalue()


def _pdf(path: Path, count=5):
    with pymupdf.open() as doc:
        doc.set_metadata({"title": "A Year in the Mountains", "author": "Ema Brown"})
        for i in range(count):
            page = doc.new_page(width=400, height=600)
            if i == count - 1:
                page.insert_image(page.rect, stream=_image())
                continue
            page.insert_text((30, 25), f"Mountain Tales   •   {i + 1}")
            page.insert_text((30, 96), "Walk the pass", fontsize=20, fontname="hebo")
            page.insert_text(
                (30, 150), "In the moun-\ntains, it was already spring.", fontname="heit"
            )
            page.insert_text((30, 220), "Turn the page")
            page.insert_text((198, 588), str(i + 1))
        doc[0].insert_link(
            {
                "kind": pymupdf.LINK_GOTO,
                "from": pymupdf.Rect(30, 205, 106, 225),
                "page": 1,
                "to": pymupdf.Point(0, 0),
            }
        )
        doc.set_toc([[1, "Part I", 1], [2, "The forest", 2]])
        doc.save(path)


def test_pdf_text_toc_links_and_lazy_original_pages(tmp_path, monkeypatch):
    path = tmp_path / "record.PDF"
    _pdf(path)
    assert metadata(path) == Metadata("A Year in the Mountains", "Ema Brown")
    calls = []
    original = pymupdf.Page.get_text

    def text(page, *args, **kwargs):
        calls.append(page.number)
        return original(page, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_text", text)
    book = open_book(path)
    try:
        assert len(book.sections) == 5 and not calls
        assert book.toc == [Entry("Part I", Position()), Entry("The forest", Position(1), 1)]
        one = book.sections[0]
        assert one.title == "Part I"
        assert [b.text for b in one.blocks] == [
            "Walk the pass",
            "In the mountains, it was already spring.",
            "Turn the page",
        ]
        assert one.blocks[0].kind == "h1"
        assert one.blocks[0].spans[0].style == "bold"
        assert all(
            s.style == "italic" and s.end <= len(one.blocks[1].text) for s in one.blocks[1].spans
        )
        assert book.targets[one.blocks[-1].spans[-1].href] == Position(1)
        calls.clear()
        assert book.sections[:1] == [one] and not calls
        assert book.sections[-1].blocks[0].kind == "image"
        scan = book.page(4, 240)
        assert scan.size == (240, 360) and scan.getpixel((120, 180)) == (255, 0, 0)
        assert book.page(0, 160).size == (160, 240)
        with pytest.raises(IndexError):
            _ = book.sections[5]
        with pytest.raises(IndexError):
            _ = book.sections[-6]
    finally:
        book.close()
        book.close()


def test_pdf_open_scan_and_search_can_interleave(tmp_path):
    path = tmp_path / "parallel.pdf"
    _pdf(path, 12)
    book = open_book(path)
    try:

        def task(n):
            if n % 3 == 0:
                return metadata(path).title == book.meta.title
            if n % 3 == 1:
                return book.page(n % 11, 200).width == 200
            return book.sections[n % 11].blocks[0].text == "Walk the pass"

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert all(pool.map(task, range(36)))
    finally:
        book.close()


def test_two_column_pdf_and_preserved_code(tmp_path):
    path = tmp_path / "layout.pdf"
    with pymupdf.open() as d:
        p = d.new_page(width=400, height=600)
        for row in range(3):
            for x, column in ((50, "Left"), (230, "Right")):
                p.insert_text((x, 100 + row * 50), column + str(row))
        p.insert_text((40, 400), "    if done:\n        return 1", fontname="cour")
        d.save(path)
    book = open_book(path)
    try:
        assert [block.text for block in book.sections[0].blocks] == [
            "Left0",
            "Left1",
            "Left2",
            "    if done:\n        return 1",
            "Right0",
            "Right1",
            "Right2",
        ]
        assert book.sections[0].blocks[3].kind == "pre"
    finally:
        book.close()


def test_encrypted_and_broken_pdf_are_actionable(tmp_path):
    path = tmp_path / "locked.pdf"
    with pymupdf.open() as d:
        d.new_page()
        d.save(path, user_pw="reader", owner_pw="owner", encryption=pymupdf.PDF_ENCRYPT_AES_256)
    with pytest.raises(BookError, match="encrypted"):
        open_book(path)
    path.write_bytes(b"")
    assert metadata(path).title == "locked"
    with pytest.raises(BookError):
        open_book(path)


def test_xps_and_svg_vector_pages(tmp_path):
    svg = tmp_path / "cover.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
        '<rect width="100" height="50" fill="red"/></svg>'
    )
    xps = tmp_path / "spread.xps"
    with ZipFile(xps, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
        <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
        <Default Extension="fdseq" ContentType="application/vnd.ms-package.xps-fixeddocumentsequence+xml"/>
        <Default Extension="fdoc" ContentType="application/vnd.ms-package.xps-fixeddocument+xml"/>
        <Default Extension="fpage" ContentType="application/vnd.ms-package.xps-fixedpage+xml"/></Types>""",
        )
        z.writestr(
            "_rels/.rels",
            """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
        <Relationship Id="rId1" Type="http://schemas.microsoft.com/xps/2005/06/fixedrepresentation" Target="/doc.fdseq"/>
        </Relationships>""",
        )
        z.writestr(
            "doc.fdseq",
            """<FixedDocumentSequence xmlns="http://schemas.microsoft.com/xps/2005/06">
        <DocumentReference Source="/one.fdoc"/></FixedDocumentSequence>""",
        )
        z.writestr(
            "one.fdoc",
            """<FixedDocument xmlns="http://schemas.microsoft.com/xps/2005/06">
        <PageContent Source="/page.fpage"/></FixedDocument>""",
        )
        z.writestr(
            "page.fpage",
            """<FixedPage xmlns="http://schemas.microsoft.com/xps/2005/06"
        Width="100" Height="50" xml:lang="en-US">
        <Path Fill="#ff0000" Data="M 0,0 L 100,0 100,50 0,50 Z" /></FixedPage>""",
        )
    for path in (xps, svg):
        book = open_book(path)
        try:
            image = book.page(0, 200)
            assert image.size == (200, 100) and image.getpixel((100, 50)) == (255, 0, 0)
            assert book.sections[0].blocks[0].kind == "image"
        finally:
            book.close()


@pytest.mark.parametrize("ext", [".cbz", ".cbt", ".cb7"])
def test_natural_sort_metadata_and_lazy_comic_decoding(tmp_path, ext):
    path = tmp_path / ("volume" + ext)
    content = {
        "issue/p10.PNG": _image("blue"),
        "issue/p2.png": _image("red"),
        "__MACOSX/._cover.png": _image(),
        ".thumb.png": _image(),
        "ComicInfo.xml": b"""<ComicInfo><Series>Super Cat</Series><Number>7</Number>
        <Writer>A Kitty</Writer><Pages><Page Image="1" Bookmark="Interlude"/></Pages></ComicInfo>""",
    }
    if ext == ".cbz":
        with ZipFile(path, "w") as archive:
            for key, data in content.items():
                archive.writestr(key, data)
    elif ext == ".cbt":
        with tarfile.open(path, "w:") as archive:
            for key, data in content.items():
                info = tarfile.TarInfo(key)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    else:
        try:
            import libarchive
        except (ImportError, OSError, TypeError, AttributeError):
            pytest.skip("Optional libarchive unavailable")
        if "7zip" not in libarchive.ffi.WRITE_FORMATS:
            pytest.skip("The installed libarchive cannot create 7z fixtures")
        with libarchive.file_writer(str(path), "7zip") as archive:
            for key, data in content.items():
                archive.add_file_from_memory(key, len(data), data)
    book = open_book(path)
    try:
        assert len(book.sections) == 2
        assert (book.meta.title, book.meta.author) == ("Super Cat #7", "A Kitty")
        if ext == ".cbz":
            assert metadata(path) == book.meta
        assert book.toc == [Entry("Interlude", Position(1))]
        assert book.sections[1].title == "Interlude"
        assert book.page(0, 32).getpixel((0, 0)) == (255, 0, 0)
        assert book.image(book.sections[1].blocks[0].image).getpixel((0, 0)) == (0, 0, 255)
    finally:
        book.close()


def test_bad_comic_page_only_fails_when_requested(tmp_path):
    path = tmp_path / "bad.cbz"
    with ZipFile(path, "w") as archive:
        archive.writestr("page-2.png", b"broken")
        archive.writestr("page-1.png", _image())
    book = open_book(path)
    try:
        assert book.page(0, 32).size == (32, 16)
        with pytest.raises(BookError):
            book.page(1, 32)
    finally:
        book.close()
    with ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", b"empty")
    with pytest.raises(BookError, match="no readable pages"):
        open_book(path)


def test_tiff_pages_and_transparent_png(tmp_path):
    tiff = tmp_path / "spread.TIFF"
    Image.new("RGB", (40, 60), "red").save(
        tiff, save_all=True, append_images=[Image.new("RGB", (40, 60), "blue")]
    )
    book = open_book(tiff)
    assert len(book.sections) == 2
    assert book.page(1, 20).getpixel((0, 0)) == (0, 0, 255)
    assert book.page(0, 20).getpixel((0, 0)) == (255, 0, 0)
    book.close()
    png = tmp_path / "drawing.png"
    Image.new("RGBA", (40, 60), (0, 0, 255, 0)).save(png)
    book = open_book(png)
    assert book.image("0").getpixel((0, 0)) == (255, 255, 255)
    book.close()


def _palm(path, kind, encrypted=False):
    body = b"<html><body><h1>Heading</h1><p>Short tale</p></body></html>"
    header = b"Palm title".ljust(60, b"\0") + kind + bytes(8) + struct.pack(">H", 2)
    record = struct.pack(">HHIHHHH", 1, 0, len(body), 1, 4096, int(encrypted), 0)
    if kind == b"BOOKMOBI":
        record += b"MOBI" + struct.pack(">IIIII", 232, 2, 65001, 289, 6) + bytes(208)
        record += b"EXTH" + struct.pack(">IIII", 24, 1, 100, 12) + b"Jane"
    directory = struct.pack(">IIIIH", 96, 1, 96 + len(record), 2, 0)
    path.write_bytes(header + directory + record + body)


@pytest.mark.parametrize("ext", [".pdb", ".mobi", ".prc", ".azw"])
def test_palmdoc_and_mobi(tmp_path, ext):
    path = tmp_path / ("tale" + ext)
    _palm(path, b"TEXtREAd" if ext == ".pdb" else b"BOOKMOBI")
    book = open_book(path)
    try:
        assert book.meta == metadata(path)
        assert book.meta.title == "Palm title"
        if ext != ".pdb":
            assert book.meta.author == "Jane"
        assert book.sections[0].blocks[-1].text == "Short tale"
        assert book.page(0, 200).width == 200
    finally:
        book.close()


def test_encrypted_kindle_is_not_converted(tmp_path):
    path = tmp_path / "tale.azw3"
    _palm(path, b"BOOKMOBI", encrypted=True)
    with pytest.raises(BookError, match="DRM-free"):
        open_book(path)


def test_optional_format_explains_missing_tool_without_running_at_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    for ext, tool in [
        (".lit", "Calibre"),
        (".doc", "antiword"),
        (".rst", "pandoc"),
        (".djvu", "DjVuLibre"),
    ]:
        path = tmp_path / ("book" + ext)
        path.write_bytes(b"")
        assert supported(path) and documents.metadata(path) == Metadata("book")
        with pytest.raises(BookError, match=tool):
            open_book(path)


@pytest.mark.skipif(not shutil.which("pandoc"), reason="Optional Pandoc absent")
def test_pandoc_sandboxed_local_markup(tmp_path):
    path = tmp_path / "A story.org"
    path.write_text("* Hello\n*Bold*.", encoding="utf-8")
    book = open_book(path)
    assert book.toc[0].title == "Hello"
    assert book.sections[0].blocks[1].spans[0].style == "bold"


def test_inline_figures_notice_footnotes_and_ignore_scan_noise(tmp_path):
    path = tmp_path / "illustrated.pdf"
    with pymupdf.open() as d:
        p = d.new_page(width=400, height=600)
        text = "A drawing from the hills"
        p.insert_text((30, 120), text, fontsize=12)
        p.insert_text((30 + pymupdf.get_text_length(text, fontsize=12), 116), "1", fontsize=8)
        p.insert_image(pymupdf.Rect(40, 200, 180, 270), stream=_image())
        p.insert_text((30, 350), "The path winds up the valley to the east.", fontsize=12)
        p.insert_text((30, 510), "1 See the notes on drawings.", fontsize=8)
        p = d.new_page(width=400, height=600)
        p.insert_image(p.rect, stream=_image("blue"), keep_proportion=False)
        p.insert_text((32, 34), "Digitized by the archive")
        p.insert_text((200, 580), "2")
        p = d.new_page(width=10, height=20000)
        p.draw_rect(p.rect, color=(1, 0, 0), fill=(1, 0, 0))
        d.save(path)
    book = open_book(path)
    try:
        blocks = book.sections[0].blocks
        assert blocks[0].text == "A drawing from the hills¹"
        href = next(s.href for s in blocks[0].spans if s.style == "link")
        assert book.notes[href] == "See the notes on drawings."
        assert book.targets[href] == Position(0, 3)
        assert blocks[1].kind == "image"
        fig = book.image(blocks[1].image)
        assert 1.98 < fig.width / fig.height < 2.02
        assert fig.getpixel((10, 10)) == (255, 0, 0)
        assert book.sections[1].blocks[0].kind == "image"
        assert book.page(1, 400).getpixel((100, 100)) == (0, 0, 255)
        tail = book.page(2, 3600)
        assert 0 < tail.width < 10 and tail.height <= 6144
    finally:
        book.close()


@pytest.mark.skipif(not shutil.which("pdflatex"), reason="Optional pdfLaTeX absent")
def test_real_latex_technical_paper(tmp_path):
    import subprocess

    src = tmp_path / "paper.tex"
    src.write_text(
        r"""\documentclass[twocolumn]{article}
\title{A field guide to mountain streams}
\author{J. Kite}
\begin{document}
\maketitle
\section{Introduction}
The first result\footnote{This footnote describes the sampling design.} appears in the first column.
We use supplies sourced from many different regions and evaluate the results of these experiments.
The method is specified here as an example of simple published findings.
\begin{equation}
 a^2 + b^2 = c^2
\end{equation}
\subsection{Findings}
The left side ends with some extra prose.
\newpage
\section{Discussion}
The second column discusses results.
We use supplies sourced from many different regions and evaluate the results of these experiments.
A short demonstration of technical typesetting for a reader.
\end{document}""",
        encoding="ascii",
    )
    subprocess.run(
        ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", src.name],
        cwd=tmp_path,
        capture_output=True,
        timeout=30,
        check=True,
    )
    book = open_book(src.with_suffix(".pdf"))
    try:
        blocks = book.sections[0].blocks
        text = "\n".join(b.text for b in blocks)
        assert (
            text.index("1 Introduction")
            < text.index("published findings.")
            < text.index("2 Discussion")
        )
        assert "column. We use supplies sourced from many different regions" in text
        assert "a² + b² = c²" in text
        assert "This footnote describes the sampling design." in book.notes.values()
        assert blocks[-1].text != "1"
    finally:
        book.close()


def test_real_stored_cbr(tmp_path):
    """Construct a RAR 4 archive with one stored file. No RAR CLI required."""
    import zlib

    try:
        import libarchive
    except (ImportError, OSError, TypeError, AttributeError):
        pytest.skip("Optional libarchive unavailable")

    if "rar" not in libarchive.ffi.READ_FORMATS:
        pytest.skip("The installed libarchive lacks RAR support")

    def header(kind, flags, payload):
        body = struct.pack("<BHH", kind, flags, len(payload) + 7) + payload
        return struct.pack("<H", zlib.crc32(body) & 0xFFFF) + body

    body = _image()
    name = b"page1.png"
    info = struct.pack(
        "<IIBIIBBHI", len(body), len(body), 2, zlib.crc32(body), 0, 20, 0x30, len(name), 0x20
    )
    path = tmp_path / "issue.cbr"
    path.write_bytes(
        b"Rar!\x1a\x07\x00"
        + header(0x73, 0, bytes(6))
        + header(0x74, 0x8000, info + name)
        + body
        + header(0x7B, 0, b"")
    )
    book = open_book(path)
    try:
        assert book.image(book.sections[0].blocks[0].image).size == (64, 32)
    finally:
        book.close()


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("djvused", "ddjvu", "c44")),
    reason="Optional DjVuLibre absent",
)
def test_djvulibre_end_to_end(tmp_path):
    import subprocess

    ppm = tmp_path / "photo.ppm"
    ppm.write_bytes(_image("blue", "PPM"))
    path = tmp_path / "photo.djvu"
    subprocess.run(["c44", str(ppm), str(path)], timeout=15, capture_output=True, check=True)
    book = open_book(path)
    assert len(book.sections) == 1
    assert book.sections[0].blocks[0].kind == "image"
    assert book.page(0, 32).size == (32, 16)


@pytest.mark.skipif(not shutil.which("ebook-convert"), reason="Optional Calibre absent")
def test_calibre_end_to_end(tmp_path):
    path = tmp_path / "plain.pml"
    path.write_bytes(b"A walk beside the river.\n\nThe swifts are back.\n")
    book = open_book(path)
    try:
        assert "swifts" in " ".join(b.text for section in book.sections for b in section.blocks)
    finally:
        book.close()


@pytest.mark.skipif(not shutil.which("antiword"), reason="Optional antiword absent")
def test_antiword_end_to_end(tmp_path):
    # Word 2 stores the text directly after its 512-byte file information block.
    body = b"From a historic manuscript.\r"
    doc = bytearray(2048)
    struct.pack_into("<HH", doc, 0, 0xA5DB, 0x002D)
    struct.pack_into("<III", doc, 0x18, 512, 512 + len(body), len(doc))
    struct.pack_into("<I", doc, 0x34, len(body))
    doc[512 : 512 + len(body)] = body
    path = tmp_path / "letter.doc"
    path.write_bytes(doc)
    assert open_book(path).sections[0].blocks[0].text == "From a historic manuscript."


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Optional Tesseract absent")
@pytest.mark.asyncio
async def test_tesseract_reads_a_raster_in_the_reader(tmp_path):
    import asyncio
    import subprocess

    from PIL import ImageDraw, ImageFont

    from peruse.app import App
    from peruse.library import Library

    langs = await asyncio.to_thread(
        subprocess.run, ["tesseract", "--list-langs"], capture_output=True, timeout=15, check=True
    )
    if b"eng" not in langs.stdout.splitlines():
        pytest.skip("Tesseract English language data not installed")

    path = tmp_path / "scan.png"
    raster = Image.new("RGB", (1120, 220), "white")
    ImageDraw.Draw(raster).text(
        (60, 55), "MOUNTAIN RIVER", font=ImageFont.load_default(size=85), fill="black"
    )
    raster.save(path)
    with Library(tmp_path / "library") as db:
        db.set_setting("introduced", True)
        app = App(db)
        try:
            app.start(path)
            while app.jobs:
                await asyncio.gather(*app.jobs)
            app.draw(84, 24)
            assert app.reader.picture is not None
            app.tools.recognize()
            while app.jobs:
                await asyncio.gather(*app.jobs)
            assert "MOUNTAIN RIVER" in app.panel.body.upper()
        finally:
            await app.shutdown()
