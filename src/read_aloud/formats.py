"""Opens every supported file type as a PDF.

Anything that is not a PDF is typeset into one, so the viewer, the layout engine and
the word highlighting work the same way for all formats.
"""

from __future__ import annotations

import hashlib
import html
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pypdfium2 as pdfium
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

from .pdf import DocumentError

TEXT_TYPES = {".txt", ".text", ".log"}
MARKDOWN_TYPES = {".md", ".markdown"}
HTML_TYPES = {".html", ".htm", ".xhtml"}
OFFICE_TYPES = {".doc", ".ppt", ".pptx", ".odp", ".pages", ".wpd"}  # need LibreOffice
SUPPORTED = sorted(
    {".pdf", ".docx", ".epub", ".odt", ".rtf"}
    | TEXT_TYPES
    | MARKDOWN_TYPES
    | HTML_TYPES
    | OFFICE_TYPES
)
_CONVERTER_VERSION = "2"
_MARGIN = 56  # points
_MAX_PART = 64 * 1024 * 1024  # refuse absurdly large members of zipped formats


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
            _typeset(_load(path, suffix), partial)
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


def _load(path: Path, suffix: str) -> _Document:
    doc = _Document()
    doc.setDefaultFont(QFont("Georgia" if os.name == "nt" else "Times New Roman", 12))
    doc.setDefaultStyleSheet(
        "p { margin-bottom: 9px; line-height: 130%; } h1, h2, h3 { margin-top: 16px; }"
        "td, th { padding: 4px; }"
    )
    if suffix in TEXT_TYPES:
        doc.setHtml(_text_to_html(_decode(path.read_bytes())))
    elif suffix in MARKDOWN_TYPES:
        doc.setMarkdown(_decode(path.read_bytes()))
    elif suffix in HTML_TYPES:
        doc.setHtml(_clean_html(_decode(path.read_bytes())))
    elif suffix == ".docx":
        import mammoth

        with path.open("rb") as file:
            doc.setHtml(mammoth.convert_to_html(file).value)
    elif suffix == ".rtf":
        from striprtf.striprtf import rtf_to_text

        doc.setHtml(_text_to_html(rtf_to_text(_decode(path.read_bytes()), errors="ignore")))
    elif suffix == ".odt":
        doc.setHtml(_odt_to_html(path))
    elif suffix == ".epub":
        markup, doc.pictures = _epub_to_html(path)
        doc.setHtml(markup)
    if not doc.toPlainText().strip():
        raise DocumentError(f"“{path.name}” has no text to read.")
    return doc


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _text_to_html(text: str) -> str:
    """Rebuild paragraphs: join hard-wrapped lines, keep deliberate line breaks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    lines = [line for line in text.split("\n") if line.strip()]
    lengths = sorted(len(line) for line in lines)
    typical = lengths[len(lengths) * 3 // 4] if lengths else 0
    wrapped = 40 <= typical <= 100 and "\n\n" in text
    out = []
    for block in re.split(r"\n\s*\n", text):
        rows = [row.strip() for row in block.split("\n") if row.strip()]
        if not rows:
            continue
        joined = html.escape(rows[0])
        for previous, row in zip(rows, rows[1:], strict=False):
            flows = wrapped and len(previous) > 0.7 * typical
            joined += (" " if flows else "<br/>") + html.escape(row)
        out.append(f"<p>{joined}</p>")
    return "".join(out)


def _clean_html(markup: str) -> str:
    return re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1\s*>", "", markup)


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > _MAX_PART:
        raise DocumentError("This file has parts that are too large to open safely.")
    return archive.read(info)


def _odt_to_html(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(_read_member(archive, "content.xml"))
    ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"

    def inline(node) -> str:
        out = html.escape(node.text or "")
        for child in node:
            if child.tag == ns + "s":
                out += " " * int(child.get(ns + "c", "1"))
            elif child.tag in (ns + "tab", ns + "line-break"):
                out += " " if child.tag == ns + "tab" else "<br/>"
            elif child.tag != ns + "note":
                out += inline(child)
            out += html.escape(child.tail or "")
        return out

    parts = []
    for node in root.iter():
        if node.tag == ns + "h":
            level = min(6, int(node.get(ns + "outline-level", "1")))
            parts.append(f"<h{level}>{inline(node)}</h{level}>")
        elif node.tag == ns + "p":
            parts.append(f"<p>{inline(node)}</p>")
    return "".join(parts)


def _epub_to_html(path: Path) -> tuple[str, dict[str, bytes]]:
    def local(node) -> str:
        return node.tag.rsplit("}", 1)[-1]

    with zipfile.ZipFile(path) as archive:
        container = ET.fromstring(_read_member(archive, "META-INF/container.xml"))
        package = next(n.get("full-path") for n in container.iter() if local(n) == "rootfile")
        root = ET.fromstring(_read_member(archive, package))
        base = posixpath.dirname(package)
        items, spine = {}, []
        for node in root.iter():
            if local(node) == "item":
                items[node.get("id")] = node
            elif local(node) == "itemref" and node.get("linear") != "no":
                spine.append(node.get("idref"))
        names = set(archive.namelist())
        chapters, pictures = [], {}
        for ref in spine:
            item = items.get(ref)
            if item is None or "nav" in (item.get("properties") or "").split():
                continue
            name = posixpath.normpath(posixpath.join(base, unquote(item.get("href"))))
            if name not in names:
                continue
            markup = _clean_html(_decode(_read_member(archive, name)))
            body = re.search(r"(?is)<body[^>]*>(.*)</body>", markup)
            markup = body.group(1) if body else markup
            folder = posixpath.dirname(name)

            def link(match, folder=folder):
                target = posixpath.normpath(posixpath.join(folder, unquote(match.group(2))))
                if target in names and target not in pictures:
                    pictures[target] = _read_member(archive, target)
                return f"{match.group(1)}{html.escape(target)}{match.group(3)}"

            markup = re.sub(r"""(?i)(<img\b[^>]*?\bsrc=["'])([^"']+)(["'])""", link, markup)
            style = ' style="page-break-before: always"' if chapters else ""
            chapters.append(f"<p{style}></p>{markup}")
    return "".join(chapters), pictures


def _typeset(doc: QTextDocument, target: Path) -> None:
    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QSizeF(170, 240), QPageSize.Unit.Millimeter))
    writer.setPageMargins(QMarginsF(*[_MARGIN] * 4), QPageLayout.Unit.Point)
    writer.setResolution(96)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(option)
    doc.documentLayout().setPaintDevice(writer)
    doc.setDocumentMargin(0)
    doc.setPageSize(QSizeF(writer.width(), writer.height()))
    doc.print_(writer)
    _mark_visible_area(target)


def _mark_visible_area(target: Path) -> None:
    """Qt repeats clipped, invisible lines at page breaks. A trim box tells them apart."""
    pdf = pdfium.PdfDocument(target.read_bytes())
    for page in pdf:
        width, height = page.get_size()
        page.set_trimbox(_MARGIN, _MARGIN, width - _MARGIN, height - _MARGIN)
    pdf.save(str(target))
    pdf.close()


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
