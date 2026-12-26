"""Shows one page, highlights the spoken word and lets people point at things."""

from __future__ import annotations

import time

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea

from ..geometry import Rect, Region, Word
from .theme import LIGHT, Theme

_GAP = 18  # space around the page
_GRAB = 14  # how close a pointer must be to a guide line to move it
_MAX_MARGIN = 0.45
_HANDS_OFF = 4.0  # seconds to leave the page alone after the reader scrolls
WORD_COLOUR = QColor(255, 196, 0, 165)
SENTENCE_COLOUR = QColor(255, 224, 110, 75)


class PageView(QAbstractScrollArea):
    wordClicked = Signal(object)
    emptyClicked = Signal(float, float)
    marginsPreview = Signal(float, float)
    marginsChanged = Signal(float, float)
    pageTurn = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.theme: Theme = LIGHT
        self._render = None
        self._size = (595.0, 842.0)
        self._pixmap: QPixmap | None = None
        self._pixmap_key = None
        self._scale = 1.0
        self.zoom = 1.0
        self.words: list[Word] = []
        self.skipped: list[Region] = []
        self.marks: list[float] = []
        self.top = self.bottom = 0.0
        self.picking = False  # the next click places a guide line
        self._word: Word | None = None
        self._sentence: list[Word] = []
        self._hover: Word | None = None
        self._drag: str | None = None
        self._page = 0
        self._touch_start: QPointF | None = None
        self._touch_last = QPointF()
        self._touch_moved = False
        self._pinch: tuple[float, float] | None = None
        self._turn = 0
        self._fresh = True  # a page just shown is placed at once, without gliding
        self._hands_off_until = 0.0
        self._scroll = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._scroll.setDuration(320)
        self._scroll.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.viewport().setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.verticalScrollBar().sliderMoved.connect(self._reader_scrolled)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Page")

    # --- content ---

    def show_page(self, index: int, size: tuple[float, float], render) -> None:
        """``render(scale)`` returns (pixels, width, height, stride)."""
        changed = index != self._page or self._render is None
        self._page, self._size, self._render = index, size, render
        self._pixmap_key = None
        self._hover = None
        self._word, self._sentence = None, []
        self._layout()
        if changed:
            self._fresh = True
            self._hands_off_until = 0.0
            self._scroll.stop()
            self.verticalScrollBar().setValue(0)
        self.viewport().update()

    def set_text(self, words: list[Word], skipped: list[Region]) -> None:
        self.words, self.skipped, self._hover = words, skipped, None
        self.viewport().update()

    def set_margins(self, top: float, bottom: float) -> None:
        self.top, self.bottom = top, bottom
        self.viewport().update()

    def set_marks(self, heights: list[float]) -> None:
        self.marks = heights
        self.viewport().update()

    def set_picking(self, on: bool) -> None:
        self.picking = on
        self.viewport().setCursor(Qt.CursorShape.SplitVCursor if on else Qt.CursorShape.ArrowCursor)
        self.viewport().update()

    def highlight(self, word: Word | None, sentence: list[Word], follow: bool = True) -> None:
        had_word = self._word is not None
        self._word, self._sentence = word, sentence
        if had_word != (word is not None):
            self._set_ranges()
        if word and follow and word.page == self._page:
            self._follow(word)
        self.viewport().update()

    def _follow(self, word: Word, glide: bool = True) -> None:
        """Keep the spoken line in the middle, so the page moves and the eyes do not."""
        if time.monotonic() < self._hands_off_until:
            return  # the reader has scrolled away to look at something
        bar = self.verticalScrollBar()
        rect = self._to_view(word.rect)
        target = round(bar.value() + rect.center().y() - self.viewport().height() / 2)
        target = max(bar.minimum(), min(bar.maximum(), target))
        running = self._scroll.state() == QPropertyAnimation.State.Running
        heading = self._scroll.endValue() if running else bar.value()
        # Words on one line differ a little in height; that must not make the page tremble.
        if abs(target - heading) > 0.5 * rect.height():
            self._scroll.stop()
            if glide and not self._fresh:
                self._scroll.setStartValue(bar.value())
                self._scroll.setEndValue(target)
                self._scroll.start()
            else:
                bar.setValue(target)
        self._fresh = False
        side = self.horizontalScrollBar()
        if rect.left() < 0 or rect.right() > self.viewport().width():
            side.setValue(round(side.value() + rect.center().x() - self.viewport().width() / 2))

    # --- geometry ---

    def set_zoom(self, zoom: float) -> None:
        bar = self.verticalScrollBar()
        share = (bar.value() + self.viewport().height() / 2) / max(1, self._full_height())
        self.zoom = max(0.4, min(5.0, zoom))
        self._layout()
        bar.setValue(round(share * self._full_height() - self.viewport().height() / 2))
        self.viewport().update()

    def _full_height(self) -> float:
        return self._size[1] * self._scale + 2 * _GAP

    def _layout(self) -> None:
        width, height = self._size
        area = self.viewport().size()
        fit_width = max(40, area.width() - 2 * _GAP) / width
        fit_page = max(40, area.height() - 2 * _GAP) / height
        # Show the whole page if it is comfortable to read that way; otherwise fill the
        # width, but never so much that lines become tiring to follow.
        base = fit_page if 1.3 <= fit_page <= fit_width else min(fit_width, 1.75)
        self._scale = base * self.zoom
        self._set_ranges()
        self.verticalScrollBar().setPageStep(area.height())
        self.verticalScrollBar().setSingleStep(40)
        self.horizontalScrollBar().setPageStep(area.width())

    def _set_ranges(self) -> None:
        area = self.viewport().size()
        over = round(self._full_height() - area.height())
        # While a word is highlighted there is room to centre the first and last lines too.
        # A page that fits the window whole stays where it is.
        spare = area.height() // 2 if self._word and over > 0 else 0
        self.verticalScrollBar().setRange(-spare, max(0, over) + spare)
        wide = self._size[0] * self._scale + 2 * _GAP
        self.horizontalScrollBar().setRange(0, max(0, round(wide - area.width())))

    def _reader_scrolled(self, *_args) -> None:
        self._scroll.stop()
        self._hands_off_until = time.monotonic() + _HANDS_OFF

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._layout()
        if self._word and self._word.page == self._page:
            self._follow(self._word, glide=False)

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802
        self.viewport().update()

    def _origin(self) -> QPointF:
        area = self.viewport().size()
        width, height = self._size[0] * self._scale, self._size[1] * self._scale
        x = max(_GAP, (area.width() - width) / 2) - self.horizontalScrollBar().value()
        y = max(_GAP, (area.height() - height) / 2) - self.verticalScrollBar().value()
        return QPointF(x, y)

    def _to_view(self, r: Rect) -> QRectF:
        o, s = self._origin(), self._scale
        return QRectF(o.x() + r.x0 * s, o.y() + r.y0 * s, r.width * s, r.height * s)

    def _to_page(self, p: QPointF) -> tuple[float, float]:
        o = self._origin()
        return (p.x() - o.x()) / self._scale, (p.y() - o.y()) / self._scale

    def _page_rect(self) -> QRectF:
        return self._to_view(Rect(0, 0, *self._size))

    # --- painting ---

    def _page_pixmap(self) -> QPixmap | None:
        ratio = self.devicePixelRatioF()
        # Very large zooms are rendered at a bounded size and scaled up.
        scale = min(self._scale * ratio, 5000 / max(self._size))
        key = (self._page, round(scale, 3))
        if self._pixmap_key != key and self._render:
            data, width, height, stride = self._render(scale)
            image = QImage(data, width, height, stride, QImage.Format.Format_RGB32)
            self._pixmap = QPixmap.fromImage(image)
            self._pixmap_key = key
        return self._pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.viewport().rect(), QColor(self.theme.desk))
        if not self._render:
            return
        page = self._page_rect()
        painter.setPen(QPen(QColor(0, 0, 0, 45), 1))
        painter.drawRect(page.adjusted(-1, -1, 1, 1))
        pixmap = self._page_pixmap()
        if pixmap:
            painter.drawPixmap(page, pixmap, QRectF(pixmap.rect()))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        for region in self.skipped:
            painter.fillRect(self._to_view(region.rect).adjusted(-3, -2, 3, 2), QColor("#eceef1"))
        painter.setBrush(SENTENCE_COLOUR)
        for line in self._sentence_lines():
            painter.drawRoundedRect(self._to_view(line).adjusted(-2, -1, 2, 1), 3, 3)
        if self._word:
            painter.setBrush(WORD_COLOUR)
            for rect in self._word.rects:
                painter.drawRoundedRect(self._to_view(rect).adjusted(-2, -1, 2, 1), 4, 4)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self._hover and not self.picking:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(LIGHT.accent), 1.4))
            for rect in self._hover.rects:
                painter.drawRoundedRect(self._to_view(rect).adjusted(-2, -1, 2, 1), 4, 4)
        self._paint_guides(painter, page)
        self._paint_marks(painter, page)

    def _sentence_lines(self) -> list[Rect]:
        """Join the words of the sentence into one strip per line."""
        lines: list[Rect] = []
        for word in self._sentence:
            if word.page != self._page:
                continue
            for r in word.rects:
                last = lines[-1] if lines else None
                same = last and abs(last.cy - r.cy) < 0.5 * r.height
                if same and 0 <= r.x0 - last.x0 and r.x0 - last.x1 < 2 * r.height:
                    lines[-1] = Rect(last.x0, min(last.y0, r.y0), r.x1, max(last.y1, r.y1))
                else:
                    lines.append(r)
        return lines

    def _guide_y(self, which: str) -> float:
        page = self._page_rect()
        if which == "top":
            return page.top() + self.top * page.height()
        return page.bottom() - self.bottom * page.height()

    def _paint_guides(self, painter: QPainter, page: QRectF) -> None:
        colour = QColor(LIGHT.skip)
        shade = QColor(120, 128, 140, 60)
        for which, share in (("top", self.top), ("bottom", self.bottom)):
            y = self._guide_y(which)
            if share > 0:
                if which == "top":
                    band = QRectF(page.left(), page.top(), page.width(), y - page.top())
                else:
                    band = QRectF(page.left(), y, page.width(), page.bottom() - y)
                painter.fillRect(band, shade)
                painter.fillRect(band, QBrush(QColor(90, 98, 110, 50), Qt.BrushStyle.BDiagPattern))
            active = self._drag == which
            if share > 0 or self.picking or active:
                pen = QPen(colour, 2.4 if active else 1.6, Qt.PenStyle.CustomDashLine)
                pen.setDashPattern([1, 3])
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(page.left(), y), QPointF(page.right(), y))
            # A grip that can always be found, even when nothing is skipped yet.
            grip = self._grip(which)
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.setBrush(colour)
            painter.drawRoundedRect(grip, 7, 7)
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            for dy in (-2.5, 2.5):
                c = grip.center()
                painter.drawLine(QPointF(c.x() - 8, c.y() + dy), QPointF(c.x() + 8, c.y() + dy))
            if share > 0:
                font = painter.font()
                font.setPixelSize(12)
                painter.setFont(font)
                painter.setPen(colour)
                text = f"Skipped {share * 100:.0f}%"
                box = QRectF(grip.left() - 170, y - 20 if which == "top" else y + 3, 162, 17)
                align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                painter.drawText(box, align, text)

    def _grip(self, which: str) -> QRectF:
        page = self._page_rect()
        x = min(page.right(), self.viewport().width() - 6.0) - 46
        return QRectF(x, self._guide_y(which) - 7, 34, 14)

    def _paint_marks(self, painter: QPainter, page: QRectF) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(LIGHT.accent))
        for height in self.marks:
            y = page.top() + height * self._scale
            x = max(page.left(), 0.0)
            ribbon = [(0, -6), (16, -6), (11, 0), (16, 6), (0, 6)]
            painter.drawPolygon(QPolygonF([QPointF(x + dx, y + dy) for dx, dy in ribbon]))

    # --- pointing ---

    def _guide_at(self, p: QPointF, reach: float = _GRAB) -> str | None:
        for which, share in (("top", self.top), ("bottom", self.bottom)):
            if self._grip(which).adjusted(-10, -10, 10, 10).contains(p):
                return which
            if share > 0 and abs(p.y() - self._guide_y(which)) < reach / 2:
                return which
        return None

    def word_at(self, p: QPointF) -> Word | None:
        x, y = self._to_page(p)
        best, distance = None, 5.0
        for word in self.words:
            for r in word.rects:
                dx, dy = max(r.x0 - x, 0, x - r.x1), max(r.y0 - y, 0, y - r.y1)
                if dx + dy < distance:
                    best, distance = word, dx + dy
        return best

    def _move_guide(self, p: QPointF) -> None:
        share = self._to_page(p)[1] / self._size[1]
        share = min(_MAX_MARGIN, max(0.0, share if self._drag == "top" else 1 - share))
        share = round(share, 3) if share > 0.004 else 0.0
        if self._drag == "top":
            self.top = share
        else:
            self.bottom = share
        self.marginsPreview.emit(self.top, self.bottom)
        self.viewport().update()

    def _press(self, p: QPointF, reach: float = _GRAB) -> bool:
        if not self._render:
            return False
        if self.picking:
            self._drag = "top" if self._to_page(p)[1] < self._size[1] / 2 else "bottom"
            self._move_guide(p)
            return True
        self._drag = self._guide_at(p, reach)
        return self._drag is not None

    def _release(self) -> bool:
        if not self._drag:
            return False
        self._drag = None
        self.marginsChanged.emit(self.top, self.bottom)
        self.viewport().update()
        return True

    def _click(self, p: QPointF) -> None:
        self._hands_off_until = 0.0  # choosing a word means: follow from here
        word = self.word_at(p)
        if word:
            self.wordClicked.emit(word)
        elif self._page_rect().contains(p):
            self.emptyClicked.emit(*self._to_page(p))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._press(event.position()):
                self._click(event.position())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        p = event.position()
        if self._drag:
            self._move_guide(p)
            return
        hover = None if self.picking or self._guide_at(p) else self.word_at(p)
        if self.picking or self._guide_at(p):
            shape = Qt.CursorShape.SplitVCursor
        else:
            shape = Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(shape)
        if hover is not self._hover:
            self._hover = hover
            self.viewport().update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._release()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.viewport().update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom * (1.1 if event.angleDelta().y() > 0 else 1 / 1.1))
            return
        self._reader_scrolled()
        bar, step = self.verticalScrollBar(), event.angleDelta().y()
        at_edge = bar.value() == (bar.minimum() if step > 0 else bar.maximum())
        if step and at_edge and not event.pixelDelta().y():
            # A mouse wheel turns the page after a deliberate extra push at the edge.
            self._turn = self._turn + step if self._turn * step >= 0 else step
            if abs(self._turn) >= 360:
                self._turn = 0
                self.pageTurn.emit(-1 if step > 0 else 1)
            return
        self._turn = 0
        super().wheelEvent(event)

    def viewportEvent(self, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            if event.device().type() == event.device().DeviceType.TouchScreen:
                self._touch(kind, event.points())
                event.accept()
                return True
        elif kind == QEvent.Type.NativeGesture:
            if event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.set_zoom(self.zoom * (1 + event.value()))
                return True
        return super().viewportEvent(event)

    def _touch(self, kind, points) -> None:
        """One finger scrolls, taps or drags a guide; two fingers zoom."""
        if len(points) >= 2:
            span = (points[0].position() - points[1].position()).manhattanLength()
            if self._pinch is None:
                self._pinch = (max(span, 1.0), self.zoom)
            elif abs(span / self._pinch[0] * self._pinch[1] - self.zoom) > 0.02:
                self.set_zoom(self._pinch[1] * span / self._pinch[0])
            self._touch_moved = True
            return
        p = points[0].position()
        if kind == QEvent.Type.TouchBegin:
            self._scroll.stop()
            self._touch_start = self._touch_last = p
            self._touch_moved, self._pinch = False, None
            self._press(p, reach=3 * _GRAB)
        elif kind == QEvent.Type.TouchUpdate and self._touch_start is not None:
            if self._drag:
                self._move_guide(p)
            elif self._touch_moved or (p - self._touch_start).manhattanLength() > 10:
                self._touch_moved = True
                self._reader_scrolled()
                delta = p - self._touch_last
                for bar, d in (
                    (self.verticalScrollBar(), delta.y()),
                    (self.horizontalScrollBar(), delta.x()),
                ):
                    bar.setValue(round(bar.value() - d))
            self._touch_last = p
        elif kind == QEvent.Type.TouchEnd:
            if not self._release() and not self._touch_moved:
                self._click(p)
            self._touch_start = self._pinch = None
