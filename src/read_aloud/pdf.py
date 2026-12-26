"""PDF access through PDFium: rendering, words with positions, and drawn shapes."""

from __future__ import annotations

import ctypes
import math
import re
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from .geometry import Rect, Shape, Word, union

_HYPHENS = {"\x02", "\xad", "\ufffe"}
_REFERENCE_MARKS = set("0123456789*†‡§¶,")
_MAX_FORM_DEPTH = 4
_MONO_NAME = re.compile(r"mono|courier|cmtt|sftt|consol|menlo|typewriter|inconsolata", re.I)
_FIXED_PITCH = 1


class DocumentError(Exception):
    """The document could not be opened; the message is fit to show the user."""


class PasswordRequired(DocumentError):
    pass


def is_cjk(ch: str) -> bool:
    """Scripts written without spaces, where every character is highlighted alone."""
    return "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"


class PdfDocument:
    """PDFium is not thread safe, so use one instance from one thread only."""

    def __init__(self, path: str | Path, password: str | None = None):
        self.path = Path(path)
        try:
            self._doc = pdfium.PdfDocument(str(path), password=password)
        except pdfium.PdfiumError as exc:
            if "password" in str(exc).lower():
                raise PasswordRequired("This PDF needs a password.") from exc
            raise DocumentError("This file is damaged or is not a PDF.") from exc
        if not len(self._doc):
            raise DocumentError("This PDF has no pages.")
        self._sizes: dict[int, tuple[float, float]] = {}

    def __len__(self) -> int:
        return len(self._doc)

    def close(self) -> None:
        self._doc.close()

    def page_size(self, index: int) -> tuple[float, float]:
        if index not in self._sizes:
            self._sizes[index] = self._doc.get_page_size(index)
        return self._sizes[index]

    def render(self, index: int, scale: float) -> tuple[bytes, int, int, int]:
        """Return (BGRx pixels, width, height, stride)."""
        page = self._doc[index]
        try:
            bitmap = page.render(scale=scale, prefer_bgrx=True, rev_byteorder=False)
            try:
                return bytes(bitmap.buffer), bitmap.width, bitmap.height, bitmap.stride
            finally:
                bitmap.close()
        finally:
            page.close()

    def read_page(self, index: int) -> tuple[list[Word], list[Shape]]:
        page = self._doc[index]
        try:
            to_view = _view_transform(page)
            textpage = page.get_textpage()
            try:
                words = _read_words(textpage.raw, to_view, index)
                # Text outside the trimmed page is never visible to a reader.
                area = Rect(0, 0, *page.get_size())
                if trim := page.get_trimbox(fallback_ok=False):
                    area = _to_rect(to_view, *trim)
                words = [w for w in words if area.contains(w.rect.cx, w.rect.cy)]
            finally:
                textpage.close()
            return words, _read_shapes(page, to_view)
        finally:
            page.close()


def _view_transform(page):
    """Build a fast PDF-space to top-left-space mapping, honouring /Rotate and crop."""
    width, height = page.get_size()
    unit = 1000

    def probe(x: float, y: float) -> tuple[float, float]:
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(
            page.raw, 0, 0, round(width * unit), round(height * unit), 0, x, y, dx, dy
        )
        return dx.value / unit, dy.value / unit

    ox, oy = probe(0, 0)
    ax, ay = probe(1000, 0)
    bx, by = probe(0, 1000)
    a, b = (ax - ox) / 1000, (ay - oy) / 1000
    c, d = (bx - ox) / 1000, (by - oy) / 1000

    def point(x: float, y: float) -> tuple[float, float]:
        return ox + a * x + c * y, oy + b * x + d * y

    return point


def _to_rect(to_view, left, bottom, right, top) -> Rect:
    x0, y0 = to_view(left, bottom)
    x1, y1 = to_view(right, top)
    return Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _is_mono(tp, index: int) -> bool:
    name = ctypes.create_string_buffer(128)
    flags = ctypes.c_int()
    raw.FPDFText_GetFontInfo(tp, index, name, len(name), flags)
    return bool(flags.value & _FIXED_PITCH or _MONO_NAME.search(name.value.decode("latin-1")))


def _read_words(tp, to_view, page_index: int) -> list[Word]:
    count = raw.FPDFText_CountChars(tp)
    box = raw.FS_RECTF()
    ox, oy = ctypes.c_double(), ctypes.c_double()

    # Direction of upright text in page space, so sideways margin notes can be dropped.
    zero, right = to_view(0, 0), to_view(1, 0)
    page_angle = math.atan2(right[1] - zero[1], right[0] - zero[0])

    words: list[Word] = []
    sideways: list[Word] = []
    chars: list[str] = []
    rects: list[Rect] = []
    base = 0.0
    upright = True
    mono = False
    doubtful = False

    def flush() -> None:
        if chars:
            text = "".join(chars)
            if any(not ch.isspace() for ch in text):
                target = words if upright else sideways
                target.append(Word(text, [union(rects)], base, mono, page_index))
        chars.clear()
        rects.clear()

    i = 0
    while i < count:
        code = raw.FPDFText_GetUnicode(tp, i)
        index = i
        i += 1
        if 0xD800 <= code < 0xDC00 and i < count:  # surrogate pair
            low = raw.FPDFText_GetUnicode(tp, i)
            if 0xDC00 <= low < 0xE000:
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
                i += 1
        ch = chr(code) if code and not 0xD800 <= code < 0xE000 else "\ufffd"
        if ch in _HYPHENS:
            ch = "-"
        elif ch.isspace() or code < 32 or ch in "\u200b\ufeff":
            if raw.FPDFText_IsGenerated(tp, index) == 1:
                doubtful = True  # PDFium guessed this break; the gap will tell
            else:
                flush()
            continue

        if not raw.FPDFText_GetLooseCharBox(tp, index, box):
            continue
        rect = _to_rect(to_view, box.left, box.bottom, box.right, box.top)
        raw.FPDFText_GetCharOrigin(tp, index, ox, oy)
        baseline = to_view(ox.value, oy.value)[1]
        angle = raw.FPDFText_GetCharAngle(tp, index) - page_angle
        char_upright = abs(math.remainder(angle, 2 * math.pi)) < 0.2

        if chars:
            last = rects[-1]
            tall = max(rects[0].height, 1.0)
            if (
                char_upright
                and upright
                and ch in _REFERENCE_MARKS
                and rect.height < 0.85 * tall
                and base - baseline > 0.15 * tall
                and sum(c.isalpha() for c in chars) >= 3
            ):
                continue  # a raised footnote number is not part of the word
            jumped = upright and (
                rect.x0 - last.x1 > (0.1 if doubtful else 0.35) * tall
                or rect.x1 < last.x0 - 0.35 * tall
                or abs(baseline - base) > 0.6 * tall
            )
            if jumped or char_upright != upright or is_cjk(ch) or is_cjk(chars[-1]):
                # Closing punctuation stays with the character before it.
                if jumped or char_upright != upright or ch.isalnum():
                    flush()
        doubtful = False
        if not chars:
            base, upright, mono = baseline, char_upright, _is_mono(tp, index)
        chars.append(ch)
        rects.append(rect)
    flush()
    return words or sideways


def _read_shapes(page, to_view) -> list[Shape]:
    shapes: list[Shape] = []
    kinds = ctypes.c_int(), ctypes.c_int()
    rgba = [ctypes.c_uint() for _ in range(4)]
    edges = [ctypes.c_float() for _ in range(4)]

    def visible_fill(obj) -> bool:
        if not raw.FPDFPageObj_GetFillColor(obj, *rgba):
            return True  # patterns and gradients
        r, g, b, a = (c.value for c in rgba)
        return a > 8 and min(r, g, b) < 250

    def visit(obj, matrices, depth) -> None:
        kind = raw.FPDFPageObj_GetType(obj)
        if kind == raw.FPDF_PAGEOBJ_FORM:
            if depth >= _MAX_FORM_DEPTH:
                return
            matrix = raw.FS_MATRIX()
            if not raw.FPDFPageObj_GetMatrix(obj, matrix):
                return
            for n in range(raw.FPDFFormObj_CountObjects(obj)):
                visit(raw.FPDFFormObj_GetObject(obj, n), [matrix, *matrices], depth + 1)
            return
        if kind == raw.FPDF_PAGEOBJ_PATH:
            raw.FPDFPath_GetDrawMode(obj, *kinds)
            filled = bool(kinds[0].value) and visible_fill(obj)
            if not filled and not kinds[1].value:
                return
        elif kind != raw.FPDF_PAGEOBJ_IMAGE:
            return
        if not raw.FPDFPageObj_GetBounds(obj, *edges):
            return
        left, bottom, right, top = (e.value for e in edges)
        corners = [(left, bottom), (right, top), (left, top), (right, bottom)]
        for m in matrices:
            corners = [(m.a * x + m.c * y + m.e, m.b * x + m.d * y + m.f) for x, y in corners]
        points = [to_view(x, y) for x, y in corners]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        rect = Rect(min(xs), min(ys), max(xs), max(ys))
        shapes.append(Shape(rect, is_line=min(rect.width, rect.height) < 3))

    for n in range(raw.FPDFPage_CountObjects(page.raw)):
        visit(raw.FPDFPage_GetObject(page.raw, n), [], 0)
    return shapes
