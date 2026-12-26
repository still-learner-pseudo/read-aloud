"""Opens every supported file type as a PDF.

Anything that is not a PDF is typeset into one, so the viewer, the layout engine and
the word highlighting work the same way for all formats.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import QMarginsF, QSizeF, Qt, QUrl
from PySide6.QtGui import (
    QFont,
    QImage,
    QPageLayout,
    QPageSize,
    QPdfWriter,
    QTextDocument,
    QTextOption,
)

from .convert import CONVERTIBLE, PAGE_MARGIN, mark_visible_area, to_html
from .pdf import DocumentError

OFFICE_TYPES = {".doc", ".ppt", ".pptx", ".odp", ".pages", ".wpd"}  # need LibreOffice
SUPPORTED = sorted({".pdf"} | CONVERTIBLE | OFFICE_TYPES)
_CONVERTER_VERSION = "3"


def file_filter() -> str:
    patterns = " ".join(f"*{s}" for s in SUPPORTED)
    return f"Documents ({patterns});;All files (*)"


def as_pdf(path: Path, cache_dir: Path) -> Path:
    """Return a PDF for ``path``, converting it if needed. Conversions are cached."""
    path = Path(path)
    if not path.is_file():
        raise DocumentError(f"“{path.name}” was not found.")
    suffix = path.suffix.lower()
    if suffix == ".pdf" or _starts_with_pdf_mark(path):
        return path
    if suffix not in SUPPORTED:
        raise DocumentError(f"Files of type “{suffix or 'unknown'}” are not supported.")

    stat = path.stat()
    key = f"{_CONVERTER_VERSION}|{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    target = cache_dir / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".pdf")
    if target.exists():
        return target
    cache_dir.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    try:
        if suffix in OFFICE_TYPES:
            _convert_with_office(path, partial)
        else:
            _typeset(_load(path), partial)
        os.replace(partial, target)
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(f"“{path.name}” could not be read. It may be damaged.") from exc
    finally:
        partial.unlink(missing_ok=True)
    return target


def _starts_with_pdf_mark(path: Path) -> bool:
    with path.open("rb") as file:
        return file.read(5) == b"%PDF-"


class _Document(QTextDocument):
    """A text document that only ever loads pictures packed inside the file."""

    def __init__(self) -> None:
        super().__init__()
        self.pictures: dict[str, bytes] = {}

    def loadResource(self, kind, url: QUrl):  # noqa: N802 (Qt name)
        name = url.toString()
        if name.startswith("data:"):
            return super().loadResource(kind, url)
        data = self.pictures.get(unquote(name))
        if data and kind == QTextDocument.ResourceType.ImageResource.value:
            image = QImage.fromData(data)
            if image.width() > 640:
                image = image.scaledToWidth(640, Qt.TransformationMode.SmoothTransformation)
            return image
        return None


def _load(path: Path) -> _Document:
    markup, pictures = to_html(path)
    doc = _Document()
    doc.pictures = pictures
    doc.setDefaultFont(QFont("Georgia" if os.name == "nt" else "Times New Roman", 12))
    doc.setDefaultStyleSheet(
        "p { margin-bottom: 9px; line-height: 130%; } h1, h2, h3 { margin-top: 16px; }"
        "td, th { padding: 4px; }"
    )
    doc.setHtml(markup)
    return doc


def _typeset(doc: QTextDocument, target: Path) -> None:
    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QSizeF(170, 240), QPageSize.Unit.Millimeter))
    writer.setPageMargins(QMarginsF(*[PAGE_MARGIN] * 4), QPageLayout.Unit.Point)
    writer.setResolution(96)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(option)
    doc.documentLayout().setPaintDevice(writer)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(writer.width(), writer.height()))
    doc.print_(writer)
    mark_visible_area(target)


def _convert_with_office(path: Path, target: Path) -> None:
    office = shutil.which("soffice") or shutil.which("libreoffice")
    for place in (
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
    ):
        office = office or (place if os.path.exists(place) else None)
    if not office:
        raise DocumentError(
            f"“{path.suffix}” files need LibreOffice, which is free. Install it, or save the "
            "document as PDF or DOCX first."
        )
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(
            [office, "--headless", "--convert-to", "pdf", "--outdir", folder, str(path)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        made = list(Path(folder).glob("*.pdf"))
        if not made:
            raise DocumentError(f"LibreOffice could not convert “{path.name}”.")
        shutil.move(made[0], target)
