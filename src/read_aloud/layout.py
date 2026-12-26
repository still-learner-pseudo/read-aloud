"""Works out the order in which a person would read a page.

The steps, in order:

1. Words inside the skipped header and footer bands are dropped.
2. Frames, tables, figures, code and contents lists become *regions*, set aside.
3. The remaining words are grouped into lines, columns and blocks, and the blocks are
   put in reading order.
4. Blocks are cut into paragraphs. A paragraph broken by a column end or by a region is
   stitched back together.
5. Each region is placed after the paragraph it interrupts, never in the middle of it.

This module knows nothing about PDFs or Qt, which keeps it easy to test.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

from .geometry import (
    CAPTION,
    CODE,
    CONTENTS,
    FIGURE,
    NOTE,
    PAGE_NUMBER,
    REFERENCES,
    TABLE,
    TEXT,
    PageText,
    Paragraph,
    Rect,
    Region,
    Shape,
    Word,
    union,
    x_overlap,
)

_TERMINAL = re.compile(r"[.!?:;…。！？][\"'”’»)\]]*$")
_BULLET = re.compile(r"^([•◦▪‣●○■□–—*·-]|\(?[0-9]{1,3}[.)]|\(?[a-zA-Z][.)]|\[[0-9]{1,3}\])$")
_PAGE_NUMBER = re.compile(r"^[-–—]?(\d{1,4}|[ivxlc]{1,7})[-–—]?$", re.I)
_CAPTION = re.compile(r"^(figure|fig\.?|table|listing|algorithm|chart|plate)\s+([A-Z]\.?)?\d", re.I)


@dataclass(eq=False)
class _Line:
    words: list[Word]
    rect: Rect = field(init=False)
    height: float = field(init=False)

    def __post_init__(self) -> None:
        self.rect = union(w.rect for w in self.words)
        self.height = median(w.height for w in self.words)


@dataclass(eq=False)
class _Block:
    lines: list[_Line]
    rect: Rect = field(init=False)

    def __post_init__(self) -> None:
        self.rect = union(line.rect for line in self.lines)


@dataclass(eq=False)
class _Para:
    lines: list[_Line]
    block: _Block

    @property
    def first(self) -> _Line:
        return self.lines[0]

    @property
    def last(self) -> _Line:
        return self.lines[-1]


def analyse(
    words: list[Word],
    shapes: list[Shape],
    page_size: tuple[float, float],
    top: float = 0.0,
    bottom: float = 0.0,
    find_code: bool = True,
) -> PageText:
    """Return the page's paragraphs in reading order.

    ``top`` and ``bottom`` are the fractions of the page height to leave unread.
    ``find_code`` treats fixed-width text as program code; turn it off for documents
    that are typed in a fixed-width font throughout.
    """
    height = page_size[1]
    words = [w for w in words if top * height <= w.rect.cy <= (1 - bottom) * height]
    words = _drop_loose_marks(words)
    if not words:
        return PageText()

    body, numbers = _take_page_number(words, height)
    body, regions = find_regions(body, shapes, page_size, find_code) if body else ([], [])
    paras, before = _flow(body, [r.rect for r in regions])
    text = [Paragraph(_join_words(p.lines)) for p in paras]
    _label(text)

    inner = [
        [Paragraph(_join_words(p.lines), region.kind) for p in _flow(region.words, [])[0]]
        for region in regions
    ]
    order = sorted(range(len(regions)), key=lambda n: (regions[n].rect.y0, regions[n].rect.x0))
    out: list[Paragraph] = []
    for position in range(len(text) + 1):
        for n in order:
            if before[n] == position:
                out.extend(inner[n])
        if position < len(text):
            out.append(text[position])
    out.extend(Paragraph([w], PAGE_NUMBER) for w in numbers)
    return PageText(out, regions)


def _drop_loose_marks(words: list[Word]) -> list[Word]:
    """Remove raised footnote letters and numbers that stand apart from their word."""
    if not words:
        return []
    out = []
    for n, word in enumerate(words):
        follower = words[n + 1] if n + 1 < len(words) else None
        if (
            follower
            and len(word.text) <= 2
            and word.text.isalnum()
            and word.height < 0.85 * follower.height
            and 0.1 * follower.height < follower.baseline - word.baseline < follower.height
            and -1 < follower.rect.x0 - word.rect.x1 < follower.height
        ):
            continue
        out.append(word)
    return out


def _take_page_number(words: list[Word], height: float) -> tuple[list[Word], list[Word]]:
    """Set aside a number standing alone on the first or last row of the page."""
    rows = _rows(words)
    numbers = []
    for row in {id(r): r for r in (rows[0], rows[-1])}.values():
        at_edge = row[0].rect.cy < 0.12 * height or row[0].rect.cy > 0.88 * height
        text = "".join(w.text for w in row)
        if at_edge and len(row) <= 3 and _PAGE_NUMBER.match(text):
            numbers.extend(row)
    taken = {id(w) for w in numbers}
    return [w for w in words if id(w) not in taken], numbers


def _label(paras: list[Paragraph]) -> None:
    """Mark captions and bibliography entries among the running text."""
    entries = [n for n, p in enumerate(paras) if re.match(r"\[\d+\]$", p.words[0].text)]
    if len(entries) >= 3:
        for para in paras[entries[0] :]:
            para.kind = REFERENCES
        # An entry carried over from the page before has no number of its own.
        if entries[0] == 1 and len(paras[0].words) > 6:
            paras[0].kind = REFERENCES
    for para in paras:
        if para.kind == TEXT and len(para.words) < 60 and _is_caption(para.words):
            para.kind = CAPTION


def _is_caption(words: list[Word]) -> bool:
    """Tell "Table 2 – Results" from a sentence that starts "Table 2 shows"."""
    opening = " ".join(w.text for w in words[:2])
    if not _CAPTION.match(opening):
        return False
    follower = words[2].text if len(words) > 2 else ""
    return opening[-1] in ".:" or not follower or not follower[0].islower()


# --- regions ----------------------------------------------------------------------


def find_regions(
    words: list[Word], shapes: list[Shape], page_size: tuple[float, float], find_code: bool = True
) -> tuple[list[Word], list[Region]]:
    """Split words into running text and regions such as notes, tables and figures."""
    regions: list[Region] = []

    def take(rect: Rect, kind: str) -> None:
        nonlocal words
        held = [w for w in words if rect.contains(w.rect.cx, w.rect.cy)]
        if held:
            regions.append(Region(rect, kind, held))
            words = [w for w in words if not rect.contains(w.rect.cx, w.rect.cy)]

    if rect := _contents_area(words):
        take(rect, CONTENTS)
    if find_code:
        for rect in _code_areas(words, shapes):
            take(rect, CODE)
    for rect in _ruled_tables(words, shapes):
        take(rect, TABLE)
    if words:
        for rect, kind in _framed_areas(words, shapes, page_size):
            take(rect, kind)
    return words, regions


def _contents_area(words: list[Word]) -> Rect | None:
    """The span of a table of contents, recognised by its dot leaders."""
    if not words:
        return None
    rows = _rows(words)
    leaders = 0
    entries = []
    for row in rows:
        text = " ".join(w.text for w in row)
        dotted = bool(re.search(r"(\. ?){5,}", text))
        leaders += dotted
        numbered = len(row) > 1 and _PAGE_NUMBER.match(row[-1].text)
        apart = numbered and row[-1].rect.x0 - row[-2].rect.x1 > row[-1].height
        if dotted or apart:
            entries.append(row)
    if leaders < 3:
        return None
    return union(w.rect for row in entries for w in row)


def _code_areas(words: list[Word], shapes: list[Shape]) -> list[Rect]:
    """Runs of neighbouring lines set entirely in a fixed-width font."""
    if not any(w.mono for w in words):
        return []
    lines = [line for row in _split_columns(_rows(words)) for line in row]
    code, blanks, others = [], [], []
    for line in lines:
        named = [w for w in line.words if not w.text.isdigit()]
        if not named:
            blanks.append(line)  # perhaps the number of an empty line of code
        elif sum(w.mono for w in named) > 0.7 * len(named):
            code.append(line)
        else:
            others.append(line)

    areas: list[list[_Line]] = []
    for line in code:
        h = line.height
        if areas:
            last = areas[-1][-1]
            between = Rect(last.rect.x0, last.rect.y1, line.rect.x1, line.rect.y0)
            broken = any(between.contains(o.rect.x0 + 1, o.rect.cy) for o in others)
            if (
                line.rect.y0 - last.rect.y1 < 5 * h
                and x_overlap(line.rect, last.rect) > -9 * h
                and not broken
            ):
                areas[-1].append(line)
                continue
        areas.append([line])

    out = []
    for area in areas:
        rect, h = union(line.rect for line in area), area[0].height
        numbered = area[0].words[0].text.isdigit() and len(area[0].words) > 1
        framed = any(
            s.rect.touches(rect, h) and s.rect.height < 40 * h and s.rect.width > rect.width
            for s in shapes
        )
        apart = all(
            rect.y0 - o.rect.y1 > 0.8 * h or o.rect.cy > rect.y0
            for o in others
            if x_overlap(o.rect, rect) > 0
        )
        # A lone fixed-width line may just be the end of a sentence about code.
        if len(area) == 1 and not (numbered or framed or apart):
            continue
        for line in blanks:
            near = rect.y0 - 3 * h < line.rect.cy < rect.y1 + 3 * h
            if near and rect.x0 - 6 * h < line.rect.x0 <= rect.x0 + 2 * h:
                rect = union([rect, line.rect])
        out.append(rect)
    return out


def _ruled_tables(words: list[Word], shapes: list[Shape]) -> list[Rect]:
    """Tables drawn with horizontal rules only, as is usual in print."""
    if not words:
        return []
    h = median(w.height for w in words)
    rules = sorted(
        (s.rect for s in shapes if s.is_line and s.rect.width > 8 * h), key=lambda r: r.y0
    )
    families: list[list[Rect]] = []
    for rule in rules:
        for family in families:
            if abs(rule.x0 - family[0].x0) < 4 and abs(rule.x1 - family[0].x1) < 4:
                family.append(rule)
                break
        else:
            families.append([rule])

    tables = []
    for family in families:
        areas = [union(pair) for pair in zip(family, family[1:], strict=False)]
        held = [[w for w in words if a.contains(w.rect.cx, w.rect.cy)] for a in areas]
        tabular = [bool(h) and _is_tabular(h) for h in held]
        for n in range(len(areas) - 1):  # a heading row need not look like a table
            rows = _rows(held[n])
            if tabular[n + 1] and 0 < len(rows) <= 3 and not any(map(_is_caption, rows)):
                tabular[n] = True
        current: Rect | None = None
        for area, content, is_table in zip(areas, held, tabular, strict=True):
            if is_table:
                current = union([current, area]) if current else area
            elif content and current:
                tables.append(current)
                current = None
        if current:
            tables.append(current)
    return tables


def _is_tabular(words: list[Word]) -> bool:
    rows = _split_columns(_rows(words))
    tabular = 0
    for lines in rows:
        cells = sum(
            b.rect.x0 - a.rect.x1 > 1.5 * a.height
            for line in lines
            for a, b in zip(line.words, line.words[1:], strict=False)
        )
        tabular += cells >= 1 or len(lines) >= 3
    return tabular >= 0.5 * len(rows)


def _framed_areas(
    words: list[Word], shapes: list[Shape], page_size: tuple[float, float]
) -> list[tuple[Rect, str]]:
    """Find frames and panels, and tell notes from tables and figures."""
    page_w, page_h = page_size
    line_h = median(w.height for w in words)
    usable = []
    for shape in shapes:
        r = shape.rect
        clipped = Rect(max(r.x0, 0), max(r.y0, 0), min(r.x1, page_w), min(r.y1, page_h))
        if clipped.width < 0 or clipped.height < 0 or clipped.area > 0.8 * page_w * page_h:
            continue
        if max(clipped.width, clipped.height) < line_h:
            continue
        usable.append(Shape(clipped, shape.is_line))
    usable = sorted(usable, key=lambda s: -s.rect.area)[:1500]

    notes: list[Rect] = []
    tables: list[Rect] = []
    figures: list[Rect] = []
    for group in _touching(usable):
        rect = union(s.rect for s in group)
        only_lines = all(s.is_line for s in group)
        if only_lines:
            across = sum(s.rect.width > s.rect.height for s in group)
            if across < 2 or len(group) - across < 2:
                continue  # underlines and column rules do not enclose anything
        if rect.width < 0.12 * page_w or rect.height < 1.6 * line_h:
            continue
        held = [w for w in words if rect.contains(w.rect.cx, w.rect.cy)]
        if not held:
            if rect.height > 4 * line_h:
                figures.append(rect)  # a picture; its labels may lie just outside
            continue
        panels = _panels(group, held)
        if len(panels) >= 3:  # many separate captions: a table grid or a diagram
            grid = all(any(p is not q and p.touches(q, 1.5) for q in panels) for p in panels)
            (tables if grid and _is_tabular(held) else figures).append(rect)
        elif _is_prose(held, rect):
            if len(held) >= 3 and len(held) <= 0.75 * len(words):
                notes.append(rect)
        elif len(group) >= 4 and _is_tabular(held):
            tables.append(rect)
        elif len(held) <= 6 and len(group) == 1:
            notes.append(rect)  # a small panel, such as a coloured heading
        else:
            figures.append(rect)

    # Diagrams are often drawn as several separate groups: gather the pieces.
    grown = True
    while grown:
        grown = False
        for n, figure in enumerate(figures):
            for pool in (notes, tables, figures):
                for other in pool:
                    if other is figure or not figure.touches(other, 2 * line_h):
                        continue
                    if pool is notes:
                        lines = _rows([w for w in words if other.contains(w.rect.cx, w.rect.cy)])
                        if len(lines) > 2 or x_overlap(figure, other) < 0.5 * other.width:
                            continue
                    figures[n] = union([figure, other])
                    pool.remove(other)
                    grown = True
                    break
                if grown:
                    break
            if grown:
                break
    body_h = _body_height(words)
    figures = [_absorb_labels(f, words, body_h) for f in figures]
    return (
        [(r, FIGURE) for r in figures] + [(r, TABLE) for r in tables] + [(r, NOTE) for r in notes]
    )


def _panels(group: list[Shape], words: list[Word]) -> list[Rect]:
    """The innermost drawn boxes that hold words, without duplicates."""
    found: list[tuple[Rect, set[int]]] = []
    for shape in sorted(group, key=lambda s: s.rect.area):
        if shape.is_line:
            continue
        r = shape.rect
        held = {n for n, w in enumerate(words) if r.contains(w.rect.cx, w.rect.cy)}
        if held and not any(held & other for _, other in found):
            found.append((r, held))
    return [rect for rect, _ in found]


def _body_height(words: list[Word]) -> float:
    """Text height that most of the characters on the page are set in."""
    sizes: Counter[float] = Counter()
    for word in words:
        sizes[round(word.height, 0)] += len(word.text)
    return sizes.most_common(1)[0][0]


def _is_prose(words: list[Word], frame: Rect) -> bool:
    """Prose fills its frame with sentences; diagrams and tables hold scattered labels."""
    rows = _rows(words)
    lines = [_Line(row) for row in rows]
    solid = 0
    for line in lines:
        gaps = [b.rect.x0 - a.rect.x1 for a, b in zip(line.words, line.words[1:], strict=False)]
        solid += max(gaps, default=0) < 1.5 * line.height
    if solid < 0.7 * len(lines):
        # Side-by-side columns inside a panel are still prose.
        return any(len(row) > 1 for row in _split_columns(rows)) and len(words) > 40
    widths = sorted(line.rect.width for line in lines)
    return len(words) / len(lines) >= 3.5 and widths[len(widths) * 2 // 3] > 0.5 * frame.width


def _absorb_labels(figure: Rect, words: list[Word], body_h: float) -> Rect:
    """Extend a figure over axis labels and similar small print right beside it."""
    for row in _rows(words):
        rect = union(w.rect for w in row)
        near = figure.touches(rect, 1.2 * body_h)
        small = median(w.height for w in row) < 0.88 * body_h
        opening = " ".join(w.text for w in row[:2])
        within = rect.x0 > figure.x0 - 3 * body_h and rect.x1 < figure.x1 + 3 * body_h
        if near and small and within and len(row) < 14 and not _CAPTION.match(opening):
            figure = union([figure, rect])
    return figure


def _touching(shapes: list[Shape], tol: float = 1.5) -> list[list[Shape]]:
    groups: list[tuple[Rect, list[Shape]]] = []
    for shape in shapes:
        rect, members = shape.rect, [shape]
        merged = True
        while merged:  # growing the group can make it reach another one
            merged = False
            rest = []
            for other_rect, other in groups:
                if rect.touches(other_rect, tol):
                    rect = union([rect, other_rect])
                    members = members + other
                    merged = True
                else:
                    rest.append((other_rect, other))
            groups = rest
        groups.append((rect, members))
    return [members for _, members in groups]


# --- text flow --------------------------------------------------------------------


def _flow(words: list[Word], boxes: list[Rect]) -> tuple[list[_Para], list[int]]:
    """Order ``words`` into paragraphs and say before which paragraph each box goes."""
    if not words:
        return [], [0] * len(boxes)
    words = _attach_drop_caps(words)
    lines = [line for row in _split_columns(_rows(words)) for line in row]
    blocks = _blocks(lines)
    spanning = {
        n
        for n, box in enumerate(boxes)
        if any(
            x_overlap(a.rect, box) > 5 and x_overlap(b.rect, box) > 5 and a.rect.x1 <= b.rect.x0
            for a in blocks
            for b in blocks
        )
    }
    ordered = _order(blocks, [boxes[n] for n in spanning])
    paras = _stitch([p for block in ordered for p in _paragraphs(block)])
    return paras, [_box_position(box, paras) for box in boxes]


def _attach_drop_caps(words: list[Word]) -> list[Word]:
    body = median(w.height for w in words)
    out = list(words)
    for cap in words:
        if len(cap.text) > 2 or not cap.text[0].isalpha() or cap.height < 1.8 * body:
            continue
        near = [
            w
            for w in out
            if w is not cap
            and w.height < 0.6 * cap.height
            and 0 <= w.rect.x0 - cap.rect.x1 + 0.5 * body < 1.6 * body
            and cap.rect.y0 - 0.5 * body <= w.rect.cy <= cap.rect.cy
        ]
        if near:
            target = min(near, key=lambda w: w.rect.y0)
            joined = Word(
                cap.text + target.text, [target.rect, cap.rect], target.baseline, False, cap.page
            )
            out[out.index(target)] = joined
            out.remove(cap)
    return out


def _rows(words: list[Word]) -> list[list[Word]]:
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: w.baseline):
        for row in reversed(rows[-4:]):
            if abs(word.baseline - row[0].baseline) < 0.3 * min(word.height, row[0].height):
                row.append(word)
                break
        else:
            rows.append([word])
    for row in rows:
        row.sort(key=lambda w: w.rect.x0)
    return rows


def _split_columns(rows: list[list[Word]]) -> list[list[_Line]]:
    """Cut rows at column gutters, but keep table and contents rows whole."""
    free = []  # the empty horizontal intervals of every row
    for row in rows:
        gaps, reach = [], float("-inf")
        for word in row:
            if word.rect.x0 > reach:
                gaps.append((reach, word.rect.x0))
            reach = max(reach, word.rect.x1)
        gaps.append((reach, float("inf")))
        free.append(gaps)

    out = []
    for n, row in enumerate(rows):
        height = median(w.height for w in row)
        pieces = [[row[0]]]
        reach = row[0].rect.x1
        for word in row[1:]:
            gap = (reach, word.rect.x0)
            wide = gap[1] - gap[0] > 0.8 * height
            if wide and _is_gutter(rows, free, n, gap, height):
                pieces.append([word])
            else:
                pieces[-1].append(word)
            reach = max(reach, word.rect.x1)
        out.append([_Line(piece) for piece in pieces])
    return out


def _is_gutter(rows, free, n: int, gap: tuple[float, float], height: float) -> bool:
    """A gutter runs down several rows and has real text, not table cells, beside it."""
    need = 0.7 * height
    left_chars, right_chars = [], []

    def measure(m: int, lo: float, hi: float) -> bool:
        gaps = free[m]
        before = [g[1] for g in gaps if g[1] <= lo and g[1] - g[0] > 0.8 * height]
        after = [g[0] for g in gaps if g[0] >= hi and g[1] - g[0] > 0.8 * height]
        start = max(before, default=float("-inf"))
        end = min(after, default=float("inf"))
        left = sum(len(w.text) for w in rows[m] if start <= w.rect.x0 and w.rect.x1 <= lo + 0.1)
        right = sum(len(w.text) for w in rows[m] if w.rect.x0 >= hi - 0.1 and w.rect.x1 <= end)
        if left and right:
            left_chars.append(left)
            right_chars.append(right)
        elif left + right >= 12:
            nonlocal one_sided  # one column goes on beside a box or below the other's end
            one_sided += 1
        return bool(left and right)

    one_sided = 0
    lo, hi = gap
    support = 1 if measure(n, lo, hi) else 0
    y = rows[n][0].baseline
    for step in (-1, 1):
        m = n + step
        while 0 <= m < len(rows) and abs(rows[m][0].baseline - y) < 12 * height:
            shared = [(max(lo, a), min(hi, b)) for a, b in free[m]]
            best = max(shared, key=lambda s: s[1] - s[0])
            if best[1] - best[0] < need:
                break
            lo, hi = best
            support += measure(m, lo, hi)
            m += step
    if not left_chars:
        return False
    text = min(sum(left_chars) / len(left_chars), sum(right_chars) / len(right_chars))
    return (support + one_sided // 2 >= 3 and text >= 12) or (
        support >= 2 and text >= 20 and hi - lo >= 1.2 * height
    )


def _blocks(lines: list[_Line]) -> list[_Block]:
    """Chain lines that sit directly under one another into blocks."""
    lines = sorted(lines, key=lambda line: line.rect.cy)
    below: dict[int, list[int]] = {n: [] for n in range(len(lines))}
    above: dict[int, list[int]] = {n: [] for n in range(len(lines))}
    for a, upper in enumerate(lines):
        reach = upper.rect.y1 + 1.3 * upper.height
        found: list[int] = []
        for b in range(a + 1, len(lines)):
            lower = lines[b]
            if lower.rect.cy > reach + 2 * upper.height:
                break
            if lower.rect.y0 > reach or lower.rect.cy - upper.rect.cy < 0.3 * upper.height:
                continue
            if x_overlap(upper.rect, lower.rect) <= 1:
                continue
            if any(x_overlap(lines[c].rect, lower.rect) > 1 for c in found):
                continue
            found.append(b)
        for b in found:
            below[a].append(b)
            above[b].append(a)

    chains: list[list[_Line]] = []
    owner: dict[int, list[_Line]] = {}
    for n, line in enumerate(lines):
        if len(above[n]) == 1:
            prev = above[n][0]
            ratio = line.height / lines[prev].height
            if below[prev] == [n] and 0.87 < ratio < 1.15:
                owner[n] = owner[prev]
                owner[n].append(line)
                continue
        owner[n] = [line]
        chains.append(owner[n])
    return [_Block(chain) for chain in chains]


def _order(blocks: list[_Block], separators: list[Rect]) -> list[_Block]:
    """Topological reading order, after T. Breuel's column rules.

    A block comes before another if it is above it in the same column, or if it is
    in a column further left and nothing spans both columns between them.
    Separators are full-width boxes: they divide the page but are placed later.
    """
    rects = [b.rect for b in blocks] + separators
    count = len(rects)

    def overlaps(a: Rect, b: Rect) -> bool:
        return x_overlap(a, b) > min(3.0, 0.2 * min(a.width, b.width))

    successors: list[set[int]] = [set() for _ in rects]
    pending = [0] * count
    for a in range(count):
        for b in range(count):
            if a == b:
                continue
            ra, rb = rects[a], rects[b]
            if overlaps(ra, rb):
                first = ra.cy < rb.cy
            elif ra.cx < rb.cx:
                low, high = sorted((ra.cy, rb.cy))
                first = not any(
                    low < rc.cy < high and overlaps(ra, rc) and overlaps(rb, rc)
                    for c, rc in enumerate(rects)
                    if c not in (a, b)
                )
            else:
                first = False
            if first and b not in successors[a]:
                successors[a].add(b)
                pending[b] += 1

    left = set(range(count))
    out = []
    while left:
        ready = [n for n in left if pending[n] <= 0] or list(left)
        n = min(ready, key=lambda k: (rects[k].y0, rects[k].x0))
        left.remove(n)
        for m in successors[n]:
            pending[m] -= 1
        if n < len(blocks):
            out.append(blocks[n])
    return out


def _paragraphs(block: _Block) -> list[_Para]:
    lines = block.lines
    steps = [b.rect.cy - a.rect.cy for a, b in zip(lines, lines[1:], strict=False)]
    usual = sorted(steps)[len(steps) // 3] if steps else 0
    paras = [_Para([lines[0]], block)]
    for n in range(1, len(lines)):
        prev, line = lines[n - 1], lines[n]
        h = line.height
        indented = line.rect.x0 - prev.rect.x0 > 0.8 * h and (
            n + 1 == len(lines) or line.rect.x0 - lines[n + 1].rect.x0 > 0.8 * h
        )
        ended = bool(_TERMINAL.search(prev.words[-1].text))
        short = prev.rect.x1 < line.rect.x1 - 0.2 * block.rect.width
        starts_new = (
            steps[n - 1] > 1.35 * usual
            or (indented and (ended or short))
            or (ended and short)
            or (_BULLET.match(line.words[0].text) and len(line.words) > 1 and (ended or short))
            or line.words[0].text[0] in "•◦▪‣●○■□"
        )
        if starts_new:
            paras.append(_Para([line], block))
        else:
            paras[-1].lines.append(line)
    return paras


def _stitch(paras: list[_Para]) -> list[_Para]:
    out: list[_Para] = []
    for para in paras:
        if out and _continues(out[-1], para):
            out[-1] = _Para(out[-1].lines + para.lines, para.block)
        else:
            out.append(para)
    return out


def _continues(prev: _Para, para: _Para) -> bool:
    """Does ``para`` carry on the sentence that ``prev`` left unfinished?"""
    if not 0.92 < para.first.height / prev.last.height < 1.09:
        return False
    tail, head = prev.last.words[-1].text, para.first.words[0].text
    if _TERMINAL.search(tail) or _BULLET.match(head) or _is_caption(prev.first.words):
        return False
    if head[0].islower():
        return True
    if sum(len(line.words) for line in prev.lines) < 8 or len(prev.lines) < 2:
        return False  # most likely a heading
    right = max(line.rect.x1 for line in prev.lines[-4:])
    return prev.last.rect.x1 > right - 2 * prev.last.height


def carries_on(first: Paragraph, second: Paragraph) -> bool:
    """Does the paragraph at the top of a page continue the one before the page break?"""

    def para(p: Paragraph) -> _Para:
        lines: list[list[Word]] = []
        for word in p.words:
            rect = word.rects[-1]
            if not lines or rect.x0 < lines[-1][-1].rect.x0:
                lines.append([])
            lines[-1].append(Word(word.text, [rect], rect.y1))
        built = [_Line(words) for words in lines]
        return _Para(built, _Block(built))

    return _continues(para(first), para(second))


def _box_position(box: Rect, paras: list[_Para]) -> int:
    """Index of the paragraph the box is read before (len(paras) means last)."""
    if not paras:
        return 0

    def distance(line: _Line) -> float:
        return max(0.0, -x_overlap(line.rect, box))

    placed = [(n, line) for n, para in enumerate(paras) for line in para.lines]
    nearest = min(distance(line) for _, line in placed)
    column = [(n, line) for n, line in placed if distance(line) <= nearest + 1]
    above = [(n, line) for n, line in column if line.rect.cy < box.y0 + 0.5 * line.height]
    if above:
        return max(above, key=lambda item: (item[1].rect.cy, item[0]))[0] + 1
    n, line = min(column, key=lambda item: (item[1].rect.cy, item[0]))
    return n if paras[n].first is line else n + 1


def _join_words(lines: list[_Line]) -> list[Word]:
    """Flatten lines, gluing words that were hyphenated at the end of a line."""
    out: list[Word] = []
    for line in lines:
        words = line.words
        if (
            out
            and len(out[-1].text) > 2
            and out[-1].text[-1] in "-‐"
            and words[0].text[0].islower()
        ):
            head = out[-1]
            if head.text[-2].isalpha():
                stem = head.text[:-1]
                # "state-of-the-" + "art" keeps its hyphen, "exam-" + "ple" loses it.
                glue = "-" if "-" in stem else ""
                out[-1] = Word(
                    stem + glue + words[0].text,
                    head.rects + words[0].rects,
                    head.baseline,
                    head.mono,
                    head.page,
                )
                words = words[1:]
        out.extend(words)
    return out


# --- running headers and footers --------------------------------------------------


def suggest_margins(
    pages: list[tuple[list[Word], tuple[float, float]]], zone: float = 0.15
) -> tuple[float, float]:
    """Guess the header and footer bands from text repeated across sample pages."""
    if len(pages) < 3:
        return 0.0, 0.0

    def rows_of(words, height, at_top):
        edge = [w for w in words if (w.rect.cy < zone * height) == at_top]
        if not at_top:
            edge = [w for w in edge if w.rect.cy > (1 - zone) * height]
        body = _body_height(words) if words else 0
        rows = []
        for row in _rows(edge):
            text = re.sub(r"\d+|\b[ivxlc]+\b", "#", " ".join(w.text for w in row).lower())
            rect = union(w.rect for w in row)
            if median(w.height for w in row) > 1.35 * body:
                text = f"{len(rows)} title {id(row)}"  # large type is a title, never a header
            rows.append((text, rect.y0 / height, rect.y1 / height))
        return rows if at_top else rows[::-1]

    result = []
    for at_top in (True, False):
        per_page = [rows_of(words, size[1], at_top) for words, size in pages]
        # A repeated row has the same text at about the same height.
        seen = Counter(key for rows in per_page for key in {(t, round(a * 50)) for t, a, _ in rows})
        needed = max(2, round(0.3 * len(pages)))
        edges, limits = [], []
        for rows in per_page:
            for text, y0, y1 in rows:
                spot = round(y0 * 50)
                if max(seen[(text, spot + d)] for d in (-1, 0, 1)) >= needed:
                    edges.append(y1 if at_top else 1 - y0)
                else:
                    limits.append(y0 if at_top else 1 - y1)
                    break  # the body starts here; nothing past it is a header
        if not edges:
            result.append(0.0)
            continue
        edge = max(edges)
        clear = [limit for limit in limits if limit > edge - 0.002]
        room = min(clear) - edge if clear else 0.02
        result.append(round(edge + min(0.01, max(0.0, room / 2)), 4))
    return result[0], result[1]
