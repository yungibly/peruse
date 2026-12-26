"""The printed page and the reflowed text share positions, even after editing wraps."""

from io import BytesIO
from threading import Event

import pymupdf
import pytest
from PIL import Image

from peruse.find import find
from peruse.formats import open_book
from peruse.model import BookError, PageInfo, Position


def _center(box):
    x, y, right, bottom = box
    return (x + right) / 2, (y + bottom) / 2


def _visible(page, box):
    width, height = page.rect.width, page.rect.height
    x, y, right, bottom = box * page.rotation_matrix
    return x / width, y / height, right / width, bottom / height


def test_search_and_pointer_round_trip_on_cropped_rotated_pages(tmp_path):
    path = tmp_path / "headlands.PDF"
    with pymupdf.open() as doc:
        for rotation in (0, 90, 180, 270):
            page = doc.new_page(width=480, height=680)
            page.insert_text((64, 115), "The mountain", fontsize=25)
            page.insert_text((64, 166), "Two silver clouds and a silver lining.", fontsize=13)
            page.insert_text((64, 215), "A moun-\ntain opens.", fontsize=13)
            page.insert_text((64, 265), "  Leading space, and punctuation!", fontsize=13)
            page.insert_text((64, 310), "白猫夜雨", fontname="china-s", fontsize=14)
            page.set_cropbox(pymupdf.Rect(20, 30, 460, 650))
            page.set_rotation(rotation)
        doc.save(path)

    book = open_book(path)
    try:
        hits = find(book, "silver", False, Event())
        assert len(hits) == 8
        with pymupdf.open(path) as doc:
            for i, page in enumerate(doc):
                section = book.sections[i]
                info = section.paper
                assert info.em == pytest.approx(13 / page.rect.width)
                assert info.chars > 90 and len(info.headings) == 1
                title = page.search_for("The mountain")[0]
                assert info.headings[0] == pytest.approx(_visible(page, title))

                # Duplicate words share a line. The later hit must never snap
                # to the first occurrence or the start of the paragraph.
                for j, box in enumerate(page.search_for("silver")):
                    hit = hits[2 * i + j]
                    (bounds,) = book.page_boxes(hit.pos, hit.end)
                    assert bounds == pytest.approx(_visible(page, box))
                    assert book.page_point(i, *_center(bounds)) == hit.pos

                assert section.blocks[2].text == "A mountain opens."
                split = book.page_boxes(Position(i, 2, 2), Position(i, 2, 10))
                assert len(split) == 2
                for box in split:
                    assert book.page_point(i, *_center(box)) == Position(i, 2, 2)

                # Whitespace was stripped, and the Japanese text has no word breaks.
                for block, start, end in ((3, 0, 7), (3, 13, 14), (4, 2, 3)):
                    pos = Position(i, block, start)
                    (bounds,) = book.page_boxes(pos, Position(i, block, end))
                    assert book.page_point(i, *_center(bounds)) == pos
    finally:
        book.close()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_user_unit_preserves_cropped_text_links_and_figures(tmp_path, rotation):
    path = tmp_path / "scaled.pdf"
    stream = BytesIO()
    Image.new("RGB", (40, 40), "green").save(stream, "PNG")
    uri = "https://example.org"
    with pymupdf.open() as doc:
        for unit in (1, 2):
            page = doc.new_page(width=500, height=750)
            page.insert_text((70, 132), "Candlelight", fontsize=21)
            page.insert_text((70, 174), "Candles and lanterns on the shore.", fontsize=11)
            page.insert_image((124, 290, 304, 437), stream=stream.getvalue())
            title = page.search_for("Candlelight")[0]
            page.insert_link({"kind": pymupdf.LINK_URI, "from": title, "uri": uri})
            page.set_cropbox(pymupdf.Rect(25, 47, 445, 694))
            page.set_rotation(rotation)
            doc.xref_set_key(page.xref, "UserUnit", str(unit))
        doc.save(path)

    book = open_book(path)
    try:
        plain, scaled = book.sections
        (link,) = plain.page_links
        assert scaled.page_links[0].bounds == pytest.approx(link.bounds)
        assert any(span.href == uri for span in scaled.blocks[0].spans)
        (title,) = book.page_boxes(Position(1), Position(1, 0, 11))
        assert title == pytest.approx(link.bounds)
        assert book.page_point(1, *_center(link.bounds)) == Position(1)
        assert scaled.paper.headings[0] == pytest.approx(link.bounds)
        assert scaled.paper.figures[0] == pytest.approx(plain.paper.figures[0])
        assert scaled.paper.em == pytest.approx(plain.paper.em)
    finally:
        book.close()


def test_figure_masks_include_small_photos_and_scans_without_decoding(tmp_path, monkeypatch):
    path = tmp_path / "illustrated.pdf"
    stream = BytesIO()
    Image.new("RGB", (40, 40), "orange").save(stream, "PNG")
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((40, 80), "Reading the night sky")
        small = pymupdf.Rect(200, 100, 280, 160)  # 2% of the page, omitted from reflow
        inline = pymupdf.Rect(40, 200, 360, 350)
        for box in (small, inline, pymupdf.Rect(40, 370, 52, 382)):
            page.insert_image(box, stream=stream.getvalue(), keep_proportion=False)
        page.insert_text((40, 430), "The moon rose.")
        page.set_rotation(90)
        expected = [_visible(page, r) for r in (small, inline)]
        scan = doc.new_page(width=400, height=600)
        scan.insert_image(scan.rect, stream=stream.getvalue(), keep_proportion=False)
        doc.save(path)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", lambda *a, **k: pytest.fail("decoded pixels"))
    book = open_book(path)
    try:
        page = book.sections[0]
        assert len(page.paper.figures) == 2
        for region, box in zip(page.paper.figures, expected, strict=True):
            assert region == pytest.approx(box)
        assert [b.kind for b in page.blocks] == ["p", "image", "p"]
        assert book.page_boxes(Position(0, 1), Position(0, 2)) == []
        (word,) = book.page_boxes(Position(0, 2, 4), Position(0, 2, 8))
        assert book.page_point(0, *_center(word)) == Position(0, 2, 4)
        assert book.sections[1].paper == PageInfo(figures=((0, 0, 1, 1),))
        assert not book.page_boxes(Position(1), Position(1, 0, 4))
        assert book.page_point(1, 0.5, 0.5) is None
    finally:
        book.close()


def test_display_title_is_recognized_on_sparse_opening_page(tmp_path):
    path = tmp_path / "title.pdf"
    with pymupdf.open() as doc:
        for credit in ("E. Brown", ""):
            page = doc.new_page(width=400, height=600)
            page.insert_text((40, 120), "Summer evenings", fontsize=32)
            if credit:
                page.insert_text((40, 165), credit, fontsize=14)
        doc.save(path)
    book = open_book(path)
    try:
        opening, divider = book.sections
        assert opening.paper.em == pytest.approx(14 / 400)
        assert len(opening.paper.headings) == 1
        assert divider.paper.headings == opening.paper.headings
    finally:
        book.close()


def test_short_unoutlined_pdf_labels_pages_from_prominent_headings(tmp_path, monkeypatch):
    path = tmp_path / "dispatch.pdf"
    with pymupdf.open() as doc:
        for i, title in enumerate(("The old pier", "The turning tide", "", "Storm watch", "")):
            page = doc.new_page(width=400, height=600)
            if i == 2:
                continue
            page.insert_text((30, 30), f"Dispatch {i + 1}", fontsize=16)
            if title:
                page.insert_text((30, 85), title, fontsize=22)
            page.insert_text((30, 145), "At the far end of the pier, a bell rang in the fog.")
            if not title:
                page.insert_text((30, 400), "An oversized caption", fontsize=22)
        doc.save(path)

    calls = []
    original = pymupdf.Page.get_text

    def tracked(page, *args, **kwargs):
        calls.append(page.number)
        return original(page, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_text", tracked)
    book = open_book(path)
    try:
        expected = ["The old pier", "The turning tide", "Page 3", "Storm watch", "Page 5"]
        assert [e.title for e in book.toc] == expected
        assert [e.pos for e in book.toc] == [Position(i) for i in range(5)]
        assert [s.title for s in book.sections] == expected
        assert not book.sections[0].blocks[0].text.startswith("Dispatch")
        assert max(calls.count(i) for i in range(5)) <= 2
    finally:
        book.close()


def test_larger_unoutlined_pdf_stays_lazy(tmp_path, monkeypatch):
    path = tmp_path / "long.pdf"
    with pymupdf.open() as doc:
        for i in range(30):
            doc.new_page().insert_text((50, 130), f"Day {i + 1}", fontsize=20)
        doc.save(path)

    monkeypatch.setattr(pymupdf.Page, "get_text", lambda *a, **k: pytest.fail("eager text load"))
    book = open_book(path)
    try:
        assert len(book.toc) == 30 and book.toc[-1].pos == Position(29)
    finally:
        book.close()


def test_alignment_and_column_order_preserve_positions(tmp_path):
    path = tmp_path / "tables.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        for i, name in enumerate(("Hour", "Morning", "Noon", "Evening")):
            page.insert_text((40, 100 + i * 22), name)
            page.insert_text((260, 100 + i * 22), "Count" if not i else "12")
        page = doc.new_page(width=400, height=600)
        for i in range(4):
            for x in (40, 260):
                page.insert_text((x, 100 + i * 32), "old pier")
        doc.save(path)

    book = open_book(path)
    try:
        row = book.sections[0].blocks[2].text
        assert row.split() == ["Noon", "│", "12"]
        start = Position(0, 2, row.index("12"))
        assert not book.page_boxes(Position(0, 2, 4), start)
        (cell,) = book.page_boxes(start, Position(0, 3))
        assert cell[0] == pytest.approx(260 / 400)
        assert book.page_point(0, *_center(cell)) == start
        # The phrase spans the last block in one column and the first in the next.
        hit = find(book, "pier old", False, Event())[3]
        left, right = book.page_boxes(hit.pos, hit.end)
        assert left[0] < 0.5 < right[0] and right[1] < left[1]
        assert book.page_point(1, *_center(left)) == hit.pos
        assert book.page_point(1, *_center(right)) == Position(1, hit.end.block)
    finally:
        book.close()


def test_glyphs_are_lazy_bounded_and_released_on_close(tmp_path, monkeypatch):
    path = tmp_path / "logs.pdf"
    with pymupdf.open() as doc:
        for i in range(8):
            page = doc.new_page()
            page.insert_text((40, 190), f"At sea on day {i + 1}.")
        doc.save(path)

    calls = []
    original = pymupdf.Page.get_text

    def tracked(page, variant, *args, **kwargs):
        if variant == "rawdict":
            calls.append(page.number)
        return original(page, variant, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_text", tracked)
    book = open_book(path)
    try:
        hits = find(book, "sea", False, Event())
        assert len(hits) == 8 and not calls
        assert not book.page_boxes(Position(), Position())
        assert not book.page_boxes(Position(), Position(1))
        assert book.page_point(0, -1, 0) is None
        assert not calls
        for hit in hits:
            (box,) = book.page_boxes(hit.pos, hit.end)
            assert book.page_point(hit.pos.section, *_center(box)) == hit.pos
        assert calls == list(range(8))
        assert book.page_boxes(hits[0].pos, hits[0].end)
        assert calls[-1] == 0
    finally:
        book.close()
    with pytest.raises(BookError, match="closed"):
        book.page_point(0, 0, 0)
    with pytest.raises(BookError, match="closed"):
        book.page_boxes(Position(), Position(0, 0, 2))


def test_numeric_body_cells_are_never_treated_as_folios(tmp_path):
    path = tmp_path / "table.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=460, height=610)
        for row in range(15):
            for col in range(8):
                page.insert_text(
                    (20 + col * 52, 80 + row * 31), str(100 + col + 8 * row), fontsize=10
                )
        page.insert_text((220, 590), "1", fontsize=9)
        doc.save(path)
    book = open_book(path)
    try:
        (folio,) = book.sections[0].paper.folios
        assert folio[1] > 0.9
    finally:
        book.close()
