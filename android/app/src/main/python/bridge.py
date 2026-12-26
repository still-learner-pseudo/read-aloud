"""What the Android app asks of the shared reading engine.

Every function takes plain values and returns JSON, and must be called from one thread
because PDFium is not thread safe. This file has no Android code, so the ordinary test
suite covers it.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from read_aloud.book import DEFAULT_SKIP, Book, ReadingOptions
from read_aloud.convert import CONVERTIBLE, mark_visible_area, to_html
from read_aloud.library import Library, fingerprint
from read_aloud.pdf import DocumentError, PasswordRequired


class _State:
    root: Path
    library: Library
    book: Book | None = None
    record: dict | None = None
    key = ""


_s = _State()


def start(root: str) -> None:
    _s.root = Path(root)
    (_s.root / "documents").mkdir(parents=True, exist_ok=True)
    _s.library = Library(_s.root / "library.json")


def _answer(work) -> str:
    try:
        return json.dumps({"ok": True, **(work() or {})})
    except PasswordRequired as exc:
        return json.dumps({"ok": False, "password": True, "error": str(exc)})
    except DocumentError as exc:
        return json.dumps({"ok": False, "error": str(exc)})


# --- documents --------------------------------------------------------------------


def add_document(incoming: str, name: str) -> str:
    """Keep a private copy of a chosen file, so it opens again later, even offline."""

    def work():
        source = Path(incoming)
        suffix = Path(name).suffix.lower()
        with source.open("rb") as file:
            if file.read(5) == b"%PDF-":
                suffix = ".pdf"
        if suffix != ".pdf" and suffix not in CONVERTIBLE:
            source.unlink(missing_ok=True)
            raise DocumentError(
                "This type of file cannot be opened. PDF, Word (DOCX), EPUB, text, Markdown, "
                "HTML, RTF and ODT files work."
            )
        key = fingerprint(source)
        folder = _s.root / "documents" / key
        folder.mkdir(parents=True, exist_ok=True)
        kept = folder / f"source{suffix}"
        shutil.move(str(source), kept)
        (folder / "name.txt").write_text(name, "utf-8")
        return {"key": key}

    return _answer(work)


def _source(key: str) -> Path:
    found = sorted((_s.root / "documents" / key).glob("source.*"))
    if not found:
        raise DocumentError("This document is no longer on this device.")
    return found[0]


def needs_typesetting(key: str) -> str:
    """Give the HTML of a document that is not a PDF and has not been typeset yet."""

    def work():
        source = _source(key)
        target = source.parent / "typeset.pdf"
        if source.suffix == ".pdf" or target.exists():
            return {"html": None}
        try:
            markup, pictures = to_html(source)
        except DocumentError:
            raise
        except Exception as exc:
            raise DocumentError("This file could not be read. It may be damaged.") from exc
        folder = source.parent / "pictures"
        folder.mkdir(exist_ok=True)
        files = {}
        for n, (picture, data) in enumerate(pictures.items()):
            (folder / str(n)).write_bytes(data)
            files[picture] = str(folder / str(n))
        return {"html": markup, "pictures": files, "target": str(target)}

    return _answer(work)


def typeset_done(key: str) -> str:
    folder = _source(key).parent
    partial = folder / "typeset.pdf.part"
    mark_visible_area(partial)
    partial.replace(folder / "typeset.pdf")
    shutil.rmtree(folder / "pictures", ignore_errors=True)
    return _answer(lambda: None)


def open_document(key: str, password: str | None = None) -> str:
    def work():
        source = _source(key)
        pdf = source if source.suffix == ".pdf" else source.parent / "typeset.pdf"
        book = Book(pdf, password or None)
        if _s.book:
            _s.book.close()
        record = _s.library.open(source)
        name = (source.parent / "name.txt").read_text("utf-8")
        record["name"], record["key"] = name, key
        _s.library.save()
        _s.book, _s.record, _s.key = book, record, key

        margins = record.get("margins")
        found = margins is None
        if found:
            margins = book.detect_margins()
        skip = record.get("skip")
        book.set_options(
            ReadingOptions(
                float(margins[0]),
                float(margins[1]),
                DEFAULT_SKIP if skip is None else frozenset(skip),
                bool(record.get("skip_citations", True)),
            )
        )
        first, last = record.get("range", [1, len(book)])
        position = record.get("position")
        if position and position["page"] >= len(book):
            position = None
        return {
            "name": name,
            "pages": len(book),
            "sizes": [book.pdf.page_size(n) for n in range(len(book))],
            "has_text": book.has_text(),
            "found_margins": found and any(margins),
            "first": first,
            "last": min(last, len(book)),
            "position": position,
            "options": _options(),
            "bookmarks": record["bookmarks"],
        }

    return _answer(work)


def recent() -> str:
    """Documents kept on this device, the last opened first."""
    items = []
    for record in _s.library.data["documents"].values():
        key = record.get("key", "")
        if key and list((_s.root / "documents" / key).glob("source.*")):
            position = record.get("position") or {}
            items.append(
                {
                    "key": key,
                    "name": record.get("name", ""),
                    "page": position.get("page", 0) + 1,
                    "opened": record.get("opened", 0),
                }
            )
    items.sort(key=lambda item: -item["opened"])
    return json.dumps(items)


def forget(key: str) -> None:
    """Remove the kept copy of a document, its bookmarks and its position."""
    if not key.isalnum():
        return
    shutil.rmtree(_s.root / "documents" / key, ignore_errors=True)
    documents = _s.library.data["documents"]
    for name in [n for n, record in documents.items() if record.get("key") == key]:
        del documents[name]
    _s.library.save()


# --- pages ------------------------------------------------------------------------


def render(page: int, scale: float) -> list:
    """RGBA pixels, width and height."""
    data, width, height, stride = _s.book.pdf.render(page, scale, rgba=True)
    if stride != width * 4:
        rows = (data[y * stride : y * stride + width * 4] for y in range(height))
        data = b"".join(rows)
    return [data, width, height]


def _word_id(page: int) -> dict[int, int]:
    return {id(w): n for n, w in enumerate(_s.book.words(page))}


def page_text(page: int) -> str:
    book = _s.book
    text = book.page_text(page)
    return json.dumps(
        {
            "words": [[w.text, [list(r) for r in w.rects]] for w in book.words(page)],
            "skipped": [
                [r.kind, list(r.rect)] for r in text.regions if r.kind in book.options.skip
            ],
        }
    )


def sentences(page: int, last: int, resumed: bool) -> str:
    """Sentences to speak from a page.

    Each has its text, its words as [page, number on that page], and for each word the
    place in the text where its spoken form begins, or -1 if it is not spoken.
    """
    ids: dict[int, dict[int, int]] = {}
    out = []
    for utterance in _s.book.utterances(page, last=last, resumed=resumed):
        text = utterance.text
        words, starts, cursor = [], [], 0
        for word, spoken in zip(utterance.words, utterance.spoken, strict=True):
            if word.page not in ids:
                ids[word.page] = _word_id(word.page)
            words.append([word.page, ids[word.page][id(word)]])
            if spoken:
                cursor = text.index(spoken, cursor)
                starts.append(cursor)
                cursor += len(spoken)
            else:
                starts.append(-1)
        out.append(
            {"text": text, "words": words, "starts": starts, "end": utterance.ends_paragraph}
        )
    return json.dumps(out)


def nearest_word(page: int, x: float, y: float) -> int:
    word = _s.book.nearest_word(page, x, y)
    return _word_id(page)[id(word)] if word else -1


# --- settings, bookmarks and position ----------------------------------------------


def _options() -> dict:
    o = _s.book.options
    return {
        "top": o.top,
        "bottom": o.bottom,
        "skip": sorted(o.skip),
        "citations": o.skip_citations,
    }


def set_margins(top: float, bottom: float) -> str:
    _s.record["margins"] = [top, bottom]
    _s.library.save()
    _s.book.set_options(_s.book.with_margins(top, bottom))
    return json.dumps(_options())


def find_margins() -> str:
    return set_margins(*_s.book.detect_margins())


def set_skip(kinds: str, citations: bool) -> str:
    skip = frozenset(k for k in kinds.split(",") if k)
    o = _s.book.options
    _s.record["skip"], _s.record["skip_citations"] = sorted(skip), citations
    _s.library.save()
    _s.book.set_options(ReadingOptions(o.top, o.bottom, skip, citations))
    return json.dumps(_options())


def set_range(first: int, last: int) -> None:
    _s.record["range"] = [first, last]
    _s.library.save()


def save_position(page: int, word: int) -> None:
    if not _s.record or not _s.book:
        return
    words = _s.book.words(page)
    x = y = 0.0
    if 0 <= word < len(words):
        x, y = words[word].rect.cx, words[word].rect.cy
    _s.record["position"] = {"page": page, "x": x, "y": y}
    _s.library.save()


def add_bookmark(page: int, word: int) -> str:
    words = _s.book.words(page)
    text, x, y = "Page without text", 0.0, 0.0
    if words:
        at = word if 0 <= word < len(words) else 0
        text = " ".join(w.text for w in words[at : at + 9])
        x, y = words[at].rect.cx, words[at].rect.cy
    added = _s.library.add_bookmark(_s.record, page, x, y, text)
    return json.dumps({"added": added, "bookmarks": _s.record["bookmarks"]})


def remove_bookmark(index: int) -> str:
    _s.library.remove_bookmark(_s.record, _s.record["bookmarks"][index])
    return json.dumps({"bookmarks": _s.record["bookmarks"]})
