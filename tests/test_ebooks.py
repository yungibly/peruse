from __future__ import annotations

import base64
import bz2
import gzip
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from PIL import Image

from peruse.formats import ebooks, supported
from peruse.model import BookError, Entry, Position


def _picture() -> bytes:
    result = io.BytesIO()
    Image.new("RGB", (9, 7), "red").save(result, "PNG")
    return result.getvalue()


def _epub(path: Path, *, version: int = 3, nav: bool = True, encrypted: bool = False) -> None:
    navigation = (
        '<item id="index" media-type="application/xhtml+xml" href="nav.xhtml" properties="nav"/>'
        if version == 3
        else '<item id="index" media-type="application/x-dtbncx+xml" href="index.ncx"/>'
    )
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
        <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
          <rootfiles><rootfile full-path="OPS/package.opf"/></rootfiles>
        </container>""",
        )
        archive.writestr(
            "OPS/package.opf",
            f"""<?xml version="1.0"?>
        <package xmlns="http://www.idpf.org/2007/opf" version="{version}.0"
                xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
          <metadata>
            <dc:title id="short">Shelf label</dc:title>
            <dc:title id="full">A Day at Sea</dc:title>
            <meta refines="#full" property="title-type">main</meta>
            <dc:creator opf:role="aut">Eva Green</dc:creator>
            <dc:creator opf:role="edt">An Editor</dc:creator>
            <dc:description>&lt;p&gt;A &lt;em&gt;windy&lt;/em&gt; day&lt;/p&gt;</dc:description>
            <dc:language>en-GB</dc:language><dc:publisher>A Press</dc:publisher>
            <dc:date>2020-01-01</dc:date>
            <meta property="belongs-to-collection" id="series">The Coast</meta>
            <meta refines="#series" property="collection-type">series</meta>
            <meta refines="#series" property="group-position">3.5</meta>
          </metadata>
          <manifest>
            <item id="two" href="Text/b.xhtml" media-type="application/xhtml+xml"/>
            <item id="one" href="Text/a%20file.xhtml" media-type="application/xhtml+xml"/>
            <item id="end" href="Text/notes.xhtml" media-type="application/xhtml+xml"/>
            <item id="art" href="Art/boat.png" media-type="image/png"/>
            {navigation if nav else ""}
          </manifest>
          <spine toc="index"><itemref idref="one"/><itemref idref="two"/></spine>
        </package>""",
        )
        archive.writestr(
            "OPS/nav.xhtml",
            """<html><body>
        <nav epub:type="landmarks"><a href="Text/b.xhtml">Wrong menu</a></nav>
        <nav epub:type="toc"><ol><li><a href="Text/a%20file.xhtml#start">The voyage</a>
          <ol><li><a href="Text/a%20file.xhtml#row">First stop</a></li></ol>
        </li><li><a href="Text/b.xhtml">Return</a></li></ol></nav></body></html>""",
        )
        archive.writestr(
            "OPS/index.ncx",
            """<?xml version="1.0"?>
        <ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>
        <navPoint><navLabel><text>The voyage</text></navLabel>
        <content src="Text/a%20file.xhtml#start"/>
        <navPoint><navLabel><text>First stop</text></navLabel>
        <content src="Text/a%20file.xhtml#row"/></navPoint></navPoint>
        <navPoint><navLabel><text>Return</text></navLabel><content src="Text/b.xhtml"/></navPoint>
        </navMap></ncx>""",
        )
        archive.writestr(
            "OPS/Text/a file.xhtml",
            """<?xml version="1.0" encoding="utf-8"?>
        <html xmlns="http://www.w3.org/1999/xhtml"><head><title>Book title</title></head>
        <body><h1 id="start">Departure</h1>
          <p>Read <a href="./b.xhtml#home">on</a>.<a href="notes.xhtml#n" epub:type="noteref"><sup>1</sup></a></p>
          <h2 id="row">Row</h2><svg><image xlink:href="../Art/boat.png" /></svg>
        </body></html>""",
        )
        archive.writestr(
            "OPS/Text/b.xhtml",
            """<body><h1>Arrival</h1>
            <p id="home">The end <a href="a%20file.xhtml#row">go back</a></p></body>""",
        )
        archive.writestr(
            "OPS/Text/notes.xhtml",
            """<aside epub:type="footnote" id="n">
        <p>The <i>first</i> note.</p><p>Another line. <a href="a%20file.xhtml#start">↩</a></p>
        </aside>""",
        )
        archive.writestr("OPS/Art/boat.png", _picture())
        if encrypted:
            archive.writestr(
                "META-INF/encryption.xml",
                '<encryption><CipherReference URI="OPS/Text/a%20file.xhtml"/></encryption>',
            )


@pytest.mark.parametrize(("version", "suffix"), [(2, ".epub"), (3, ".EPUB3")])
def test_spine_toc_notes_images_and_metadata(tmp_path, version, suffix):
    path = tmp_path / ("story" + suffix)
    _epub(path, version=version)
    assert supported(path)
    meta = ebooks.metadata(path)
    assert (meta.title, meta.author, meta.language) == ("A Day at Sea", "Eva Green", "en-GB")
    assert (meta.series, meta.number, meta.date, meta.publisher) == (
        "The Coast",
        "3.5",
        "2020-01-01",
        "A Press",
    )
    assert meta.description == "A windy day"
    book = ebooks.open_book(path)
    try:
        assert book.meta == meta
        assert [section.blocks[0].text for section in book.sections] == [
            "Departure",
            "Arrival",
            "The first note.",
        ]
        assert book.toc == [
            Entry("The voyage", Position()),
            Entry("First stop", Position(0, 2), 1),
            Entry("Return", Position(1)),
        ]
        paragraph = book.sections[0].blocks[1]
        assert paragraph.text == "Read on.1"
        link, note = [span.href for span in paragraph.spans if span.style == "link"]
        assert book.targets[link] == Position(1, 1)
        assert book.targets[note] == Position(2)
        assert book.notes[note] == "The first note.\nAnother line."
        assert book.targets[book.sections[1].blocks[1].spans[0].href] == Position(0, 2)
        image = book.sections[0].blocks[-1]
        assert image.kind == "image"
        assert book.image(image.image).size == (9, 7)
    finally:
        book.close()


@pytest.mark.parametrize("original", ["present", "missing", "damaged", "unlisted", "encrypted"])
def test_epub_cover_thumbnail_and_full_plate(tmp_path, original):
    path = tmp_path / "plates.epub"
    full = '<item id="full" href="art/cover.png" media-type="image/png"/>'
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "OPS/book.opf",
            f"""<package><manifest>
            <item id="front" href="front.xhtml" media-type="application/xhtml+xml"/>
            <item id="cover" href="art/cover-th.png" media-type="image/png" properties="cover-image"/>
            {full if original != "unlisted" else ""}
            </manifest><spine><itemref idref="front"/></spine></package>""",
        )
        archive.writestr("OPS/front.xhtml", '<img alt="Front cover" src="art/cover-th.png"/>')
        archive.writestr("OPS/art/cover-th.png", _picture())
        if original != "missing":
            data = io.BytesIO()
            Image.new("RGB", (900, 700), "red").save(data, "PNG")
            archive.writestr(
                "OPS/art/cover.png", b"bad" if original == "damaged" else data.getvalue()
            )
        if original == "encrypted":
            archive.writestr(
                "META-INF/encryption.xml",
                '<encryption><CipherReference URI="OPS/art/cover.png"/></encryption>',
            )
    book = ebooks.open_book(path)
    try:
        cover = book.sections[0].blocks[0]
        assert cover.image == "OPS/art/cover-th.png"
        assert book.image(cover.image).size == ((900, 700) if original == "present" else (9, 7))
    finally:
        book.close()


def test_fallback_headings_and_encryption_diagnostic(tmp_path):
    path = tmp_path / "story.epub"
    _epub(path, nav=False)
    book = ebooks.open_book(path)
    try:
        assert [entry.title for entry in book.toc[:3]] == ["Departure", "Row", "Arrival"]
    finally:
        book.close()
    _epub(path, encrypted=True)
    assert ebooks.metadata(path).title == "A Day at Sea"
    with pytest.raises(BookError, match="DRM-free"):
        ebooks.open_book(path)


def test_catalog_skips_spine(tmp_path, monkeypatch):
    path = tmp_path / "story.epub"
    _epub(path)
    seen = []
    real_open = ZipFile.open

    def watch(self, member, *args, **kwargs):
        seen.append(member.filename)
        return real_open(self, member, *args, **kwargs)

    monkeypatch.setattr(ZipFile, "open", watch)
    assert ebooks.metadata(path).title == "A Day at Sea"
    assert seen == ["META-INF/container.xml", "OPS/package.opf"]


def _fictionbook() -> bytes:
    return f"""<?xml version="1.0" encoding="windows-1251"?>
    <FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
      <description><title-info>
        <author><first-name>Анна</first-name><last-name>Иванова</last-name></author>
        <author><nickname>Друг</nickname></author>
        <book-title>Море</book-title><annotation><p>История</p></annotation>
        <sequence name="Берег" number="2"/><lang>ru</lang>
        <coverpage><image l:href="#art" alt="Море"/></coverpage>
      </title-info></description>
      <body><section id="top"><title><p>Глава 1</p></title>
        <p>Это <emphasis>море</emphasis>.<a type="note" l:href="#note">1</a></p>
        <section><title><p>Песня</p></title>
          <poem><stanza><v>Один</v><v>Два</v></stanza></poem>
        </section>
      </section></body>
      <body name="notes"><section id="note"><title><p>1</p></title>
        <p>Примечание.</p><p>Ещё.</p></section></body>
      <binary id="art" content-type="image/png">{base64.b64encode(_picture()).decode()}</binary>
    </FictionBook>""".encode("cp1251")


@pytest.mark.parametrize("suffix", [".fb2", ".FB2.ZIP"])
def test_fictionbook_embedded_art_and_poem(tmp_path, suffix):
    path = tmp_path / ("story" + suffix)
    if suffix == ".fb2":
        path.write_bytes(_fictionbook())
    else:
        with ZipFile(path, "w") as archive:
            archive.writestr("nested/story.FB2", _fictionbook())
    assert supported(path)
    meta = ebooks.metadata(path)
    assert (meta.title, meta.author, meta.series, meta.number, meta.language) == (
        "Море",
        "Анна Иванова, Друг",
        "Берег",
        "2",
        "ru",
    )
    book = ebooks.open_book(path)
    assert book.meta == meta
    blocks = book.sections[0].blocks
    assert book.image(blocks[0].image).size == (9, 7)
    assert book.toc == [Entry("Глава 1", Position(0, 1)), Entry("Песня", Position(0, 3), 1)]
    assert book.targets["#top"] == Position(0, 1)
    assert blocks[2].text == "Это море.1"
    assert blocks[2].spans[0].style == "italic"
    assert blocks[4].kind == "verse" and blocks[4].text == "Один\nДва"
    assert "Примечание.\nЕщё." in book.notes["#note"]


def test_offline_xhtml_styled_ranges_and_images(tmp_path):
    folder = tmp_path / "book"
    folder.mkdir()
    (folder / "small image.png").write_bytes(_picture())
    outside = tmp_path / "outside.png"
    outside.write_bytes(_picture())
    (folder / "alias.png").symlink_to(outside)
    embedded = base64.b64encode(_picture()).decode()
    path = folder / "page.XHTML"
    path.write_bytes(
        f"""<?xml version="1.0" encoding="windows-1252"?>
    <html lang="fr"><head><title>Café</title>
    <meta name="author" content="Chloé"></head><body>
    <h1 id="ch">Présentation</h1>
    <p>Un <strong>peu <i>plus</i></strong> tard. <sup><a href="#n">1</a></sup></p>
    <ol start="4"><li>Premier</li><li value="8">Suivant</li></ol>
    <blockquote><p>Voyez<br/>ici.</p></blockquote>
    <div style="display:none">Hidden</div><script>hidden script</script>
    <p><a href="javascript:void(0)">plain</a> <a href="https://example.org">web</a></p>
    <img src="small%20image.png" alt="Un bateau"/>
    <img src="data:image/png;base64,{embedded}" />
    <img src="https://example.org/picture.png" alt="Remote image"/>
    <img src="../outside.png" alt="Outside image"/>
    <img src="alias.png"/>
    <p id="n">Le texte de la note.</p></body></html>""".encode("cp1252")
    )
    book = ebooks.open_book(path)
    assert ebooks.metadata(path) == book.meta
    assert (book.meta.title, book.meta.author, book.meta.language) == ("Café", "Chloé", "fr")
    blocks = book.sections[0].blocks
    assert [block.text for block in blocks[:5]] == [
        "Présentation",
        "Un peu plus tard. 1",
        "4. Premier",
        "8. Suivant",
        "Voyez\nici.",
    ]
    assert blocks[4].kind == "quote"
    runs = {(blocks[1].text[s.start : s.end], s.style) for s in blocks[1].spans}
    assert {("plus", "italic"), ("peu plus", "bold"), ("1", "superscript"), ("1", "link")} <= runs
    assert [span.href for span in blocks[5].spans] == ["https://example.org"]
    assert book.notes == {"#n": "Le texte de la note."}
    assert all("hidden" not in block.text.lower() for block in blocks)
    images = [block for block in blocks if block.kind == "image"]
    assert len(images) == 3 and images[0].text == "Un bateau"
    assert book.image(images[0].image).getpixel((0, 0)) == (255, 0, 0)
    assert book.image(images[1].image).size == (9, 7)
    with pytest.raises(BookError, match="outside"):
        book.image(images[2].image)


def test_preformatted_whitespace_anchors_and_unsafe_controls():
    book = ebooks.html_book(
        '<p id="top">Hello<a name="here"/>world!</p>'
        "<pre><code>  1 &lt; 2\n  x = 42</code></pre>"
        '<p>\x1b[2J<a href="#here">Back</a></p><a id="end"/>',
        "Title",
    )
    assert book.meta.title == "Title"
    blocks = book.sections[0].blocks
    assert blocks[0].text == "Helloworld!"
    assert book.targets["#here"] == Position(0, 0, 5)
    assert book.targets["#end"] == Position(0, 2, len(blocks[2].text))
    assert blocks[1].kind == "pre" and blocks[1].text == "  1 < 2\n  x = 42"
    assert "\x1b" not in blocks[2].text


def test_markdown_footnote_table_and_heading_targets(tmp_path):
    path = tmp_path / "notes.markdown"
    path.write_text(
        """---
title: 'At Sea'
author: Ada
lang: en
---
# My Boat

Visit [the deck](#on-deck), **bold**, *italic*, ~~old~~ and `code`.[^star]

## On deck

> Morning.

|Hour|Wind|
|---|---|
|10|East|

~~~text
  line 1
  line 2
~~~

## On deck

[^star]: A note.

    More detail.
""",
        encoding="utf-8",
    )
    book = ebooks.open_book(path)
    assert book.meta == ebooks.metadata(path)
    assert (book.meta.title, book.meta.author, book.meta.language) == ("At Sea", "Ada", "en")
    assert [(entry.title, entry.depth) for entry in book.toc] == [
        ("My Boat", 0),
        ("On deck", 1),
        ("On deck", 1),
    ]
    blocks = book.sections[0].blocks
    assert [block.text for block in blocks[3:6]] == ["Morning.", "Hour  │  Wind", "10    │  East"]
    assert blocks[6].kind == "pre" and blocks[6].text.startswith("  line 1\n  line 2")
    assert {span.style for span in blocks[1].spans} >= {"bold", "italic", "strike", "code", "link"}
    link, ref = [span.href for span in blocks[1].spans if span.style == "link"]
    assert book.targets[link] == Position(0, 2)
    assert book.targets["#on-deck-1"] == Position(0, 7)
    assert book.notes[ref].endswith("A note.\nMore detail.")
    assert "↩" not in book.notes[ref]


@pytest.mark.parametrize(
    ("value", "encoding"),
    [
        ("Café", "cp1252"),
        ("“Don’t!”", "cp1252"),
        ("naïve — café…", "cp1252"),
        ("Здравствуйте, мир!", "cp1251"),
        ("あいうえお", "shift-jis"),
        ("雨と風", "utf-8-sig"),
        ("¡Hola!", "utf-16"),
        ("The fox", "utf-16-be"),
        ("Café", "utf-32"),
        ("Hello, 世界!", "utf-8"),
    ],
)
def test_text_encodings(tmp_path, value, encoding):
    path = tmp_path / "story.txt"
    path.write_bytes(value.encode(encoding))
    assert ebooks.open_book(path).sections[0].blocks[0].text == value


@pytest.mark.parametrize("suffix", [".txt.gz", ".TXT.BZ2", ".text"])
def test_reflow_chapters_lists_poetry_and_compressed_text(tmp_path, suffix):
    path = tmp_path / ("story" + suffix)
    value = (
        b"Title: The Sea\r\nAuthor: Anna\r\nLanguage: English\r\n\r\n"
        b"CHAPTER I\r\nA paragraph that has been wrapped at a fixed column in the\r\n"
        b"source document.\r\n\r\n* * *\r\n\r\nChapter Two\r\n\r\n"
        b"Hello, moon.\r\nHello, sea.\r\n\r\n- a list\r\n- another"
    )
    if suffix == ".txt.gz":
        value = gzip.compress(value)
    elif suffix == ".TXT.BZ2":
        value = bz2.compress(value)
    path.write_bytes(value)
    assert supported(path)
    book = ebooks.open_book(path)
    assert book.meta == ebooks.metadata(path)
    assert (book.meta.title, book.meta.author, book.meta.language) == ("The Sea", "Anna", "English")
    blocks = book.sections[0].blocks
    assert [entry.title for entry in book.toc] == ["CHAPTER I", "Chapter Two"]
    assert blocks[2].text.endswith("in the source document.")
    assert [block.kind for block in blocks[3:]] == ["rule", "h1", "verse", "list", "list"]
    assert blocks[5].text == "Hello, moon.\nHello, sea."


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("broken.epub", b"not a zip file"),
        ("bad.fb2", b"<not-fb2>"),
        ("bad.txt.gz", b"abc"),
        ("blank.html", b"<script>only javascript</script>"),
        ("blank.txt", b"\r\n  \t"),
    ],
)
def test_damaged_input_gives_a_reader_diagnostic(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(BookError):
        ebooks.open_book(path)


def test_xml_never_substitutes_external_entities(tmp_path):
    other = tmp_path / "other.txt"
    other.write_text("Unrelated content", encoding="utf-8")
    path = tmp_path / "book.fb2"
    path.write_text(
        f'<!DOCTYPE FictionBook [<!ENTITY file SYSTEM "{other.as_uri()}">]>'
        "<FictionBook><body><section><p>Book &file; only.</p></section></body></FictionBook>",
        encoding="utf-8",
    )
    book = ebooks.open_book(path)
    assert "Unrelated" not in book.sections[0].blocks[0].text


def test_svg_cover_and_inline_drawings(tmp_path):
    art = tmp_path / "pictures"
    art.mkdir()
    (art / "page.png").write_bytes(_picture())
    (art / "wrapper.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<image xlink:href="page.png"/></svg>',
        encoding="utf-8",
    )
    path = tmp_path / "page.html"
    path.write_text(
        '<svg><title>Cover</title><desc>Red sky</desc><image xlink:href="pictures/page.png"/></svg>'
        '<figure><img src="pictures/wrapper.svg" alt="A sunset over the bay."/>'
        "<figcaption>Fig. 1.</figcaption></figure>"
        '<img src="unneeded.png" alt="decorative"/>'
        '<figure><img src="pictures/page.png" alt="Illustration 2"/>'
        "<figcaption><p>Fig. 2. A second view.</p></figcaption></figure>"
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10" aria-label="A red flag">'
        '<rect width="20" height="10" fill="#f00"/></svg>',
        encoding="utf-8",
    )
    book = ebooks.open_book(path)
    pictures = book.sections[0].blocks
    assert [block.text for block in pictures] == [
        "Cover Red sky",
        "Fig. 1. A sunset over the bay.",
        "Fig. 2. A second view.",
        "A red flag",
    ]
    assert all(block.kind == "image" for block in pictures)
    assert [book.image(block.image).size for block in pictures[:3]] == [(9, 7)] * 3
    drawing = book.image(pictures[-1].image)
    assert drawing.width == drawing.height * 2
    assert drawing.getpixel((5, 5)) == (255, 0, 0)


@pytest.mark.parametrize(
    "tag",
    [
        '<image href="https://example.org/remote.png"/>',
        '<image href="self.svg"/>',
        "<script>void(0)</script>",
        '<path fill="url(https://example.org/paint)"/>',
    ],
)
def test_svg_is_inert_and_does_not_chase_links(tmp_path, tag):
    (tmp_path / "self.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg">{tag}</svg>', encoding="utf-8"
    )
    path = tmp_path / "page.xhtml"
    path.write_text('<img src="self.svg" alt="Unavailable"/>', encoding="utf-8")
    book = ebooks.open_book(path)
    with pytest.raises(BookError):
        book.image(book.sections[0].blocks[0].image)


def test_technical_equations_reflow_as_searchable_text():
    book = ebooks.html_book(
        r"""
    <p>The rate <img alt="StartFraction..." src="figure.svg"
      data-tex="\({\frac{d y}{d x}}\)"/> is
      <math><msup><mi>x</mi><mn>2</mn></msup><mo>+</mo>
      <mfrac><mi>y</mi><mn>2</mn></mfrac></math>.</p>
    <span><img data-tex="\[\begin{aligned} x &amp;= \sqrt{2} \\ y &amp;= \theta_{1} \end{aligned}\]"/></span>
    <p>See <math><semantics><mrow><mi>x</mi></mrow>
      <annotation encoding="application/x-tex">x^{3}</annotation></semantics></math>.</p>
    <p><img data-tex="\(\unknown{x}\)" src="formula.svg"/></p>
    """,
        "Textbook",
    )
    blocks = book.sections[0].blocks
    assert [block.text for block in blocks] == [
        "The rate dy/dx is x²+y/2.",
        "x = √2\ny = θ₁",
        "See x³.",
        r"\unknown{x}",
    ]
    assert all(not block.image for block in blocks)


def test_poetry_table_cells_and_printed_page_anchors():
    from wcwidth import wcswidth

    book = ebooks.html_book(
        """
    <div class="poem">
      <div class="stanza"><span class="i0">First<br/></span><span class="i2">Second<br/></span></div>
      <div class="stanza"><div class="verse">Third</div><div class="verse">Fourth</div></div>
    </div>
    <p>para<span class="x-ebookmaker-pageno"><a id="page7">[7]</a></span>graph</p>
    <table><tr><th>名</th><th>Price</th></tr>
      <tr><td><p>Boat</p></td><td><a href="#page7">Row</a></td></tr>
    </table>""",
        "Verse",
    )
    one, two, para, header, row = book.sections[0].blocks
    assert one.kind == two.kind == "verse"
    assert one.text == "First\n\xa0\xa0Second\n"
    assert two.text == "Third\nFourth"
    assert para.text == "paragraph"
    assert book.targets["#page7"] == Position(0, 2, 4)
    assert wcswidth(header.text.partition("│")[0]) == wcswidth(row.text.partition("│")[0])
    link = row.spans[0]
    assert link.href == "#page7" and row.text[link.start : link.end] == "Row"


def test_gutenberg_backlinks_printed_notes_and_formatted_link_labels():
    book = ebooks.html_book(
        """
    <p>Go <a href="#chapter">to <em>chapter</em> two</a>
    <a class="fnanchor" id="FNanchor_1" href="#Footnote_1">[1]</a></p>
    <div class="footnote"><p><sup><a class="label" id="Footnote_1" href="#FNanchor_1">[1]</a></sup>
    First paragraph.</p><p>More detail.</p></div>
    <p id="chapter">An old print note* in a paragraph.</p>
    <p class="footnote">* Translation.</p>
    <p>Two* stars*.</p><p class="footnote">* Unclear.</p>
    """,
        "Notes",
    )
    blocks = book.sections[0].blocks
    labels = [blocks[0].text[s.start : s.end] for s in blocks[0].spans if s.href]
    assert labels == ["to chapter two", "[1]"]
    assert book.notes["#Footnote_1"] == "[1] First paragraph.\nMore detail."
    assert "#FNanchor_1" in book.targets and "#FNanchor_1" not in book.notes
    ref = blocks[3].spans[0]
    assert blocks[3].text[ref.start : ref.end] == "*"
    assert book.notes[ref.href] == "* Translation."
    assert not blocks[5].spans


def _illustrated_epub(path, body, navigation=""):
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "package.opf",
            """<package><metadata><title>Tides</title></metadata><manifest>
            <item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>
            <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
            </manifest><spine><itemref idref="text"/></spine></package>""",
        )
        archive.writestr(
            "text.xhtml",
            '<header id="pg-header"><h2>The Project Gutenberg eBook of Tides</h2></header>'
            f'<h2 id="one">Chapter I.</h2>{body}'
            '<footer id="pg-footer"><p>*** END OF THE PROJECT GUTENBERG EBOOK TIDES ***</p></footer>',
        )
        archive.writestr(
            "nav.xhtml",
            f'<nav epub:type="toc"><a href="text.xhtml#one">Chapter I.</a>{navigation}</nav>',
        )
        archive.writestr("art.png", _picture())
    return ebooks.open_book(path)


def test_omitted_plates_remain_searchable_and_linked_outside_the_narrative(tmp_path):
    import threading

    from peruse.find import find
    from peruse.layout import Layout
    from peruse.library_progress import Progress

    book = _illustrated_epub(
        tmp_path / "tides.epub",
        """<p>The tide turned.</p>
        <div role="figure"><span id="img_print.jpg"></span><div class="caption" id="legend">
          <p>High <span class="x-ebookmaker-pageno" id="page_7">7</span>water<br/></p>
          <p>[<i>Copyright 1894 by the artist.</i>]</p>
        </div></div>
        <p id="resume">The boat returned.</p>
        <h2 id="two"><span id="img_port.png"></span><br/>
          <span class="caption">In port.</span><br/><br/>Chapter II.</h2>
        <p>The sun rose.</p>""",
        '<a href="text.xhtml#two">In port. Chapter II.</a>',
    )
    try:
        appendix = book.toc[-1]
        assert appendix == Entry("Illustration captions", Position(1))
        assert book.toc[1] == Entry("Chapter II.", Position(0, 6))
        assert book.backmatter == Position(0, 8)
        assert Progress(book).position(1) == Position(0, 7, len("The sun rose."))
        layout = Layout(book, 60)
        page = layout.page(book.start, 24)
        assert [r.text for r in page.rows if r] == [
            "Chapter I.",
            "The tide turned.",
            "The boat returned.",
            "Chapter II.",
            "The sun rose.",
        ]
        assert page.after is None
        resume = book.targets["text.xhtml#resume"]
        assert resume == Position(0, 5)  # Existing highlights keep their source positions.
        assert layout.move(Position(0, 2), 1) == resume
        assert layout.move(resume, -1) == Position(0, 2)
        assert layout.clamp(book.targets["text.xhtml#page_7"]) == resume
        assert book.targets["text.xhtml#page_7"].offset == 0
        caption = book.targets["text.xhtml#legend"]
        assert caption == book.targets["text.xhtml#img_print.jpg"]
        assert caption == find(book, "high water", False, threading.Event())[0].pos
        assert "Copyright 1894" in layout.block(caption).text
        assert layout.clamp(book.targets[layout.block(caption).spans[0].href]) == resume
        assert layout.block(book.targets["text.xhtml#img_port.png"]).text == "In port."
    finally:
        book.close()


def test_interrupted_sentence_preserves_search_selection_and_mark_offsets(tmp_path):
    import threading

    from peruse.find import find
    from peruse.library import Annotation, Library
    from peruse.reading import Preferences, Reading
    from peruse.screen import Screen

    path = tmp_path / "tides.epub"
    book = _illustrated_epub(
        path,
        """<p>He invited them</p>
        <div role="figure"><span id="img_scene"></span>
          <div class="caption"><p>The gathering</p><p>Artist credit</p></div></div>
        <p class="nind" id="here">to <em>read</em> aloud.</p>
        <div role="figure"><span id="img_ending"></span>
          <div class="caption"><p>The ending.</p></div></div>
        <p>another paragraph.</p>""",
    )
    try:
        before, after = Position(0, 2), Position(0, 5)
        assert book.targets["text.xhtml#here"] == after
        (hit,) = find(book, "them to read", False, threading.Event())
        assert hit.pos == Position(0, 2, 11) and hit.end == Position(0, 5, 7)
        assert book.sections[1].blocks[2].text == "The gathering\nArtist credit"
        mark = Annotation(1, 1, "highlight", after, "to read", "", "", 0)
        with Library(tmp_path / "data") as db:
            r = Reading(book, db.add(path, book.meta), Preferences(), [mark])
            r.draw(screen := Screen(80, 24))
            assert r.marked[0, 5][0][0] == mark
            lines = [s.strip() for s in screen.text().splitlines()]
            i = lines.index("He invited them")
            assert lines[i + 1 : i + 4] == ["• to read aloud.", "", "another paragraph."]
            r.anchor, r.select = 1, 2
            assert r.quote() == (before, "He invited them\nto read aloud.")
    finally:
        book.close()


def test_real_art_alt_text_and_linked_captions_stay_in_place(tmp_path):
    book = _illustrated_epub(
        tmp_path / "tides.epub",
        """<p><span id="img_initial.png">H</span>ello.</p>
        <div role="figure"><span id="img_full.png"></span><img src="art.png" alt="A boat"/>
          <div class="caption" id="ship">The voyage.</div></div>
        <div role="figure"><span id="img_empty.png"></span>
          <div class="caption"><a href="#one">Return.</a></div></div>
        <div role="figure"><span id="img_desc.png">A lamp</span>
          <div class="caption">The lighthouse.</div></div>""",
    )
    try:
        assert len(book.sections) == 1
        blocks = book.sections[0].blocks
        assert [b.text for b in blocks[2:-1]] == [
            "Hello.",
            "A boat",
            "The voyage.",
            "Return.",
            "A lamp",
            "The lighthouse.",
        ]
        assert book.image(blocks[3].image).size == (9, 7)
        assert blocks[5].spans[0].href == "text.xhtml#one"
    finally:
        book.close()


@pytest.mark.parametrize("indexed", [False, True])
def test_closing_illustrations_have_one_contents_entry_and_keep_their_captions(tmp_path, indexed):
    from peruse.layout import Layout
    from peruse.library_progress import Progress

    plates = "".join(
        f'<hr/><img id="plate{i}" src="art.png" alt="Plate {i}"/>'
        f'<table data-summary="Caption"><tr><td>Seascape {i}</td></tr></table>'
        for i in range(3)
    )
    book = _illustrated_epub(
        tmp_path / "tides.epub",
        "<p>The last line.</p>" + plates + "<hr/>",
        '<a href="text.xhtml#plate0">Engravings</a>' if indexed else "",
    )
    try:
        assert len(book.toc) == 2
        entry = book.toc[-1]
        assert entry.title == ("Engravings" if indexed else "Illustrations")
        assert entry.pos == book.targets["text.xhtml#plate0"] < book.backmatter
        caption = book.sections[0].blocks[entry.pos.block + 1]
        assert caption.kind == "caption" and caption.text == "Seascape 0"
        layout = Layout(book, 40)
        assert layout.clamp(book.illustrations) == entry.pos
        assert Progress(book).position(1) == Position(0, 2, len("The last line."))
        assert layout.end(24) == book.start
        assert layout.backfill(entry.pos, 24) <= book.start
        body = layout.page(book.start, 24)
        assert body.after is None
        assert [r.text for r in body.rows if r] == ["Chapter I.", "The last line."]
        last = book.targets["text.xhtml#plate2"]
        assert layout.clamp(Position(0, last.block + 2)) == Position(0, last.block + 1)
        assert layout.end(7, thumbnails=3, include_illustrations=True) == last
        for height, preview in [(6, 0), (7, 3), (24, 7)]:
            pos, labels = entry.pos, []
            while pos:
                gallery = layout.page(pos, height, thumbnails=preview)
                assert any(gallery.rows) and (not gallery.after or gallery.after > pos)
                labels.extend(row.text for row in gallery.rows if row)
                pos = gallery.after
            assert labels == [f"{name} {i}" for i in range(3) for name in ["Plate", "Seascape"]]
    finally:
        book.close()


@pytest.mark.parametrize(
    "body",
    [
        '<hr/><img src="a"/><figcaption>Scene</figcaption>' * 3,
        "<p>Story.</p><hr/>" + '<img src="a"/><figcaption>Scene</figcaption>' * 2,
        "<p>Story.</p><hr/>" + '<img src="a"/>' * 3,
        "<p>Story.</p>" + '<img src="a"/><figcaption>Scene</figcaption>' * 3,
        "<p>Story.</p><hr/>" + '<img src="a"/><figcaption>Scene</figcaption>' * 3 + "<p>Fin.</p>",
        "<p>Story.</p><hr/>" + '<img src="a"/>' * 3 + "<figcaption>Story</figcaption>" * 2,
    ],
)
def test_picture_books_diagrams_and_inline_art_stay_with_the_text(tmp_path, body):
    book = _illustrated_epub(tmp_path / "tides.epub", body)
    try:
        assert book.illustrations is None
    finally:
        book.close()


@pytest.mark.asyncio
async def test_finishing_offers_plates_and_license_independently(tmp_path):
    import asyncio

    from peruse.app import App
    from peruse.library import Library

    path = tmp_path / "tides.epub"
    body = "<p>Last sentence.</p>" + (
        '<hr/><img src="art.png" alt="Seascape"/><figcaption>The sea.</figcaption>' * 3
    )
    _illustrated_epub(path, body).close()
    with Library(tmp_path / "data") as db:
        app = App(db)
        try:
            app.start(path)
            while app.jobs:
                await asyncio.gather(*app.jobs)
            assert "Last sentence." in app.draw(80, 24).text()
            app.handle(" ")
            menu = app.draw(80, 24).text()
            assert "View illustrations" in menu and "Read license" in menu
            app.handle("down")
            app.handle("enter")
            assert "The sea." in app.draw(80, 24).text()
            assert app.reader.item.status == "finished"
            app.handle("u")
            assert "Last sentence." in app.draw(80, 24).text()
            app.handle(" ")
            assert "Read license" in app.draw(80, 24).text()
            app.handle("end")
            app.handle("enter")
            assert "*** END OF THE PROJECT" in app.draw(80, 24).text()
        finally:
            await app.shutdown()


@pytest.mark.parametrize("suffix", [".txt.xz", ".html.gz", ".md.bz2", ".mkdn"])
def test_compressed_standalone_documents(tmp_path, suffix):
    import lzma

    path = tmp_path / ("Morning" + suffix)
    pack = {".xz": lzma.compress, ".gz": gzip.compress, ".bz2": bz2.compress}
    text = "The last cloud lifted."
    source = f"<p>{text}</p>" if ".html" in suffix else text
    path.write_bytes(pack.get(path.suffix, bytes)(source.encode()))
    assert supported(path)
    book = ebooks.open_book(path)
    assert book.meta.title == "Morning"
    assert book.meta == ebooks.metadata(path)
    assert book.sections[0].blocks[0].text == text


@pytest.mark.parametrize("suffix", [".htmlz", ".html.zip", ".txtz", ".txt.zip"])
def test_single_document_package(tmp_path, suffix):
    path = tmp_path / ("Trail" + suffix)
    with ZipFile(path, "w") as archive:
        if "html" in suffix:
            archive.writestr(
                "book/index.html", '<h1>Trailhead</h1><p>Look up.</p><img src="tree.png"/>'
            )
            archive.writestr("book/tree.png", _picture())
        else:
            archive.writestr("text.txt", "Chapter One\n\nLook up.")
        archive.writestr(
            "metadata.opf",
            "<package><metadata><title>The Trail</title><creator>C. Reed</creator></metadata></package>",
        )
    assert supported(path)
    book = ebooks.open_book(path)
    try:
        assert book.meta == ebooks.metadata(path)
        assert book.meta.title == "The Trail" and book.meta.author == "C. Reed"
        assert any(b.text == "Look up." for b in book.sections[0].blocks)
        if "html" in suffix:
            assert book.image(book.sections[0].blocks[-1].image).size == (9, 7)
    finally:
        if book.close:
            book.close()
    assert not (tmp_path / "book").exists()


def test_archive_reports_multiple_sources(tmp_path):
    path = tmp_path / "Letters.txt.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("a.txt", "first")
        archive.writestr("b.txt", "second")
    with pytest.raises(BookError, match="several documents"):
        ebooks.open_book(path)


def test_kobo_and_zipped_fictionbook_suffixes(tmp_path):
    kobo = tmp_path / "sea.kepub"
    _epub(kobo)
    assert supported(kobo) and ebooks.metadata(kobo).title == "A Day at Sea"
    fb = tmp_path / "story.fbz"
    with ZipFile(fb, "w") as archive:
        archive.writestr(
            "short.fb2", "<FictionBook><body><section><p>Skies.</p></section></body></FictionBook>"
        )
    assert supported(fb)
    assert ebooks.open_book(fb).sections[0].blocks[0].text == "Skies."
