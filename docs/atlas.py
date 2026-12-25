"""A small, reproducible illustrated PDF for the terminal walkthrough."""

from math import sin

import pymupdf

INK = (0.045, 0.16, 0.22)
CREAM = (0.998, 0.966, 0.865)
CINNABAR = (0.81, 0.25, 0.12)
SKY = (0.64, 0.84, 0.83)
TEAL = (0.045, 0.41, 0.47)
CHAPTERS = [
    ("An Atlas of Tides", "Joseph Hale"),
    (
        "The turning tide",
        "At noon the harbour seems to hold its breath. The water hangs at the lip of the quay. Then a little line of foam, scarcely wider than a thread, takes the first step out to sea.",
    ),
    (
        "The high rocks",
        "The dark band along the foot of each cliff tells you how far the sea has climbed. Look for the limpets. Even on the driest afternoon they know the water will return.",
    ),
    (
        "Across the sound",
        "By four we could see the old road. In a little less than an hour it would stretch from the edge of the village all the way to the lighthouse.",
    ),
    (
        "Spring water",
        "We watched a bright moon come up behind the island. The evening tide was the highest of the month. It lifted the fishing boats level with the station clock.",
    ),
    (
        "A sheltered bay",
        "Inside the reef the water was smooth and green. It seemed impossible that the white line on the horizon could be made of the same material.",
    ),
    (
        "The ebb",
        "It was the sound that woke me. A run of small stones down the beach, a pause, then another. By dawn the nearest boat was sitting on the sand.",
    ),
    (
        "Night watch",
        "The light turned twice before I found the channel. When we reached home, the harbour steps had disappeared. All that remained was the iron rail.",
    ),
]


def seascape(page, index, top, height):
    left, right = 32, 368
    horizon = top + height * 0.53
    sky, sea, sun = [
        (SKY, TEAL, CINNABAR),
        (INK, TEAL, CREAM),
        (CREAM, SKY, CINNABAR),
        (CINNABAR, INK, CREAM),
    ][index % 4]
    page.draw_rect((left, top, right, top + height), fill=sky, color=None)
    x = 262 - 39 * (index % 5)
    page.draw_circle((x, horizon - height * 0.16), height * 0.21, color=None, fill=sun)
    for j in range(3):
        ridge = [(left, horizon + 1)]
        for i in range(337):
            dx = (i if j % 2 else 336 - i) / 336
            slope = max(0, 1 - dx * (1.35 + j * 0.55))
            profile = 0.65 + 0.16 * sin(i / 27 + index + j) + 0.09 * sin(i / 11 + j)
            ridge.append((left + i, horizon - height * (0.44 - 0.12 * j) * slope * profile))
        page.draw_polyline([*ridge, (right, horizon + 1)], color=None, fill=[TEAL, SKY, INK][j])
    page.draw_rect((left, horizon, right, top + height), color=None, fill=sea)
    for j in range(16):
        y = horizon + (j + 1) * height * 0.027
        length = 34 * (1 + sin(j * 13 + index)) + 5
        page.draw_line((x - length / 2, y), (x + length / 2, y), color=sun, width=1.7)
    for j in range(5):
        y = top + height * (0.76 + 0.05 * j)
        waves = [(left + i, y + 4 * sin(0.036 * i + index + j * 0.75)) for i in range(337)]
        page.draw_polyline(
            waves + [(right, top + height), (left, top + height)], color=None, fill=INK
        )
        page.draw_polyline(waves, color=CREAM, width=0.7, closePath=False)


def atlas(path):
    with pymupdf.open() as doc:
        doc.set_metadata({"title": "An Atlas of Tides", "author": "Joseph Hale"})
        for index, (title, passage) in enumerate(CHAPTERS):
            page = doc.new_page(width=400, height=540)
            page.draw_rect(page.rect, fill=CREAM, color=None)
            page.insert_text(
                (32, 37),
                "F I E L D   N O T E S     /     C O A S T S",
                fontname="hebo",
                fontsize=9,
                color=INK,
            )
            page.insert_text((343, 37), f"{index + 1:02}", fontname="hebo", fontsize=9, color=INK)
            page.draw_line((32, 49), (368, 49), color=INK, width=0.6)
            page.insert_text(
                (31, 104), title, fontname="tiro", fontsize=43 if not index else 37, color=INK
            )
            if not index:
                page.insert_text((33, 133), passage, fontname="tiit", fontsize=19, color=INK)
                seascape(page, index, 167, 312)
            else:
                above = index % 2
                seascape(page, index, 130 if above else 278, 201)
                start = 357 if above else 136
                page.insert_textbox(
                    (33, start, 367, start + 130),
                    passage,
                    fontname="tiro",
                    fontsize=17,
                    lineheight=1.23,
                    color=INK,
                )
            page.draw_line((32, 498), (368, 498), color=INK, width=0.6)
            page.insert_text(
                (32, 517),
                "COASTAL STUDIES     /     VOL. 04",
                fontname="hebo",
                fontsize=9,
                color=INK,
            )
        doc.set_toc([[1, title, i + 1] for i, (title, _) in enumerate(CHAPTERS)])
        doc[0].insert_link(
            {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(32, 167, 368, 479), "page": 1}
        )
        doc.save(path, deflate=True, garbage=3)
