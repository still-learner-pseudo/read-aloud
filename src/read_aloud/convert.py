"""Turns text formats into simple HTML. Used on every system, so it needs no Qt."""

from __future__ import annotations

import html
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pypdfium2 as pdfium

from .pdf import DocumentError

TEXT_TYPES = {".txt", ".text", ".log"}
MARKDOWN_TYPES = {".md", ".markdown"}
HTML_TYPES = {".html", ".htm", ".xhtml"}
CONVERTIBLE = {".docx", ".epub", ".odt", ".rtf"} | TEXT_TYPES | MARKDOWN_TYPES | HTML_TYPES
PAGE_MARGIN = 56  # points
_MAX_PART = 64 * 1024 * 1024  # refuse absurdly large members of zipped formats


def to_html(path: Path) -> tuple[str, dict[str, bytes]]:
    """Return the document as HTML, and the pictures that it refers to by name."""
    suffix = path.suffix.lower()
    pictures: dict[str, bytes] = {}
    if suffix in TEXT_TYPES:
        markup = _text_to_html(_decode(path.read_bytes()))
    elif suffix in MARKDOWN_TYPES:
        import markdown

        text = _decode(path.read_bytes())
        markup = _clean_html(markdown.markdown(text, extensions=["tables", "fenced_code"]))
    elif suffix in HTML_TYPES:
        markup = _clean_html(_decode(path.read_bytes()))
    elif suffix == ".docx":
        import mammoth

        with path.open("rb") as file:
            markup = mammoth.convert_to_html(file).value
    elif suffix == ".rtf":
        from striprtf.striprtf import rtf_to_text

        markup = _text_to_html(rtf_to_text(_decode(path.read_bytes()), errors="ignore"))
    elif suffix == ".odt":
        markup = _odt_to_html(path)
    elif suffix == ".epub":
        markup, pictures = _epub_to_html(path)
    else:
        raise DocumentError(f"Files of type “{suffix or 'unknown'}” are not supported.")
    if not html.unescape(re.sub(r"<[^>]*>", " ", markup)).strip():
        raise DocumentError(f"“{path.name}” has no text to read.")
    return markup, pictures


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


def mark_visible_area(target: Path) -> None:
    """Typesetting repeats clipped, invisible lines at page breaks.

    A trim box tells them apart from the real ones.
    """
    pdf = pdfium.PdfDocument(target.read_bytes())
    for page in pdf:
        width, height = page.get_size()
        page.set_trimbox(PAGE_MARGIN, PAGE_MARGIN, width - PAGE_MARGIN, height - PAGE_MARGIN)
    pdf.save(str(target))
    pdf.close()
