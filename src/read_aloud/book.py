"""An open document as the reader sees it: pages of sentences in reading order."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path

from .geometry import (
    CODE,
    CONTENTS,
    FIGURE,
    PAGE_NUMBER,
    REFERENCES,
    TABLE,
    TEXT,
    PageText,
    Paragraph,
    Word,
)
from .layout import analyse, carries_on, suggest_margins
from .pdf import PdfDocument
from .speech.text import Utterance, make_utterance, split_sentences

DEFAULT_SKIP = frozenset({FIGURE, TABLE, CODE, CONTENTS, REFERENCES})


@dataclass(frozen=True)
class ReadingOptions:
    top: float = 0.0  # fraction of the page height left unread at the top
    bottom: float = 0.0
    skip: frozenset[str] = field(default=DEFAULT_SKIP)
    skip_citations: bool = True


class Book:
    def __init__(self, pdf_path: Path, password: str | None = None):
        self.pdf = PdfDocument(pdf_path, password)
        self.options = ReadingOptions()
        self._raw: OrderedDict = OrderedDict()
        self._pages: dict[int, PageText] = {}
        self._find_code = self._mostly_proportional()

    def __len__(self) -> int:
        return len(self.pdf)

    def close(self) -> None:
        self.pdf.close()

    def set_options(self, options: ReadingOptions) -> None:
        if (options.top, options.bottom) != (self.options.top, self.options.bottom):
            self._pages.clear()
        self.options = options

    def _raw_page(self, index: int):
        if index not in self._raw:
            self._raw[index] = self.pdf.read_page(index)
            while len(self._raw) > 40:
                self._raw.popitem(last=False)
        return self._raw[index]

    def _sample(self, count: int) -> list[int]:
        """Neighbouring pages from across the book; left and right headers often differ."""
        total = len(self)
        if total <= count:
            return list(range(total))
        starts = [round(k * (total - 2) / (count // 2 - 1)) for k in range(count // 2)]
        return sorted({p for s in starts for p in (s, s + 1)})

    def _mostly_proportional(self) -> bool:
        mono = every = 0
        for index in self._sample(8):
            for word in self._raw_page(index)[0]:
                every += 1
                mono += word.mono
        return mono < 0.6 * max(1, every)

    def detect_margins(self) -> tuple[float, float]:
        return suggest_margins(
            [(self._raw_page(i)[0], self.pdf.page_size(i)) for i in self._sample(14)]
        )

    def page_text(self, index: int) -> PageText:
        if index not in self._pages:
            words, shapes = self._raw_page(index)
            size = self.pdf.page_size(index)
            o = self.options
            self._pages[index] = analyse(words, shapes, size, o.top, o.bottom, self._find_code)
        return self._pages[index]

    def has_text(self) -> bool:
        return any(self._raw_page(i)[0] for i in self._sample(12))

    def is_read(self, paragraph: Paragraph) -> bool:
        return paragraph.kind != PAGE_NUMBER and paragraph.kind not in self.options.skip

    def words(self, index: int) -> list[Word]:
        """The words that will be read on a page, in order."""
        return [w for p in self.page_text(index).paragraphs if self.is_read(p) for w in p.words]

    def utterances(self, index: int, last: int | None = None, resumed: bool = False):
        """Sentences of a page.

        A sentence that runs over the page break is given whole with the page it starts
        on, unless that page is ``last``. ``resumed`` leaves out the part of this page
        that was already spoken with the page before.
        """
        paragraphs = [p for p in self.page_text(index).paragraphs if self.is_read(p)]
        taken: list[Word] = []
        if resumed and index > 0:
            taken = self._carried(index - 1)
        extra = self._carried(index) if index != last else []
        final = next((p for p in reversed(paragraphs) if p.kind == TEXT), None)
        out: list[Utterance] = []
        skip_ids = {id(w) for w in taken}
        for paragraph in paragraphs:
            words = [w for w in paragraph.words if id(w) not in skip_ids]
            if extra and paragraph is final:
                words = words + extra
            sentences = split_sentences(words)
            for n, sentence in enumerate(sentences):
                utterance = make_utterance(
                    sentence, self.options.skip_citations, n == len(sentences) - 1
                )
                if not utterance.silent:
                    out.append(utterance)
        return out

    def _carried(self, index: int) -> list[Word]:
        """Words on page ``index + 1`` that finish the last sentence of page ``index``."""
        if index + 1 >= len(self):
            return []
        here = [p for p in self.page_text(index).paragraphs if p.kind == TEXT]
        there = [p for p in self.page_text(index + 1).paragraphs if p.kind == TEXT]
        if not here or not there or not carries_on(here[-1], there[0]):
            return []
        words = there[0].words
        total = 0
        for sentence in split_sentences(words):
            total += len(sentence)
            if sentence[-1].text[-1] in '.!?…。！？)"”’]' or total > 60:
                break
        return words[:total]

    def nearest_word(self, page: int, x: float, y: float, reach: float = 1e9) -> Word | None:
        best, distance = None, reach
        for word in self.words(page):
            for r in word.rects:
                dx = max(r.x0 - x, 0, x - r.x1)
                dy = max(r.y0 - y, 0, y - r.y1)
                # A click between lines should pick the line, not a word far along it.
                d = (dx * dx + 4 * dy * dy) ** 0.5
                if d < distance:
                    best, distance = word, d
        return best

    def with_margins(self, top: float, bottom: float) -> ReadingOptions:
        return replace(self.options, top=top, bottom=bottom)
