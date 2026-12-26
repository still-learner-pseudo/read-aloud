import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # Qt finds no fonts by itself when it runs without a screen
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest
from PySide6.QtCore import QMarginsF, QRectF, QSettings, QSizeF
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication

from read_aloud.geometry import Rect, Word

PAGE = (600.0, 800.0)


@pytest.fixture(scope="session", autouse=True)
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setStyle("Fusion")
    yield instance


def typeset(text, x, y, width, size=10.0, leading=1.3, mono=False):
    """Lay out text as words in a column, the way a PDF would report them."""
    words, cx, cy, step = [], x, y, 0.5 * size
    for line in text.split("\n"):
        for token in line.split():
            w = len(token) * step
            if cx > x and cx + w > x + width:
                cx, cy = x, cy + size * leading
            words.append(Word(token, [Rect(cx, cy, cx + w, cy + size)], cy + 0.8 * size, mono))
            cx += w + step
        cx, cy = x, cy + size * leading
    return words


def bottom(words):
    return max(w.rect.y1 for w in words)


@pytest.fixture
def make_pdf(tmp_path):
    """Draw a real PDF. Each page is a list of ("text", x, y, w, size, str[, family]) or
    ("rect", x, y, w, h, colour) items."""

    def make(pages, name="test.pdf"):
        path = tmp_path / name
        writer = QPdfWriter(str(path))
        writer.setResolution(72)
        writer.setPageSize(QPageSize(QSizeF(*PAGE), QPageSize.Unit.Point))
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        painter = QPainter(writer)
        for n, items in enumerate(pages):
            if n:
                writer.newPage()
            for kind, x, y, w, h, value, *rest in items:
                if kind == "rect":
                    painter.fillRect(QRectF(x, y, w, h), QColor(value))
                    continue
                font = QFont(rest[0] if rest else "Helvetica")
                font.setPixelSize(int(h))
                painter.setFont(font)
                metrics = QFontMetricsF(font)
                cx, cy = x, y + h
                for line in value.split("\n"):
                    for token in line.split():
                        width = metrics.horizontalAdvance(token)
                        if cx > x and cx + width > x + w:
                            cx, cy = x, cy + 1.35 * h
                        painter.drawText(int(cx), int(cy), token)
                        cx = int(cx) + width + metrics.horizontalAdvance(" ")
                    cx, cy = x, cy + 1.35 * h
        painter.end()
        return path

    return make


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
