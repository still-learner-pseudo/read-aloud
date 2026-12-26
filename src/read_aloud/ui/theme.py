"""Colours, style sheet and icons, for light and dark desktops."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

_ASSETS = (Path(__file__).parent / "assets").as_posix()


@dataclass(frozen=True)
class Theme:
    desk: str  # behind the page
    panel: str
    field: str
    line: str
    ink: str
    soft: str  # secondary text
    accent: str
    on_accent: str
    skip: str  # header and footer guides
    dark: bool


LIGHT = Theme("#dfe3e8", "#f8f9fb", "#ffffff", "#cfd5dd", "#1b2430", "#566273", "#2349a8",
              "#ffffff", "#b3372f", False)  # fmt: skip
DARK = Theme("#101317", "#1a1f26", "#232a33", "#36404c", "#e8ecf1", "#a3afbd", "#9db9ff",
             "#10182b", "#ff8d80", True)  # fmt: skip


def current() -> Theme:
    scheme = QGuiApplication.styleHints().colorScheme()
    return DARK if scheme == Qt.ColorScheme.Dark else LIGHT


def palette(t: Theme) -> QPalette:
    """For the parts a style sheet does not reach, such as check marks."""
    result = QPalette()
    role = QPalette.ColorRole
    for name, colour in (
        (role.Window, t.panel), (role.WindowText, t.ink), (role.Base, t.field),
        (role.Text, t.ink), (role.Button, t.field), (role.ButtonText, t.ink),
        (role.Highlight, t.accent), (role.HighlightedText, t.on_accent), (role.Link, t.accent),
        (role.PlaceholderText, t.soft),
    ):  # fmt: skip
        result.setColor(name, QColor(colour))
    return result


def style_sheet(t: Theme) -> str:
    return f"""
    QWidget {{ color: {t.ink}; font-size: 14px; }}
    QMainWindow, QDialog, QMessageBox {{ background: {t.panel}; }}
    #bar, #panel, #panelBody, #transport, #empty {{ background: {t.panel}; }}
    #bar {{ border-bottom: 1px solid {t.line}; }}
    #transport {{ border-top: 1px solid {t.line}; }}
    #panel {{ border: 0; }}
    #title {{ font-weight: 600; }}
    #heading {{ font-weight: 600; font-size: 15px; margin-top: 10px; }}
    #hint {{ color: {t.soft}; font-size: 13px; }}
    #welcome {{ font-size: 26px; font-weight: 600; }}
    #speed {{ font-weight: 600; font-size: 15px; }}
    #notice {{ background: {t.ink}; color: {t.panel}; border-radius: 8px; padding: 9px 14px; }}
    QToolTip {{ background: {t.ink}; color: {t.panel}; border: 0; padding: 5px; }}
    QPushButton, QToolButton {{
        background: {t.field}; border: 1px solid {t.line}; border-radius: 8px;
        padding: 7px 13px; min-height: 20px;
    }}
    QToolButton {{ padding: 7px; }}
    QPushButton:hover, QToolButton:hover {{ border-color: {t.soft}; }}
    QPushButton:focus, QToolButton:focus, QCheckBox:focus {{ border: 2px solid {t.accent}; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {t.soft}; background: {t.panel}; }}
    QPushButton:checked, QToolButton:checked {{ border: 2px solid {t.accent}; }}
    QPushButton#primary, QToolButton#primary {{
        background: {t.accent}; color: {t.on_accent}; border: 1px solid {t.accent};
        font-weight: 600;
    }}
    QToolButton#primary {{ border-radius: 23px; padding: 0; min-width: 46px; min-height: 46px; }}
    QPushButton#primary:disabled, QToolButton#primary:disabled {{
        background: {t.line}; border-color: {t.line}; color: {t.soft};
    }}
    QToolButton#quiet {{ background: transparent; border-color: transparent; }}
    QToolButton#quiet:hover {{ background: {t.field}; border-color: {t.line}; }}
    QToolButton::menu-indicator {{ image: none; }}
    QSpinBox, QDoubleSpinBox, QComboBox, QLineEdit {{
        background: {t.field}; border: 1px solid {t.line}; border-radius: 8px;
        padding: 5px 8px; min-height: 22px;
        selection-background-color: {t.accent}; selection-color: {t.on_accent};
    }}
    QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QLineEdit:focus {{
        border: 2px solid {t.accent}; padding: 4px 7px;
    }}
    QComboBox QAbstractItemView, QMenu {{
        background: {t.field}; border: 1px solid {t.line};
        selection-background-color: {t.accent}; selection-color: {t.on_accent};
    }}
    QMenu::item {{ padding: 7px 18px; }}
    QMenu::item:selected {{ background: {t.accent}; color: {t.on_accent}; }}
    QListWidget, QScrollArea#voices {{
        background: {t.field}; border: 1px solid {t.line}; border-radius: 8px;
    }}
    #voiceRows {{ background: {t.field}; }}
    #voiceRow {{ border-bottom: 1px solid {t.line}; }}
    QListWidget::item {{ padding: 7px; }}
    QListWidget::item:selected {{ background: {t.accent}; color: {t.on_accent}; }}
    QCheckBox {{ spacing: 9px; padding: 4px; border: 2px solid transparent; border-radius: 6px; }}
    QCheckBox::indicator {{
        width: 16px; height: 16px; border: 1px solid {t.soft}; border-radius: 4px;
        background: {t.field};
    }}
    QCheckBox::indicator:checked {{
        background: {t.accent}; border-color: {t.accent};
        image: url({_ASSETS}/check-{"dark" if t.dark else "light"}.svg);
    }}
    QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {t.line}; }}
    QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        background: {t.accent}; width: 18px; height: 18px; margin: -7px 0; border-radius: 9px;
    }}
    QSlider::handle:horizontal:focus {{ background: {t.ink}; }}
    QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button,
    QDoubleSpinBox::down-button {{ border: 0; background: transparent; width: 22px; }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({_ASSETS}/up.svg); width: 11px; }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QComboBox::down-arrow {{
        image: url({_ASSETS}/down.svg); width: 11px;
    }}
    QComboBox::drop-down {{ border: 0; width: 26px; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
    QScrollBar::handle {{ background: {t.soft}; border-radius: 3px; margin: 3px; }}
    QScrollBar::handle:vertical {{ min-height: 36px; }}
    QScrollBar::handle:horizontal {{ min-width: 36px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    PageView {{ background: {t.desk}; }}
    QProgressBar {{
        background: {t.line}; border: 0; border-radius: 4px; height: 8px; text-align: center;
    }}
    QProgressBar::chunk {{ background: {t.accent}; border-radius: 4px; }}
    """


_STROKE = {
    "open": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
    "prev": "M15 5l-7 7 7 7",
    "next": "M9 5l7 7-7 7",
    "bookmark": "M7 4h10a1 1 0 0 1 1 1v15l-6-4.5L6 20V5a1 1 0 0 1 1-1z",
    "panel": "M4 6h10M18 6h2M4 12h2M10 12h10M4 18h8M16 18h4M14 4v4M8 10v4M14 16v4",
    "minus": "M5 12h14",
    "plus": "M5 12h14M12 5v14",
    "close": "M6 6l12 12M18 6L6 18",
    "back": "M18 6v12l-9-6zM6 6v12",
    "forward": "M6 6v12l9-6zM18 6v12",
    "sound": "M4 10v4h3l5 4V6l-5 4zM16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11",
}
_FILL = {
    "play": "M8 5.5v13a.8.8 0 0 0 1.2.7l10.3-6.5a.8.8 0 0 0 0-1.4L9.2 4.8A.8.8 0 0 0 8 5.5z",
    "pause": "M7 5h3.4v14H7zM13.6 5H17v14h-3.4z",
}


def icon(name: str, colour: str, size: int = 22) -> QIcon:
    if name in _FILL:
        shape = f'<path fill="{colour}" d="{_FILL[name]}"/>'
    else:
        shape = (
            f'<path fill="none" stroke="{colour}" stroke-width="1.9" stroke-linecap="round" '
            f'stroke-linejoin="round" d="{_STROKE[name]}"/>'
        )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{shape}</svg>'
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for ratio in (1, 2, 3):
        pixmap = QPixmap(QSize(size, size) * ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        result.addPixmap(pixmap)
    return result
