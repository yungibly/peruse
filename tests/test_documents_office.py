from __future__ import annotations

import base64
import io
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image

from peruse.formats import documents, metadata, open_book
from peruse.model import BookError, Entry, Metadata, Position


def _png() -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (9, 6), "red").save(stream, "PNG")
    return stream.getvalue()


@pytest.mark.parametrize("ext", [".docx", ".docm"])
def test_word_body_styles_notes_links_and_images(tmp_path, ext):
    path = tmp_path / ("report" + ext)
    with ZipFile(path, "w") as z:
        z.writestr(
            "docProps/core.xml",
            """<cp:coreProperties xmlns:cp="urn:cp" xmlns:dc="urn:dc">
        <dc:title>Bluebird</dc:title><dc:creator>S. Field</dc:creator><dc:language>en</dc:language>
        </cp:coreProperties>""",
        )
        z.writestr(
            "word/styles.xml",
            """<w:styles xmlns:w="urn:w">
        <w:style w:styleId="Chapter"><w:name w:val="Heading 2"/></w:style></w:styles>""",
        )
        z.writestr(
            "word/_rels/document.xml.rels",
            """<Relationships>
          <Relationship Id="imageRef" Target="media/bird%20of%20paradise.png"/>
          <Relationship Id="website" Target="https://example.com" TargetMode="External"/>
          <Relationship Id="remotePic" Target="https://example.com/out.png" TargetMode="External"/>
        </Relationships>""",
        )
        z.writestr("word/media/bird of paradise.png", _png())
        z.writestr(
            "word/document.xml",
            """<w:document xmlns:w="urn:w" xmlns:r="urn:r" xmlns:a="urn:a">
        <w:body><!-- A comment -->
        <w:p><w:pPr><w:pStyle w:val="Chapter"/></w:pPr><w:bookmarkStart w:name="top"/>
        <w:r><w:t>The garden</w:t></w:r></w:p>
        <w:p><w:r><w:t xml:space="preserve">Read </w:t></w:r>
          <w:hyperlink r:id="website"><w:r><w:rPr><w:b/><w:i/></w:rPr><w:t>this</w:t></w:r></w:hyperlink>
          <w:del><w:r><w:t>left out</w:t></w:r></w:del>
          <w:r><w:footnoteReference w:id="5"/></w:r><w:r><w:br/><w:t>Again.</w:t></w:r></w:p>
        <w:p><w:hyperlink w:anchor="top"><w:r><w:t>Go back</w:t></w:r></w:hyperlink></w:p>
        <w:p><w:r><w:drawing><a:blip r:embed="imageRef"/></w:drawing></w:r></w:p>
        <w:p><w:r><w:drawing><a:blip r:embed="remotePic"/></w:drawing></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Birds</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>3</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        <w:p><w:pPr><w:pStyle w:val="ListNumber"/></w:pPr><w:r><w:t>One</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="ListNumber"/></w:pPr><w:r><w:t>Two</w:t></w:r></w:p>
        </w:body></w:document>""",
        )
        z.writestr(
            "word/footnotes.xml",
            """<w:footnotes xmlns:w="urn:w">
        <w:footnote w:id="-1" w:type="separator"/>
        <w:footnote w:id="5"><w:p><w:r><w:t>Source here</w:t></w:r></w:p></w:footnote>
        </w:footnotes>""",
        )
        z.writestr("word/vbaProject.bin", b"not a document part")
    assert metadata(path) == Metadata("Bluebird", "S. Field", "en")
    book = open_book(path)
    try:
        assert book.meta == metadata(path)
        assert book.toc == [Entry("The garden", Position(), 1)]
        blocks = book.sections[0].blocks
        assert [b.text for b in blocks] == [
            "The garden",
            "Read this1\nAgain.",
            "Go back",
            "",
            "Birds  │  3",
            "1. One",
            "2. Two",
            "Source here",
        ]
        assert {s.style for s in blocks[1].spans} == {"link", "italic", "bold", "superscript"}
        hrefs = [s.href for s in blocks[1].spans if s.href]
        assert hrefs[0] == "https://example.com"
        assert book.notes[hrefs[1]] == "Source here"
        assert book.targets[blocks[2].spans[0].href] == Position()
        assert book.image(blocks[3].image).size == (9, 6)
    finally:
        book.close()


@pytest.mark.parametrize("flat", [False, True])
def test_odt_and_flat_odt(tmp_path, flat):
    path = tmp_path / ("story.fodt" if flat else "story.odt")
    namespaces = (
        'xmlns:office="urn:office" xmlns:dc="urn:dc" xmlns:text="urn:text" '
        'xmlns:style="urn:style" xmlns:fo="urn:fo" xmlns:draw="urn:draw" xmlns:xlink="urn:xlink"'
    )
    info = """<office:meta><dc:title>Red Kites</dc:title><dc:creator>August</dc:creator></office:meta>"""
    src = (
        f"<draw:image><office:binary-data>{base64.b64encode(_png()).decode()}</office:binary-data></draw:image>"
        if flat
        else '<draw:image xlink:href="Pictures/art.png"/>'
    )
    text = f"""<office:automatic-styles><style:style style:name="T1">
       <style:text-properties fo:font-weight="bold"/></style:style>
       <text:list-style style:name="L1"><text:list-level-style-number/></text:list-style>
       </office:automatic-styles>
       <office:body><office:text><text:h text:outline-level="1">New day</text:h>
       <text:p>From <text:span text:style-name="T1">afar</text:span><text:note text:id="fn1">
       <text:note-citation>1</text:note-citation><text:note-body>
       <text:p>Literally.</text:p></text:note-body></text:note></text:p>
       <text:list text:style-name="L1"><text:list-item><text:p>One</text:p></text:list-item>
         <text:list-item><text:p>Two</text:p></text:list-item></text:list>
       <text:p><draw:frame>{src}</draw:frame></text:p>
       </office:text></office:body>"""
    if flat:
        path.write_text(
            f"<office:document {namespaces}>{info}{text}</office:document>", encoding="utf8"
        )
    else:
        with ZipFile(path, "w") as z:
            z.writestr(
                "content.xml",
                f"<office:document-content {namespaces}>{text}</office:document-content>",
            )
            z.writestr("Pictures/art.png", _png())
            z.writestr(
                "meta.xml", f"<office:document-meta {namespaces}>{info}</office:document-meta>"
            )
    book = open_book(path)
    try:
        assert book.meta == metadata(path) == Metadata("Red Kites", "August")
        assert book.toc == [Entry("New day", Position())]
        blocks = book.sections[0].blocks
        assert [b.text for b in blocks[:4]] == ["New day", "From afar1", "1. One", "2. Two"]
        assert blocks[1].spans[0].style == "bold"
        assert book.notes["#fn1"] == "Literally."
        assert book.image(blocks[4].image).size == (9, 6)
    finally:
        if book.close:
            book.close()


def test_xml_with_dtd_is_rejected(tmp_path):
    path = tmp_path / "external.odt"
    with ZipFile(path, "w") as z:
        z.writestr(
            "content.xml",
            """<!DOCTYPE doc [<!ENTITY text "expanded">]>
            <doc><body><p>&text;</p></body></doc>""",
        )
    with pytest.raises(BookError, match="document type"):
        open_book(path)


def test_rtf_metadata_accents_and_unicode(tmp_path):
    path = tmp_path / "brief.rtf"
    path.write_bytes(
        rb"{\rtf1\ansi\ansicpg1252{\info{\title A brief}{\author J. Jones}}"
        rb"\pard Caf\'e9\par \u-10179?\u-8704?\par}"
    )
    book = open_book(path)
    assert metadata(path) == book.meta == Metadata("A brief", "J. Jones")
    assert [b.text for b in book.sections[0].blocks] == ["Café", "😀"]


def test_optional_djvu_lazy_text_and_pages(tmp_path, monkeypatch):
    path = tmp_path / "catalog.djvu"
    path.write_bytes(b"")
    commands = []

    def fake(tool, *args, **kwargs):
        commands.append(tool)
        if tool == "djvused":
            return b"2"
        if tool == "djvutxt":
            return b"First page" if "-page=1" in args else b""
        assert tool == "ddjvu" and "-page=2" in args
        return b"P6\n1 1\n255\n\x00\x00\xff"

    monkeypatch.setattr(documents.shutil, "which", lambda name: name)
    monkeypatch.setattr(documents, "_run", fake)
    book = open_book(path)
    assert len(book.sections) == 2 and commands == ["djvused"]
    assert book.sections[0].blocks[0].text == "First page"
    assert book.sections[1].blocks[0].kind == "image"
    assert book.page(1, 256).getpixel((0, 0)) == (0, 0, 255)


def test_optional_calibre_keeps_temp_images_until_close(tmp_path, monkeypatch):
    path = tmp_path / "Shelf copy.lit"
    path.write_bytes(b"")
    outputs = []

    def convert(tool, source, dest, **kwargs):
        assert tool == "ebook-convert" and source == str(path.resolve())
        outputs.append(Path(dest))
        with ZipFile(dest, "w") as z:
            z.writestr(
                "book.opf",
                """<package><metadata><title>Converted Tale</title></metadata>
            <manifest><item id="t" href="t.html" media-type="text/html"/></manifest>
            <spine><itemref idref="t"/></spine></package>""",
            )
            z.writestr("t.html", '<p>Words</p><img src="image.png"/>')
            z.writestr("image.png", _png())
        return b""

    monkeypatch.setattr(documents.shutil, "which", lambda name: name)
    monkeypatch.setattr(documents, "_run", convert)
    book = open_book(path)
    try:
        assert book.meta.title == "Converted Tale"
        assert book.image(book.sections[0].blocks[-1].image).size == (9, 6)
        assert outputs[0].exists()
    finally:
        book.close()
    assert not outputs[0].exists()


def test_ooxml_slide_order_and_relationships(tmp_path):
    path = tmp_path / "deck.pptx"
    with ZipFile(path, "w") as z:
        z.writestr(
            "ppt/presentation.xml",
            """<p:presentation xmlns:p="urn:p" xmlns:r="urn:r">
            <p:sldIdLst><p:sldId id="257" r:id="second"/><p:sldId id="256" r:id="first"/></p:sldIdLst>
          </p:presentation>""",
        )
        z.writestr(
            "ppt/_rels/presentation.xml.rels",
            """<Relationships>
            <Relationship Id="first" Target="slides/slide1.xml"/>
            <Relationship Id="second" Target="slides/slide2.xml"/></Relationships>""",
        )
        z.writestr(
            "ppt/slides/slide1.xml",
            """<sld><spTree><sp><ph type="title"/>
            <txBody><p><r><t>Last</t></r></p></txBody></sp></spTree></sld>""",
        )
        z.writestr(
            "ppt/slides/slide2.xml",
            """<sld><spTree>
            <sp><ph type="title"/><txBody><p><r><t>First</t></r></p></txBody></sp>
            <sp><txBody><p><r><rPr b="1"><hlinkClick id="next"/></rPr><t>Continue</t></r></p></txBody></sp>
            <pic><cNvPr descr="Bluebird"/><blip embed="art"/></pic></spTree></sld>""",
        )
        z.writestr(
            "ppt/slides/_rels/slide2.xml.rels",
            """<Relationships>
            <Relationship Id="next" Target="slide1.xml"/>
            <Relationship Id="art" Target="../media/bird.png"/>
            <Relationship Id="notes" Target="../notesSlides/notes2.xml"/></Relationships>""",
        )
        z.writestr("ppt/media/bird.png", _png())
        z.writestr(
            "ppt/notesSlides/notes2.xml",
            """<notes><sp><ph type="body"/>
            <txBody><p><r><t>Speaker note</t></r></p></txBody></sp></notes>""",
        )
    book = open_book(path)
    try:
        assert [e.title for e in book.toc] == ["First", "Last"]
        blocks = book.sections[0].blocks
        assert [b.text for b in blocks] == ["First", "Continue", "Bluebird", "Speaker note"]
        assert book.targets[next(s.href for s in blocks[1].spans if s.href)] == Position(1)
        assert blocks[-1].kind == "quote"
        assert book.image(blocks[2].image).size == (9, 6)
    finally:
        book.close()


@pytest.mark.parametrize("flat", [False, True])
def test_odp_slides_and_notes(tmp_path, flat):
    path = tmp_path / ("deck.fodp" if flat else "deck.odp")
    src = """<office:document xmlns:office="urn:office" xmlns:draw="urn:draw" xmlns:text="urn:text"
        xmlns:presentation="urn:presentation">
        <office:body><office:presentation>
        <draw:page draw:name="Page1">
            <draw:frame presentation:class="title"><draw:text-box>
              <text:p>Life of a bird</text:p></draw:text-box></draw:frame>
            <draw:frame><draw:text-box><text:p>First flight</text:p></draw:text-box></draw:frame>
            <presentation:notes><text:p>Remember this</text:p></presentation:notes>
        </draw:page><draw:page draw:name="Questions"><text:p>Any thoughts?</text:p></draw:page>
        </office:presentation></office:body></office:document>"""
    if flat:
        path.write_text(src, encoding="utf-8")
    else:
        with ZipFile(path, "w") as z:
            z.writestr("content.xml", src)
    book = open_book(path)
    try:
        assert [s.title for s in book.sections] == ["Life of a bird", "Questions"]
        assert [b.text for b in book.sections[0].blocks] == [
            "Life of a bird",
            "First flight",
            "Remember this",
        ]
        assert book.sections[0].blocks[-1].kind == "quote"
        assert book.toc[-1].pos == Position(1)
    finally:
        if book.close:
            book.close()
