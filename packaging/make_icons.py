"""Draws the app icon in every format from packaging/icon.svg.

Run it after changing the drawing: python packaging/make_icons.py
Needs PySide6 and Pillow. The Android icon has the same shapes in
android/app/src/main/res/drawable/ic_foreground.xml.
"""

import io
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).parent


def draw(size: int, margin: float) -> Image.Image:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    edge = size * margin
    QSvgRenderer(str(HERE / "icon.svg")).render(
        painter, QRectF(edge, edge, size - 2 * edge, size - 2 * edge)
    )
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA")


app = QGuiApplication([])
sizes = [16, 24, 32, 48, 64, 128, 256]
pictures = [draw(size, 0.02) for size in sizes]
pictures[-1].save(HERE / "icon.ico", sizes=[(s, s) for s in sizes], append_images=pictures[:-1])
# macOS icons leave a border, so that they match the others in the Dock.
draw(1024, 0.098).save(HERE / "icon.icns")
draw(256, 0.02).save(HERE.parent / "src/read_aloud/ui/assets/icon.png", optimize=True)
