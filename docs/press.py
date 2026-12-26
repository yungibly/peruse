"""Reproducible two-column original story for visual checks on light and dark paper."""

import pymupdf

STORY = (
    (
        "The spare key",
        (
            "The last lock on the island belonged to the weather station. I had the key in my pocket when the boat came to take me home.",
            "For forty years my father had taken the temperature at six in the morning and six at night. He wrote each number in a narrow black book. After he died I kept the record going.",
            "I liked the way the days lined up on the page. Some winters the mercury fell so low that the old man had to turn the book sideways to fit a minus sign in the margin.",
        ),
        (
            "Once a month a woman from the mainland came to collect the figures. On her last visit she brought a steel box with a little glass eye.",
            "She bolted it to the wall above the door. From now on, she said, the island could send its own reports.",
            "I gave her the station key. She fastened it to a ring with a dozen others. Then she held out her hand again.",
            "I had forgotten about the spare.",
        ),
    ),
    (
        "A change in the weather",
        (
            "I found it in the lining of my coat. The brass had gone green in the salt air and there was a loop of red wool through the handle.",
            "By then the boat was halfway across the sound. I could still see the white roof of the station above the line of the cliffs.",
        ),
        (
            "At six that evening I called the mainland office. The machine was working beautifully, the woman told me. She could tell me the temperature to a hundredth of a degree.",
            "I took out the narrow black book and wrote it down.",
        ),
    ),
)


def press(path):
    with pymupdf.open() as doc:
        doc.set_metadata({"title": "The spare key", "author": "Peruse"})
        for i, (title, left, right) in enumerate(STORY, 1):
            page = doc.new_page(width=472, height=640)
            page.insert_text(
                (34, 36), "ISLAND STORIES      /      FICTION", fontname="helv", fontsize=9
            )
            page.draw_line((34, 49), (438, 49), color=(0.66,) * 3, width=0.6)
            page.insert_text((34, 92), title, fontname="tibo", fontsize=28)
            for x, column in [(34, left), (246, right)]:
                y = 117
                for paragraph in column:
                    space = page.insert_textbox(
                        (x, y, x + 192, 576),
                        paragraph,
                        fontname="tiro",
                        fontsize=13,
                        lineheight=1.24,
                    )
                    if space < 0:
                        raise ValueError("Paragraph did not fit")
                    y = 576 - space + 13
            page.insert_text((232, 610), str(i), fontsize=10)
        doc.save(path, deflate=True)
