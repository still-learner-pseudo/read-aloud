import pytest

from conftest import PAGE, bottom, typeset
from read_aloud.geometry import (
    CAPTION,
    CODE,
    CONTENTS,
    FIGURE,
    NOTE,
    PAGE_NUMBER,
    REFERENCES,
    TABLE,
    TEXT,
    Paragraph,
    Rect,
    Shape,
    Word,
)
from read_aloud.layout import analyse, carries_on, suggest_margins

LOREM = (
    "the river carried small boats past the old mill while children watched from the bridge "
    "and counted every sail that turned toward the open sea before evening came"
).split()


def prose(tag, count=60):
    """Numbered filler, so that order can be checked exactly."""
    return " ".join(f"{LOREM[n % len(LOREM)]}{tag}{n}" for n in range(count))


def texts(page, kind=None):
    return [
        " ".join(w.text for w in p.words) for p in page.paragraphs if kind is None or p.kind == kind
    ]


def flat(page):
    return " ".join(texts(page))


def test_two_columns_read_left_then_right():
    left, right = prose("a"), prose("b")
    words = typeset(left, 50, 100, 230) + typeset(right, 320, 100, 230)
    assert flat(analyse(words, [], PAGE)) == f"{left} {right}"


def test_columns_with_different_baselines():
    left, right = prose("a"), prose("b")
    words = typeset(left, 50, 100, 230) + typeset(right, 320, 105, 230, leading=1.41)
    assert flat(analyse(words, [], PAGE)) == f"{left} {right}"


def test_three_columns_under_a_wide_title():
    title = "A Title Across The Whole Page"
    parts = [prose(t, 50) for t in "abc"]
    words = typeset(title, 50, 40, 500, size=22)
    for n, part in enumerate(parts):
        words += typeset(part, 50 + n * 175, 100, 150)
    assert flat(analyse(words, [], PAGE)) == " ".join([title, *parts])


def test_full_width_heading_divides_columns():
    a, b, c, d = (prose(t, 40) for t in "abcd")
    top = typeset(a, 50, 100, 230) + typeset(b, 320, 100, 230)
    y = bottom(top) + 25
    middle = typeset("Second Part Of The Chapter Starts Here", 50, y, 500, size=20)
    low = typeset(c, 50, y + 45, 230) + typeset(d, 320, y + 45, 230)
    page = analyse(top + middle + low, [], PAGE)
    assert flat(page) == f"{a} {b} Second Part Of The Chapter Starts Here {c} {d}"


def boxed(text, x, y, width):
    words = typeset(text, x + 10, y + 10, width - 20)
    return words, Shape(Rect(x, y, x + width, bottom(words) + 10))


DID_YOU_KNOW = "Did you know? " + prose("n", 24) + "."


def test_box_in_the_middle_of_a_paragraph_is_read_after_it():
    first, second = "Start " + prose("a", 40), prose("b", 40) + " end."
    upper = typeset(first, 50, 100, 500)
    # End the upper part on a full line, as a paragraph cut by a box does.
    note, frame = boxed(DID_YOU_KNOW, 50, bottom(upper) + 15, 500)
    lower = typeset(second, 50, frame.rect.y1 + 15, 500)
    page = analyse(upper + note + lower, [frame], PAGE)
    assert flat(page) == f"{first} {second} {DID_YOU_KNOW}"
    assert [p.kind for p in page.paragraphs] == [TEXT, NOTE]


def test_box_between_finished_paragraphs_stays_in_place():
    first, second = "One " + prose("a", 40) + ".", "Two " + prose("b", 40) + "."
    upper = typeset(first, 50, 100, 500)
    note, frame = boxed(DID_YOU_KNOW, 50, bottom(upper) + 15, 500)
    lower = typeset(second, 50, frame.rect.y1 + 15, 500)
    assert flat(analyse(upper + note + lower, [frame], PAGE)) == f"{first} {DID_YOU_KNOW} {second}"


def test_box_with_text_flowing_around_it():
    before = typeset(prose("a", 40), 50, 100, 500)
    note, frame = boxed(DID_YOU_KNOW, 330, bottom(before) + 6, 220)
    beside = typeset(prose("b", 200), 50, bottom(before) + 3, 265)
    beside = [w for w in beside if w.rect.y0 < frame.rect.y1]
    after = typeset(prose("c", 40) + " end.", 50, bottom(beside) + 3, 500)
    page = analyse(before + beside + after + note, [frame], PAGE)
    wanted = [w.text for w in before + beside + after] + DID_YOU_KNOW.split()
    assert flat(page).split() == wanted


def test_box_inside_one_of_two_columns():
    a1, a2, b = prose("a", 40), prose("c", 30) + " end.", prose("b", 90)
    upper = typeset(a1, 50, 100, 230)
    note, frame = boxed(DID_YOU_KNOW, 50, bottom(upper) + 12, 230)
    lower = typeset(a2, 50, frame.rect.y1 + 12, 230)
    right = typeset(b, 320, 100, 230)
    page = analyse(upper + note + lower + right, [frame], PAGE)
    assert flat(page) == f"{a1} {a2} {DID_YOU_KNOW} {b}"


def test_full_width_box_across_two_columns():
    a, b, c, d = (prose(t, 40) + "." for t in "abcd")
    top = typeset(a, 50, 100, 230) + typeset(b, 320, 100, 230)
    note, frame = boxed(DID_YOU_KNOW, 50, bottom(top) + 15, 500)
    y = frame.rect.y1 + 15
    low = typeset(c, 50, y, 230) + typeset(d, 320, y, 230)
    page = analyse(top + note + low, [frame], PAGE)
    assert flat(page) == f"{a} {b} {DID_YOU_KNOW} {c} {d}"


def test_frame_drawn_with_four_lines_is_a_box():
    text = typeset(prose("a", 60) + ".", 50, 100, 500)
    note, frame = boxed(DID_YOU_KNOW, 50, bottom(text) + 15, 500)
    r = frame.rect
    sides = [
        Rect(r.x0, r.y0, r.x1, r.y0 + 1),
        Rect(r.x0, r.y1 - 1, r.x1, r.y1),
        Rect(r.x0, r.y0, r.x0 + 1, r.y1),
        Rect(r.x1 - 1, r.y0, r.x1, r.y1),
    ]
    page = analyse(text + note, [Shape(s, is_line=True) for s in sides], PAGE)
    assert texts(page, NOTE) == [DID_YOU_KNOW]


def test_header_and_footer_are_left_out():
    words = (
        typeset("Running header", 50, 20, 500)
        + typeset("Body text stays.", 50, 200, 500)
        + typeset("Footer", 50, 770, 500)
    )
    page = analyse(words, [], PAGE, top=0.05, bottom=0.05)
    assert flat(page) == "Body text stays."


def test_lone_page_number_is_never_part_of_a_sentence():
    body = typeset(prose("a", 60), 50, 100, 500)
    page = analyse(body + typeset("17", 290, 760, 50), [], PAGE)
    assert [p.kind for p in page.paragraphs] == [TEXT, PAGE_NUMBER]


def test_margin_detection_with_alternating_headers():
    pages = []
    for n in range(12):
        head = f"{n + 2} Chapter One" if n % 2 else f"The Book Title {n + 2}"
        body = typeset(prose("abcdefghijkl"[n], 200), 50, 100, 500)
        pages.append((typeset(head, 50, 30, 500) + body, PAGE))
    top, low = suggest_margins(pages)
    assert 40 / 800 <= top <= 100 / 800
    assert low == 0


def test_repeated_titles_are_not_headers():
    pages = []
    for n in range(6):
        body = typeset(prose("abcdef"[n], 200), 50, 120, 500)
        title = typeset(f"Rivers, part {n}", 50, 70, 500, size=24)
        pages.append((typeset("Our Planet", 50, 25, 500) + title + body, PAGE))
    top, _ = suggest_margins(pages)
    assert 35 / 800 <= top < 70 / 800


def test_margins_are_not_invented():
    pages = [(typeset(prose("abcdef"[n], 300), 50, 40, 500), PAGE) for n in range(6)]
    assert suggest_margins(pages) == (0, 0)


def test_hyphenated_words_are_joined():
    words = typeset("This is an exam-\nple of state-of-the-\nart text.", 50, 100, 500)
    page = analyse(words, [], PAGE)
    assert flat(page) == "This is an example of state-of-the-art text."
    assert len(page.paragraphs[0].words[3].rects) == 2


def test_ruled_table_is_recognised_and_read_by_row():
    text = typeset("Before the table. " + prose("a", 40), 50, 60, 500)
    rows = [("Name", "Size", "Price"), ("Apple", "12", "30"), ("Pear", "14", "45")]
    y, cells = bottom(text) + 30, []
    for n, row in enumerate(rows):
        for x, cell in zip((60, 250, 430), row, strict=True):
            cells += typeset(cell, x, y + 20 * n, 100)
    rules = [Shape(Rect(50, y + d, 550, y + d + 1), True) for d in (-6, 14, 56)]
    page = analyse(text + cells, rules, PAGE)
    assert " ".join(texts(page, TABLE)) == "Name Size Price Apple 12 30 Pear 14 45"


def test_diagram_labels_are_a_figure():
    text = typeset(prose("a", 60) + ".", 50, 60, 500)
    y = bottom(text) + 30
    words, shapes = [], [Shape(Rect(50, y, 550, y + 200))]
    for n, label in enumerate(["Load Balancer", "Web Server", "Data Store", "Job Queue"]):
        x, top = 70 + 240 * (n % 2), y + 20 + 90 * (n // 2)
        shapes.append(Shape(Rect(x, top, x + 200, top + 60)))
        words += typeset(label, x + 50, top + 20, 150)
    page = analyse(text + words, shapes, PAGE)
    assert {p.kind for p in page.paragraphs} == {TEXT, FIGURE}
    assert len(texts(page, TEXT)) == 1


def test_code_listing_but_not_inline_code():
    text = typeset("Call the function now. " + prose("a", 30), 50, 60, 500)
    text[2].mono = True
    code = typeset(
        "def add(a, b):\nreturn a + b\nprint(add(1, 2))", 60, bottom(text) + 20, 400, mono=True
    )
    page = analyse(text + code, [], PAGE)
    assert [p.kind for p in page.paragraphs][0] == TEXT
    assert "function" in texts(page, TEXT)[0]
    assert " ".join(texts(page, CODE)).startswith("def add(a, b): return")


def test_contents_list():
    lines = "\n".join(f"Chapter {n} " + ". " * 30 + str(n * 7) for n in range(1, 6))
    words = typeset("Contents", 50, 60, 300, size=20) + typeset(lines, 50, 110, 500)
    page = analyse(words, [], PAGE)
    assert [page.paragraphs[0].kind, page.paragraphs[1].kind] == [TEXT, CONTENTS]


def test_bibliography_and_caption():
    refs = "\n".join(f"[{n}] Someone. A paper. 20{n}0." for n in range(1, 5))
    page = analyse(typeset(refs, 50, 100, 500, leading=2), [], PAGE)
    assert {p.kind for p in page.paragraphs} == {REFERENCES}
    caption = typeset("Figure 3.1 – A bridge", 200, 100, 300)
    sentence = typeset("Table 2 shows the result of this.", 50, 300, 500)
    page = analyse(caption + sentence, [], PAGE)
    assert [p.kind for p in page.paragraphs] == [CAPTION, TEXT]


def test_drop_cap():
    body = typeset("nce upon a time there was " + prose("a", 60), 90, 100, 460)
    cap = Word("O", [Rect(50, 100, 85, 138)], 134)
    page = analyse([cap, *body], [], PAGE)
    assert flat(page).startswith("Once upon a time")


def test_indents_start_paragraphs():
    first = typeset("First " + prose("a", 40) + " end.", 50, 100, 500)
    second = typeset("Second", 70, bottom(first) + 3, 480)
    rest = typeset(prose("b", 30), 50, bottom(second) + 3, 500)
    assert len(analyse(first + second + rest, [], PAGE).paragraphs) == 2


@pytest.mark.parametrize(
    "tail, head, joined",
    [("ends without", "stop here", True), ("ends properly.", "Next one", False)],
)
def test_sentences_carry_over_pages(tail, head, joined):
    first = Paragraph(typeset(prose("a", 60) + " " + tail, 50, 600, 500))
    second = Paragraph(typeset(head + " " + prose("b", 20), 50, 50, 500))
    assert carries_on(first, second) is joined


def test_empty_page():
    assert analyse([], [], PAGE).paragraphs == []
    assert analyse(typeset("only header", 50, 10, 300), [], PAGE, top=0.2).paragraphs == []
