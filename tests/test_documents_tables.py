"""Tables should stay in reading order even when the page has a plausible gutter."""

import pymupdf

from peruse.formats import open_book


def test_regular_pdf_table_preserves_rows_columns_and_links(tmp_path):
    path = tmp_path / "weather.pdf"
    rows = [
        ("Date", "Sunset", "Depth", "Rainfall"),
        ("18 Dec", "16:34", "64", "0"),
        ("19 Dec", "16:35", "50", "0"),
        ("20 Dec", "16:36", "27", "0.1"),
        ("21 Dec", "16:37", "74", "0.3"),
    ]
    with pymupdf.open() as doc:
        p = doc.new_page(width=490, height=680)
        p.insert_text((35, 94), "Measurements", fontsize=22)
        for i, row in enumerate(rows):
            for col, text in enumerate(row):
                p.insert_text(
                    (38 + 112 * col, 130 + i * 30), text, fontname="hebo" if i == 0 else "helv"
                )
        p.insert_link(
            {
                "kind": pymupdf.LINK_URI,
                "from": pymupdf.Rect(373, 117, 432, 134),
                "uri": "https://example.org/rain",
            }
        )
        p.insert_text((35, 325), "All readings were checked against last year's records.")
        doc.save(path)
    book = open_book(path)
    try:
        blocks = book.sections[0].blocks
        assert blocks[0].text == "Measurements" and blocks[-1].text.startswith("All readings")
        table = blocks[1:-1]
        assert [tuple(s.strip() for s in b.text.split("│")) for b in table] == rows
        assert len({b.text.rindex("│") for b in table}) == 1
        header = table[0]
        link = next(s for s in header.spans if s.href)
        assert header.text[link.start : link.end] == "Rainfall"
        assert all(0 <= s.start < s.end <= len(header.text) for s in header.spans)
    finally:
        book.close()


def test_pdf_two_column_figures_stay_aligned(tmp_path):
    path = tmp_path / "observations.pdf"
    with pymupdf.open() as doc:
        p = doc.new_page(width=400, height=600)
        for i, (name, value) in enumerate(
            [("Hour", "Count"), ("Morning", "14"), ("Noon", "6"), ("Evening", "11")]
        ):
            p.insert_text((40, 100 + i * 22), name)
            p.insert_text((260, 100 + i * 22), value)
        doc.save(path)
    book = open_book(path)
    try:
        assert [b.text.split() for b in book.sections[0].blocks] == [
            ["Hour", "│", "Count"],
            ["Morning", "│", "14"],
            ["Noon", "│", "6"],
            ["Evening", "│", "11"],
        ]
    finally:
        book.close()
