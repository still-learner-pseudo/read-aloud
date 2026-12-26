import json
import zipfile

import pytest

from conftest import PAGE
from read_aloud.book import Book, ReadingOptions
from read_aloud.formats import as_pdf
from read_aloud.library import Library
from read_aloud.pdf import DocumentError, PdfDocument

STORY = "The quick brown fox jumps over the lazy dog. It then sleeps in the warm sun all day."


def read_all(path):
    book = Book(path)
    text = " ".join(u.text for n in range(len(book)) for u in book.utterances(n, resumed=n > 0))
    book.close()
    return text


def test_words_and_positions(make_pdf):
    pdf = PdfDocument(make_pdf([[("text", 50, 100, 500, 14, STORY)]]))
    words, _ = pdf.read_page(0)
    assert " ".join(w.text for w in words) == STORY
    assert words[0].rect.x0 == pytest.approx(50, abs=3)
    assert 95 < words[0].rect.cy < 118
    assert pdf.page_size(0) == pytest.approx(PAGE, abs=1)
    data, width, height, stride = pdf.render(0, 0.5)
    assert len(data) == stride * height and width == 300


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_rotated_pages(make_pdf, tmp_path, turn):
    import pypdfium2

    source = pypdfium2.PdfDocument(str(make_pdf([[("text", 50, 100, 500, 14, STORY)]])))
    source[0].set_rotation(turn)
    path = tmp_path / "turned.pdf"
    source.save(str(path))
    words, _ = PdfDocument(path).read_page(0)
    size = PdfDocument(path).page_size(0)
    assert size == pytest.approx(PAGE[::-1] if turn != 180 else PAGE, abs=1)
    assert all(0 <= w.rect.x0 and w.rect.x1 <= size[0] and w.rect.y1 <= size[1] for w in words)


def test_note_box_in_a_real_pdf(make_pdf):
    first = "Rivers shape the land slowly over many thousands of years and they carry " * 3
    second = "sand down to the sea where it settles in wide layers on the floor below. " * 3
    note = "Did you know? The longest river in the world is still a matter of some debate."
    page = [
        ("text", 50, 80, 500, 13, first.strip()),
        ("rect", 50, 160, 500, 60, "#cfe8ff"),
        ("text", 62, 168, 470, 13, note),
        ("text", 50, 235, 500, 13, second.strip()),
    ]
    text = read_all(make_pdf([page]))
    assert text.index("carry sand") < text.index("Did you know?")
    assert text.endswith("debate.")


def test_sentence_over_a_page_break_is_spoken_once(make_pdf):
    start = "This opening line is long enough to fill the page from left to right and then it " * 2
    path = make_pdf(
        [[("text", 50, 700, 500, 13, start.strip())],
         [("text", 50, 60, 500, 13, "finishes over here. Another sentence follows it.")]]
    )  # fmt: skip
    book = Book(path)
    assert book.utterances(0)[-1].text.endswith("then it finishes over here.")
    assert [u.text for u in book.utterances(1, resumed=True)] == ["Another sentence follows it."]
    # Starting on page two, or stopping after page one, must not cross the break.
    assert book.utterances(1)[0].text == "finishes over here."
    assert book.utterances(0, last=0)[-1].text.endswith("then it")


def test_margins_change_what_is_read(make_pdf):
    pages = [
        [("text", 50, 25, 500, 11, f"My Book Title {n}"),
         ("text", 50, 120, 500, 13, f"Page {word} has its own words here.")]
        for n, word in enumerate(["one", "two", "three", "four", "five"], 1)
    ]  # fmt: skip
    book = Book(make_pdf(pages))
    top, bottom = book.detect_margins()
    assert 0.04 < top < 0.15 and bottom == 0
    assert "Title" in book.utterances(0)[0].text
    book.set_options(ReadingOptions(top, bottom))
    assert [u.text for u in book.utterances(0)] == ["Page one has its own words here."]


def test_bad_files(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 nonsense")
    with pytest.raises(DocumentError):
        Book(broken)
    with pytest.raises(DocumentError, match="not found"):
        as_pdf(tmp_path / "missing.pdf", tmp_path)
    odd = tmp_path / "a.xyz"
    odd.write_text("x")
    with pytest.raises(DocumentError, match="not supported"):
        as_pdf(odd, tmp_path)
    fake = tmp_path / "fake.docx"
    fake.write_text("not a zip")
    with pytest.raises(DocumentError, match="damaged"):
        as_pdf(fake, tmp_path)
    empty = tmp_path / "empty.txt"
    empty.write_text(" \n")
    with pytest.raises(DocumentError, match="no text"):
        as_pdf(empty, tmp_path)


def _docx(path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-'
                   'package.relationships+xml"/>'
                   f'<Override PartName="/word/document.xml" ContentType="{main}"/>'
                   "</Types>")  # fmt: skip
        z.writestr("_rels/.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   f'relationships"><Relationship Id="r1" Type="{kind}" '
                   'Target="word/document.xml"/></Relationships>')  # fmt: skip
        z.writestr("word/document.xml",
                   f"<w:document {w}><w:body><w:p><w:r><w:t>{STORY}</w:t></w:r></w:p>"
                   "</w:body></w:document>")  # fmt: skip


def _odt(path):
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')  # fmt: skip
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("content.xml", f"<office:document-content {ns}><office:body><office:text>"
                   f"<text:p>{STORY}</text:p></office:text></office:body>"
                   "</office:document-content>")  # fmt: skip


def _epub(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile '
                   'full-path="OPS/book.opf"/></rootfiles></container>')  # fmt: skip
        z.writestr("OPS/book.opf",
                   '<package><manifest><item id="b" href="two.xhtml"/><item id="a" '
                   'href="one.xhtml"/></manifest><spine><itemref idref="a"/>'
                   '<itemref idref="b"/></spine></package>')  # fmt: skip
        head, tail = STORY.split(". ")
        z.writestr("OPS/one.xhtml", f"<html><head><title>x</title></head><body><p>{head}.</p>"
                   "<script>bad()</script></body></html>")  # fmt: skip
        z.writestr("OPS/two.xhtml", f"<html><body><p>{tail}</p></body></html>")


def _plain(template):
    return lambda path: path.write_text(template.replace("STORY", STORY), "utf-8")


@pytest.mark.parametrize(
    "suffix, write",
    [
        (".txt", _plain("STORY")),
        (".md", _plain("STORY")),
        (".html", _plain("<style>p{}</style><p>STORY</p><script>x()</script>")),
        (".rtf", _plain(r"{\rtf1\ansi STORY}")),
        (".docx", _docx),
        (".odt", _odt),
        (".epub", _epub),
    ],
)
def test_every_format_reads_the_same(tmp_path, suffix, write):
    source = tmp_path / f"story{suffix}"
    write(source)
    pdf = as_pdf(source, tmp_path / "cache")
    assert read_all(pdf) == STORY
    stamp = pdf.stat().st_mtime_ns
    assert as_pdf(source, tmp_path / "cache").stat().st_mtime_ns == stamp  # cached


def test_long_text_runs_over_pages(tmp_path):
    source = tmp_path / "long.txt"
    body = "\n\n".join(f"Paragraph number {n} says that {STORY}" for n in range(60))
    source.write_text(body)
    pdf = as_pdf(source, tmp_path)
    assert len(Book(pdf)) > 2
    text = read_all(pdf)
    assert [text.count(f"number {n} says") for n in range(60)] == [1] * 60


def test_library_survives_moves_and_damage(tmp_path):
    document = tmp_path / "a.pdf"
    document.write_bytes(b"content" * 100)
    library = Library(tmp_path / "library.json")
    record = library.open(document)
    record["position"] = {"page": 4, "x": 1, "y": 2}
    assert library.add_bookmark(record, 9, 5, 5, "later")
    assert library.add_bookmark(record, 2, 5, 5, "earlier")
    assert not library.add_bookmark(record, 2, 5.2, 5, "same")

    moved = document.rename(tmp_path / "renamed.pdf")
    again = Library(tmp_path / "library.json")
    record = again.open(moved)
    assert record["position"]["page"] == 4
    assert [m["text"] for m in record["bookmarks"]] == ["earlier", "later"]
    assert again.recent() == [moved.resolve()]

    (tmp_path / "library.json").write_text("{ broken")
    assert Library(tmp_path / "library.json").data["documents"] == {}
    assert (tmp_path / "library.damaged").exists()
    json.dumps(record)
