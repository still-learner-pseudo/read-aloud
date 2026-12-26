"""Program start-up."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QStandardPaths, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import __version__


class Application(QApplication):
    """Also opens documents that macOS hands over from Finder."""

    window = None

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.FileOpen and self.window:
            self.window.open_file(Path(event.file()))
            return True
        return super().event(event)


def set_icon(app: QApplication) -> None:
    if sys.platform == "win32":
        # Without a name of its own, the taskbar would show the icon of Python.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("read-aloud.read-aloud")
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "ui" / "assets" / "icon.png")))


def check() -> int:
    """Try every bundled part once, to prove that a packaged program is complete."""
    import tempfile

    import onnx  # noqa: F401

    from .book import Book
    from .formats import as_pdf
    from .speech.engines import _phonemizer
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Read Aloud check")
    set_icon(app)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        source = Path(folder, "check.txt")
        source.write_text("The quick brown fox jumps over the lazy dog.", "utf-8")
        book = Book(as_pdf(source, Path(folder)))
        ok = book.utterances(0)[0].text.startswith("The quick") and _phonemizer("en")("fox")
        book.close()
        ok = ok and not app.windowIcon().pixmap(64, 64).isNull()
        window = MainWindow(Path(folder))
        ok = ok and window.open_file(source)
        window.close()
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="read-aloud", description="Read documents out loud, highlighting every word."
    )
    parser.add_argument("file", nargs="?", type=Path, help="document to open")
    parser.add_argument("--version", action="version", version=f"Read Aloud {__version__}")
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if options.check:
        return check()

    app = Application(sys.argv[:1])
    app.setApplicationName("Read Aloud")
    app.setOrganizationName("read-aloud")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    set_icon(app)

    from .ui.main_window import MainWindow

    where = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    window = app.window = MainWindow(Path(where))
    window.show()
    if options.file:
        QTimer.singleShot(0, lambda: window.open_file(options.file))
    return app.exec()
