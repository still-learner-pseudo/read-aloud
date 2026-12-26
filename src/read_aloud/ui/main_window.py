"""The main window: ties the document, the player and the controls together."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QBoxLayout,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..book import DEFAULT_SKIP, Book, ReadingOptions
from ..formats import as_pdf, file_filter
from ..geometry import CODE, CONTENTS, FIGURE, NOTE, REFERENCES, TABLE, Word
from ..library import Library
from ..pdf import DocumentError, PasswordRequired
from ..player import LOADING, PAUSED, PLAYING, STOPPED, Player
from ..speech.engines import PiperEngine, SpeechError, system_engine, system_voices
from ..speech.voices import VoiceStore
from . import theme as themes
from .page_view import PageView
from .voice_dialog import VoiceDialog

_SKIP_CHOICES = [
    (FIGURE, "Text inside figures"),
    (TABLE, "Tables"),
    (CODE, "Program code"),
    (CONTENTS, "Contents lists"),
    (REFERENCES, "Bibliography"),
    (NOTE, "Boxes such as “Did you know?”"),
]
_COMMAND = "⌘" if sys.platform == "darwin" else "Ctrl+"


class MainWindow(QMainWindow):
    def __init__(
        self, data_dir: Path, settings: QSettings | None = None, player: Player | None = None
    ):
        super().__init__()
        self.setWindowTitle("Read Aloud")
        self.setAcceptDrops(True)
        self.setMinimumSize(360, 420)
        self.data_dir = Path(data_dir)
        self.settings = settings or QSettings()
        self.library = Library(self.data_dir / "library.json")
        self.store = VoiceStore(self.data_dir / "voices")
        self.player = player or Player(parent=self)
        self.system = system_voices()
        self.book: Book | None = None
        self.record: dict | None = None
        self.page = 0
        self.cursor: Word | None = None  # where reading is, or will go on from
        self._loading_controls = False
        self._shape = ""
        self._icons: list[tuple[QAbstractButton, str, str]] = []

        self._build()
        self._shortcuts()
        self.player.wordChanged.connect(self._on_word)
        self.player.stateChanged.connect(self._on_state)
        self.player.finished.connect(self._on_finished)
        self.player.failed.connect(self.notify)
        self._saver = QTimer(self, interval=4000)
        self._saver.timeout.connect(self._save_position)
        self._warmer = QTimer(self, interval=350, singleShot=True)
        self._warmer.timeout.connect(self._warm_up)
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._on_device_change)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.apply_theme)
        QApplication.instance().installEventFilter(self)

        self.apply_theme()
        self._set_speed(float(self.settings.value("speed", 1.0)))
        self._restore_voice()
        self._fit_to_screen()
        self._refresh()

    # --- building ---

    def _tool(self, name: str, tip: str, action, style: str = "") -> QToolButton:
        button = QToolButton(toolTip=tip)
        button.setAccessibleName(tip.split(" (")[0])
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if style:
            button.setObjectName(style)
        if action:
            button.clicked.connect(action)
        self._icons.append((button, name, style))
        return button

    def _build(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_bar())

        self.view = PageView()
        self.view.wordClicked.connect(self.read_from)
        self.view.emptyClicked.connect(self._on_empty_click)
        self.view.marginsPreview.connect(self._show_margins)
        self.view.marginsChanged.connect(self._on_guides_moved)
        self.view.pageTurn.connect(lambda step: self.go_to_page(self.page + step, by_user=True))
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_welcome())
        self.stack.addWidget(self.view)
        self.panel = self._build_panel()
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(0)
        self.body.addWidget(self.stack, 1)
        self.body.addWidget(self.panel)
        outer.addLayout(self.body, 1)
        outer.addWidget(self._build_transport())

        self.notice = QLabel("", self, objectName="notice", wordWrap=True)
        self.notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.notice.hide()
        self._notice_timer = QTimer(self, singleShot=True)
        self._notice_timer.timeout.connect(self.notice.hide)

    def _build_bar(self) -> QWidget:
        bar = QWidget(objectName="bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 12, 8)
        self.open_button = QPushButton("Open", clicked=self.choose_file)
        self.open_button.setToolTip(f"Open a document ({_COMMAND}O)")
        self.open_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._icons.append((self.open_button, "open", ""))
        self.title = QLabel("Read Aloud", objectName="title")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.bookmark_button = self._tool(
            "bookmark", f"Add a bookmark here ({_COMMAND}B)", self.add_bookmark, "quiet"
        )
        self.panel_button = self._tool("panel", "Show or hide options", None, "quiet")
        self.panel_button.setCheckable(True)
        self.panel_button.toggled.connect(self._on_panel_toggled)
        row.addWidget(self.open_button)
        row.addSpacing(8)
        row.addWidget(self.title, 1)
        row.addWidget(self.bookmark_button)
        row.addWidget(self.panel_button)
        return bar

    def _build_welcome(self) -> QWidget:
        page = QWidget(objectName="empty")
        column = QVBoxLayout(page)
        column.setContentsMargins(28, 28, 28, 28)
        column.setSpacing(14)
        column.addStretch(1)
        centre = Qt.AlignmentFlag.AlignHCenter
        welcome = QLabel("Open something to listen to", objectName="welcome", wordWrap=True)
        welcome.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(
            "Drop a file here, or choose one. PDF, Word, EPUB, text, Markdown, HTML, RTF and "
            "OpenDocument files work.",
            objectName="hint",
            wordWrap=True,
        )
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        choose = QPushButton("Choose a file", objectName="primary", clicked=self.choose_file)
        column.addWidget(welcome)
        column.addWidget(hint)
        column.addWidget(choose, 0, centre)
        self.recent_label = QLabel("Continue where you stopped", objectName="heading")
        self.recent = QListWidget()
        self.recent.setMaximumWidth(520)
        self.recent.setMinimumWidth(260)
        self.recent.setMaximumHeight(230)
        self.recent.itemActivated.connect(self._open_recent)
        self.recent.itemClicked.connect(self._open_recent)
        column.addWidget(self.recent_label, 0, centre)
        column.addWidget(self.recent, 0, centre)
        column.addStretch(1)
        return page

    def _build_panel(self) -> QScrollArea:
        area = QScrollArea(objectName="panel", widgetResizable=True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(objectName="panelBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(18, 8, 18, 18)
        column.setSpacing(8)

        def heading(text: str) -> None:
            column.addWidget(QLabel(text, objectName="heading"))

        def hint(text: str) -> QLabel:
            label = QLabel(text, objectName="hint", wordWrap=True)
            column.addWidget(label)
            return label

        heading("Voice")
        self.voice_button = QPushButton("Choose a voice…", clicked=self.choose_voice)
        self.voice_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._icons.append((self.voice_button, "sound", ""))
        column.addWidget(self.voice_button)

        heading("Pages to read")
        row = QHBoxLayout()
        self.first = QSpinBox(minimum=1, keyboardTracking=False)
        self.last = QSpinBox(minimum=1, keyboardTracking=False)
        for text, box, name in (("From", self.first, "First page"), ("to", self.last, "Last page")):
            box.setAccessibleName(name)
            box.valueChanged.connect(self._on_range)
            row.addWidget(QLabel(text))
            row.addWidget(box, 1)
        column.addLayout(row)
        row = QHBoxLayout()
        self.read_range = QPushButton("Read these pages", clicked=self.play_range)
        self.all_pages = QPushButton("All pages", clicked=self._select_all_pages)
        for button in (self.read_range, self.all_pages):
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            row.addWidget(button)
        column.addLayout(row)

        heading("Skip headers and footers")
        hint("Drag the dotted lines on the page, or type how much to leave out.")
        row = QHBoxLayout()
        self.top = QDoubleSpinBox(maximum=45, decimals=1, suffix=" %", keyboardTracking=False)
        self.bottom = QDoubleSpinBox(maximum=45, decimals=1, suffix=" %", keyboardTracking=False)
        for text, box in (("Top", self.top), ("Bottom", self.bottom)):
            box.setAccessibleName(f"Part of the page to skip at the {text.lower()}")
            box.valueChanged.connect(self._on_margin_boxes)
            row.addWidget(QLabel(text))
            row.addWidget(box, 1)
        column.addLayout(row)
        row = QHBoxLayout()
        self.pick = QPushButton("Mark on page", checkable=True)
        self.pick.setToolTip("Then click or tap where the header ends or the footer begins")
        self.pick.toggled.connect(self._on_pick)
        self.detect = QPushButton("Find for me", clicked=self._detect_margins)
        for button in (self.pick, self.detect):
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            row.addWidget(button)
        column.addLayout(row)

        heading("Leave unread")
        self.skips: dict[str, QCheckBox] = {}
        for kind, text in _SKIP_CHOICES:
            box = self.skips[kind] = QCheckBox(text)
            column.addWidget(box)
        self.citations = QCheckBox("Citation numbers like [12]")
        column.addWidget(self.citations)
        for box in (*self.skips.values(), self.citations):
            box.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            box.toggled.connect(self._on_skips)

        heading("Bookmarks")
        self.no_bookmarks = hint("None yet. The ribbon button marks the current word.")
        self.bookmarks = QListWidget(wordWrap=True)
        self.bookmarks.setMinimumHeight(130)
        self.bookmarks.itemClicked.connect(self._open_bookmark)
        self.bookmarks.itemActivated.connect(self._open_bookmark)
        self.bookmarks.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.bookmarks.customContextMenuRequested.connect(self._bookmark_menu)
        column.addWidget(self.bookmarks)
        self.remove_mark = QPushButton("Remove selected", clicked=self._remove_bookmark)
        self.remove_mark.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        column.addWidget(self.remove_mark)
        column.addStretch(1)
        for kind in (QPushButton, QAbstractSpinBox):
            for widget in body.findChildren(kind):  # share the width instead of forcing it
                widget.setMinimumWidth(56)
                widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        area.setWidget(body)
        return area

    def _build_transport(self) -> QWidget:
        bar = QWidget(objectName="transport")
        self.grid = QGridLayout(bar)
        self.grid.setContentsMargins(12, 8, 12, 8)
        self.grid.setSpacing(8)

        def group(*items) -> QWidget:
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            for item in items:
                row.addWidget(item)
            return box

        self.prev_page = self._tool(
            "prev", "Previous page (Page Up)", lambda: self.go_to_page(self.page - 1, by_user=True)
        )
        self.next_page = self._tool(
            "next", "Next page (Page Down)", lambda: self.go_to_page(self.page + 1, by_user=True)
        )
        self.page_box = QSpinBox(minimum=1, keyboardTracking=False)
        self.page_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.page_box.setAccessibleName("Current page")
        self.page_box.setFixedWidth(58)
        self.page_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_box.valueChanged.connect(self._on_page_box)
        self.page_total = QLabel("of 0")
        self.pages_group = group(self.prev_page, self.page_box, self.page_total, self.next_page)

        self.back = self._tool("back", "Previous sentence (Left)", self.previous_sentence, "quiet")
        self.play_button = self._tool("play", "Play (Space)", self.toggle, "primary")
        self.play_button.setFixedSize(48, 48)
        self.forward = self._tool("forward", "Next sentence (Right)", self.next_sentence, "quiet")
        self.play_group = group(self.back, self.play_button, self.forward)

        self.speed_label = QLabel("1×", objectName="speed")
        self.speed_label.setFixedWidth(48)
        self.speed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal, minimum=20, maximum=80, pageStep=5)
        self.speed_slider.setAccessibleName("Reading speed")
        self.speed_slider.setToolTip("Reading speed ([ and ])")
        self.speed_slider.setFixedWidth(150)
        self.speed_slider.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.speed_slider.valueChanged.connect(lambda v: self._set_speed(v / 20))
        self.zoom_out = self._tool(
            "minus", f"Smaller ({_COMMAND}−)", lambda: self.view.set_zoom(self.view.zoom / 1.15)
        )
        self.zoom_in = self._tool(
            "plus", f"Larger ({_COMMAND}+)", lambda: self.view.set_zoom(self.view.zoom * 1.15)
        )
        self.speed_group = group(self.speed_label, self.speed_slider, self.zoom_out, self.zoom_in)
        return bar

    def _shortcuts(self) -> None:
        for keys, action in (
            (QKeySequence.StandardKey.Open, self.choose_file),
            ("Ctrl+B", self.add_bookmark),
            ("PgUp", lambda: self.go_to_page(self.page - 1, by_user=True)),
            ("PgDown", lambda: self.go_to_page(self.page + 1, by_user=True)),
            (QKeySequence.StandardKey.ZoomIn, lambda: self.view.set_zoom(self.view.zoom * 1.15)),
            ("Ctrl+=", lambda: self.view.set_zoom(self.view.zoom * 1.15)),
            (QKeySequence.StandardKey.ZoomOut, lambda: self.view.set_zoom(self.view.zoom / 1.15)),
            ("Ctrl+0", lambda: self.view.set_zoom(1.0)),
            ("[", lambda: self._set_speed(self.player.speed - 0.25)),
            ("]", lambda: self._set_speed(self.player.speed + 0.25)),
            ("Esc", lambda: self.pick.setChecked(False)),
        ):
            QShortcut(QKeySequence(keys), self, activated=action, autoRepeat=False)

    def eventFilter(self, target, event) -> bool:  # noqa: N802
        """Space plays and pauses, and the arrows skip sentences, wherever focus is."""
        if target is self.stack and event.type() == QEvent.Type.Resize:
            self._place_notice()
        if event.type() == QEvent.Type.KeyPress and self.isActiveWindow():
            focus = QApplication.focusWidget()
            if target is not focus or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
                return False
            key = event.key()
            if key in (Qt.Key.Key_Space, Qt.Key.Key_MediaTogglePlayPause):
                # Buttons only get focus from the Tab key; let Space press those.
                if isinstance(focus, QAbstractButton) and key == Qt.Key.Key_Space:
                    return False
                if not event.isAutoRepeat():
                    self.toggle()
                return True
            typing = isinstance(focus, (QLineEdit, QAbstractSpinBox, QSlider, QListWidget))
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and not typing:
                self.previous_sentence() if key == Qt.Key.Key_Left else self.next_sentence()
                return True
        return False

    # --- look and shape ---

    def apply_theme(self, *_args) -> None:
        self.theme = themes.current()
        QApplication.setPalette(themes.palette(self.theme))
        self.setStyleSheet(themes.style_sheet(self.theme))
        self.view.theme = self.theme
        for button, name, style in self._icons:
            colour = self.theme.on_accent if style == "primary" else self.theme.ink
            button.setIcon(themes.icon(name, colour))
        self._draw_play_icon()
        self.view.viewport().update()

    def _draw_play_icon(self) -> None:
        playing = self.player.state in (PLAYING, LOADING)
        self.play_button.setIcon(
            themes.icon("pause" if playing else "play", self.theme.on_accent, 24)
        )
        name = "Pause" if playing else "Play"
        self.play_button.setToolTip(f"{name} (Space)")
        self.play_button.setAccessibleName(name)

    def _fit_to_screen(self) -> None:
        """Size the window for this screen's shape: wide, square or upright."""
        area = self.screen().availableGeometry()
        saved = self.settings.value("geometry")
        if saved and self.restoreGeometry(saved):
            if any(s.availableGeometry().intersects(self.frameGeometry())
                   for s in QGuiApplication.screens()):  # fmt: skip
                return
        height = int(area.height() * 0.92)
        width = min(int(area.width() * 0.94), int(height * 1.55), 1720)
        self.resize(width, height)
        self.move(area.x() + (area.width() - width) // 2, area.y() + (area.height() - height) // 2)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Choose a layout from the window's width and proportions."""
        width, height = self.width(), self.height()
        beside = width >= 900 or (width >= 720 and width > 1.4 * height)
        rows = 1 if width >= 780 else 2 if width >= 600 else 3
        shape = f"{beside}{rows}"
        if beside:
            self.panel.setMinimumSize(0, 0)
            self.panel.setMaximumHeight(16777215)
            self.panel.setFixedWidth(max(320, min(390, int(width * 0.26))))
        else:
            self.panel.setMinimumWidth(0)
            self.panel.setMaximumWidth(16777215)
            self.panel.setFixedHeight(int(height * 0.42))
        if shape == self._shape:
            return
        was_beside = self._shape.startswith("True")
        self._shape = shape
        direction = QBoxLayout.Direction
        self.body.setDirection(direction.LeftToRight if beside else direction.TopToBottom)
        if not self.panel_button.isChecked() or was_beside != beside:
            self.panel_button.setChecked(beside and self.settings.value("panel", "1") == "1")
        self.panel.setVisible(self.panel_button.isChecked())

        for item in (self.pages_group, self.play_group, self.speed_group):
            self.grid.removeWidget(item)
        left, right = Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight
        centre, middle = Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignVCenter
        for column in range(3):
            self.grid.setColumnStretch(column, 1 if column < 4 - rows else 0)
        if rows == 1:
            self.grid.addWidget(self.pages_group, 0, 0, left | middle)
            self.grid.addWidget(self.play_group, 0, 1, centre | middle)
            self.grid.addWidget(self.speed_group, 0, 2, right | middle)
        elif rows == 2:
            self.grid.addWidget(self.play_group, 0, 0, 1, 2, centre)
            self.grid.addWidget(self.pages_group, 1, 0, left | middle)
            self.grid.addWidget(self.speed_group, 1, 1, right | middle)
        else:
            self.grid.addWidget(self.play_group, 0, 0, centre)
            self.grid.addWidget(self.pages_group, 1, 0, centre)
            self.grid.addWidget(self.speed_group, 2, 0, centre)

    def _on_panel_toggled(self, on: bool) -> None:
        self.panel.setVisible(on)
        if self._shape.startswith("True"):
            self.settings.setValue("panel", "1" if on else "0")

    def notify(self, text: str, seconds: float = 5) -> None:
        self.notice.setText(text)
        self._place_notice()
        self.notice.show()
        self.notice.raise_()
        self._notice_timer.start(int(seconds * 1000))

    def _place_notice(self) -> None:
        room = self.stack.width() - 40
        self.notice.setMaximumWidth(max(200, min(560, room)))
        self.notice.setFixedWidth(
            min(self.notice.maximumWidth(), self.notice.fontMetrics().horizontalAdvance(
                self.notice.text()) + 40))  # fmt: skip
        self.notice.setFixedHeight(self.notice.heightForWidth(self.notice.width()))
        corner = self.stack.mapTo(self, self.stack.rect().bottomLeft())
        x = corner.x() + (self.stack.width() - self.notice.width()) // 2
        self.notice.move(x, corner.y() - self.notice.height() - 18)

    def _refresh(self) -> None:
        """Bring every control in line with the open document."""
        has = self.book is not None
        self.stack.setCurrentIndex(1 if has else 0)
        for widget in (
            self.pages_group, self.play_group, self.zoom_in, self.zoom_out, self.bookmark_button,
            self.first, self.last, self.read_range, self.all_pages, self.top, self.bottom,
            self.pick, self.detect, self.bookmarks, self.remove_mark,
        ):  # fmt: skip
            widget.setEnabled(has)
        if not has:
            self._fill_recent()
        self._fill_bookmarks()

    # --- files ---

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.open_file(Path(url.toLocalFile()))
                break

    def choose_file(self) -> None:
        folder = self.settings.value("folder", str(Path.home()))
        name, _ = QFileDialog.getOpenFileName(self, "Open a document", folder, file_filter())
        if name:
            self.settings.setValue("folder", str(Path(name).parent))
            self.open_file(Path(name))

    def _fill_recent(self) -> None:
        self.recent.clear()
        for path in self.library.recent():
            item = QListWidgetItem(path.name)
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.recent.addItem(item)
        self.recent.setVisible(self.recent.count() > 0)
        self.recent_label.setVisible(self.recent.count() > 0)

    def _open_recent(self, item: QListWidgetItem) -> None:
        self.open_file(Path(item.data(Qt.ItemDataRole.UserRole)))

    def open_file(self, path: Path) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            book = self._load_book(Path(path))
            if book:
                self._start_book(Path(path), book)
        except DocumentError as exc:
            self.notify(str(exc), 9)
            return False
        except OSError:
            self.notify(f"“{Path(path).name}” could not be opened.", 9)
            return False
        finally:
            QApplication.restoreOverrideCursor()
        return book is not None

    def _load_book(self, path: Path) -> Book | None:
        pdf = as_pdf(path, self.data_dir / "converted")
        password = None
        while True:
            try:
                return Book(pdf, password)
            except PasswordRequired:
                QApplication.setOverrideCursor(Qt.CursorShape.ArrowCursor)
                question = "That password did not work. Try again:" if password else "Password:"
                password, ok = QInputDialog.getText(
                    self, "This document is locked", question, QLineEdit.EchoMode.Password
                )
                QApplication.restoreOverrideCursor()
                if not ok:
                    return None

    def _start_book(self, path: Path, book: Book) -> None:
        self._save_position()
        self.player.stop()
        if self.book:
            self.book.close()
        self.book, self.cursor = book, None
        self.record = self.library.open(path)
        self.title.setText(path.name)
        self.setWindowTitle(f"{path.name} – Read Aloud")
        self.pick.setChecked(False)

        margins = self.record.get("margins")
        found = margins is None
        if found:
            margins = book.detect_margins()
        skip = self.record.get("skip")
        book.set_options(
            ReadingOptions(
                float(margins[0]),
                float(margins[1]),
                DEFAULT_SKIP if skip is None else frozenset(skip),
                bool(self.record.get("skip_citations", True)),
            )  # fmt: skip
        )
        count = len(book)
        self._loading_controls = True
        for box in (self.first, self.last, self.page_box):
            box.setMaximum(count)
        first, last = self.record.get("range", [1, count])
        self.first.setValue(first)
        self.last.setValue(min(last, count))
        self.page_total.setText(f"of {count}")
        for kind, box in self.skips.items():
            box.setChecked(kind in book.options.skip)
        self.citations.setChecked(book.options.skip_citations)
        self._loading_controls = False
        self._show_margins(book.options.top, book.options.bottom)
        self._refresh()

        position = self.record.get("position")
        if position and position["page"] < count:
            self.go_to_page(position["page"])
            self.cursor = book.nearest_word(position["page"], position["x"], position["y"])
            self._show_cursor()
            self.notify(f"Back on page {self.page + 1}, where you stopped. Press Space to go on.")
        else:
            self.go_to_page(0)
            if not book.has_text():
                self.notify(
                    "These pages are pictures without text, so they cannot be read aloud.", 12
                )
            elif found and any(margins):
                self.notify("Repeated headers or footers were found and will be skipped.")
        self.view.setFocus()

    # --- pages ---

    def go_to_page(self, index: int, by_user: bool = False) -> None:
        if not self.book or not 0 <= index < len(self.book):
            return
        self.page = index
        self.view.show_page(
            index, self.book.pdf.page_size(index), lambda scale: self.book.pdf.render(index, scale)
        )
        self._show_text()
        self.page_box.blockSignals(True)
        self.page_box.setValue(index + 1)
        self.page_box.blockSignals(False)
        self.prev_page.setEnabled(index > 0)
        self.next_page.setEnabled(index + 1 < len(self.book))
        self._show_cursor()
        self._warmer.start()
        if by_user:
            if self.player.state in (PLAYING, LOADING):
                self._play_from(index)
            elif not self.cursor or self.cursor.page != index:
                self.player.stop()
                self.cursor = None

    def _on_page_box(self, value: int) -> None:
        self.go_to_page(value - 1, by_user=True)
        self.view.setFocus()

    def _show_text(self) -> None:
        text = self.book.page_text(self.page)
        skip = self.book.options.skip
        self.view.set_text(self.book.words(self.page), [r for r in text.regions if r.kind in skip])
        marks = [m for m in self.record["bookmarks"] if m["page"] == self.page]
        self.view.set_marks([m["y"] for m in marks])

    def _show_cursor(self) -> None:
        word = self.cursor
        if word and word.page == self.page:
            now = self.player.current
            self.view.highlight(word, now[1].words if now and now[0] is word else [])
        else:
            self.view.highlight(None, [])

    # --- reading ---

    def _sentences(
        self, page: int, word: Word | None, last: int, resumed: bool = False
    ) -> Iterator[tuple]:
        """Every sentence from ``page`` (or ``word`` on it) to the end of page ``last``."""
        book = self.book
        while page <= last:
            sentences = book.utterances(page, last=last, resumed=resumed)
            start = index = 0
            if word:
                for n, sentence in enumerate(sentences):
                    if any(w is word for w in sentence.words):
                        start = n
                        index = next(i for i, w in enumerate(sentence.words) if w is word)
                        break
            for sentence in sentences[start:]:
                yield sentence, index
                index = 0
            word, resumed = None, True
            page += 1

    def _warm_up(self) -> None:
        """Have the first sentence ready by the time Play is pressed."""
        if self.book and self.player.state == STOPPED:
            word = self.cursor if self.cursor and self.cursor.page == self.page else None
            self.player.prepare(self._sentences(self.page, word, self.last.value() - 1))

    def _play_from(self, page: int, word: Word | None = None) -> None:
        if not self.book:
            return
        if not self.player.engine:
            self.notify("Choose a voice to start reading.")
            self.choose_voice()
            return
        first, last = self.first.value() - 1, self.last.value() - 1
        if not first <= page <= last:
            # Reading outside the chosen pages: widen the choice and say so.
            self.first.setValue(min(first, page) + 1)
            self.last.setValue(max(last, page) + 1)
            last = self.last.value() - 1
            self.notify(f"Now reading pages {self.first.value()} to {self.last.value()}.")
        self.player.play(self._sentences(page, word, last))

    def toggle(self) -> None:
        if not self.book:
            return
        if self.player.state in (PLAYING, LOADING):
            self.player.pause()
        elif self.player.state == PAUSED:
            if self.cursor and self.cursor.page != self.page:
                self.go_to_page(self.cursor.page)
            self.player.resume()
        elif self.cursor and self.cursor.page == self.page:
            self._play_from(self.page, self.cursor)
        else:
            self._play_from(self.page)

    def read_from(self, word: Word) -> None:
        self.cursor = word
        self._show_cursor()
        self._play_from(word.page, word)

    def play_range(self) -> None:
        page = self.first.value() - 1
        self.cursor = None
        self.go_to_page(page)
        self._play_from(page)

    def previous_sentence(self) -> None:
        self._step(-1)

    def next_sentence(self) -> None:
        self._step(1)

    def _step(self, by: int) -> None:
        if not self.book:
            return
        if not self.cursor:
            self.toggle()
            return
        page = self.cursor.page
        sentences = self.book.utterances(page)
        here = next(
            (n for n, s in enumerate(sentences) if any(w is self.cursor for w in s.words)), 0
        )
        target = here + by
        while not 0 <= target < len(sentences):
            page += by
            if not self.first.value() - 1 <= page <= self.last.value() - 1:
                return
            sentences = self.book.utterances(page, resumed=by > 0)
            target = 0 if by > 0 else len(sentences) - 1
        word = sentences[target].words[0]
        was_playing = self.player.state in (PLAYING, LOADING)
        self.cursor = word
        if word.page != self.page:
            self.go_to_page(word.page)
        if was_playing:
            self._play_from(word.page, word)
        else:
            self.player.stop()
        self._show_cursor()

    def _on_word(self, word: Word, sentence) -> None:
        self.cursor = word
        if word.page != self.page:
            self.go_to_page(word.page)
        self.view.highlight(word, sentence.words)

    def _on_state(self, state: str) -> None:
        self._draw_play_icon()
        if state in (PAUSED, STOPPED):
            self._saver.stop()
            self._save_position()
        elif not self._saver.isActive():
            self._saver.start()

    def _on_finished(self) -> None:
        last = self.last.value()
        self.notify("The end." if last == len(self.book) else f"Finished page {last}.")

    def _on_device_change(self) -> None:
        if self.player.state in (PLAYING, LOADING) and self.cursor:
            self._play_from(self.cursor.page, self.cursor)

    def _set_speed(self, speed: float) -> None:
        self.player.set_speed(round(speed * 20) / 20)
        self.speed_label.setText(f"{self.player.speed:.2f}".rstrip("0").rstrip(".") + "×")
        self.speed_slider.blockSignals(True)
        self.speed_slider.setValue(round(self.player.speed * 20))
        self.speed_slider.blockSignals(False)
        self.settings.setValue("speed", self.player.speed)

    # --- options ---

    def _remember(self, key: str, value) -> None:
        if self.record is not None:
            self.record[key] = value
            self.library.save()

    def _apply_options(self, options: ReadingOptions) -> None:
        """Change what is read without losing the reader's place."""
        place = self.cursor
        state = self.player.state
        self.player.stop()
        self.book.set_options(options)
        self._show_text()
        if place:
            r = place.rect
            self.cursor = self.book.nearest_word(place.page, r.cx, r.cy)
        self._show_cursor()
        if state in (PLAYING, LOADING):
            if self.cursor:
                self._play_from(self.cursor.page, self.cursor)
            else:
                self._play_from(self.page)

    def _on_range(self) -> None:
        if self._loading_controls:
            return
        if self.first.value() > self.last.value():
            other = self.last if self.sender() is self.first else self.first
            other.setValue(self.sender().value())
            return
        self._remember("range", [self.first.value(), self.last.value()])
        # What is already playing was planned with the old end page.
        if self.player.state in (PLAYING, LOADING) and self.cursor:
            if self.first.value() <= self.cursor.page + 1 <= self.last.value():
                self._play_from(self.cursor.page, self.cursor)
            else:
                self.player.stop()

    def _select_all_pages(self) -> None:
        self.first.setValue(1)
        self.last.setValue(len(self.book))

    def _show_margins(self, top: float, bottom: float) -> None:
        for box, share in ((self.top, top), (self.bottom, bottom)):
            box.blockSignals(True)
            box.setValue(share * 100)
            box.blockSignals(False)
        self.view.set_margins(top, bottom)

    def _set_margins(self, top: float, bottom: float) -> None:
        self._show_margins(top, bottom)
        self._remember("margins", [top, bottom])
        self._apply_options(self.book.with_margins(top, bottom))

    def _on_margin_boxes(self) -> None:
        if self.book:
            self._set_margins(self.top.value() / 100, self.bottom.value() / 100)

    def _on_guides_moved(self, top: float, bottom: float) -> None:
        self._set_margins(top, bottom)

    def _on_pick(self, on: bool) -> None:
        self.view.set_picking(on)
        self.pick.setText("Done marking" if on else "Mark on page")
        if on:
            self.notify("Click where the header ends, then where the footer begins.", 7)

    def _detect_margins(self) -> None:
        top, bottom = self.book.detect_margins()
        self._set_margins(top, bottom)
        found = "Headers or footers were found and marked." if top or bottom else (
            "No repeated headers or footers were found."
        )  # fmt: skip
        self.notify(found)

    def _on_skips(self) -> None:
        if self._loading_controls or not self.book:
            return
        skip = frozenset(kind for kind, box in self.skips.items() if box.isChecked())
        self._remember("skip", sorted(skip))
        self._remember("skip_citations", self.citations.isChecked())
        o = self.book.options
        self._apply_options(ReadingOptions(o.top, o.bottom, skip, self.citations.isChecked()))

    def _on_empty_click(self, x: float, y: float) -> None:
        for region in self.view.skipped:
            if region.rect.contains(x, y):
                self.notify(f"This {region.kind} is set to be left unread. See “Leave unread”.")
                return
        if (
            y < self.view.top * self.view._size[1]
            or y > (1 - self.view.bottom) * self.view._size[1]
        ):
            self.notify("This part is skipped. Drag the dotted line to change that.")

    # --- voices ---

    def _restore_voice(self) -> None:
        kind = self.settings.value("voice_kind", "system")
        key = self.settings.value("voice_id", "")
        if kind == "piper" and self.store.is_installed(key) and self._use_voice(kind, key):
            return
        known = {v.id for v in self.system}
        if self.system:
            self._use_voice("system", key if key in known else self.system[0].id)
        else:
            self.voice = ("system", "")
            self.voice_button.setText("Choose a voice…")

    def _use_voice(self, kind: str, key: str) -> bool:
        resume = self.cursor if self.player.state in (PLAYING, LOADING) else None
        try:
            if kind == "piper":
                engine = PiperEngine(self.store.model_path(key))
                info = next((v for v in self.store.installed() if v["key"] == key), None)
                name = info["label"] if info else key
            else:
                voice = next(v for v in self.system if v.id == key)
                engine, name = system_engine(voice), voice.name
        except (SpeechError, StopIteration) as exc:
            self.notify(str(exc) or "That voice is not available.")
            return False
        self.player.set_engine(engine)
        self.voice = (kind, key)
        self.voice_button.setText(name)
        self.settings.setValue("voice_kind", kind)
        self.settings.setValue("voice_id", key)
        if resume:
            self._play_from(resume.page, resume)
        return True

    def choose_voice(self) -> None:
        if self.player.state in (PLAYING, LOADING):
            self.player.pause()
        dialog = VoiceDialog(self.store, self.system, self.voice, self)
        dialog.chosen.connect(self._use_voice)
        dialog.exec()
        dialog.deleteLater()

    # --- bookmarks and resuming ---

    def add_bookmark(self) -> None:
        if not self.book:
            return
        word = self.cursor if self.cursor and self.cursor.page == self.page else None
        words = self.book.words(self.page)
        word = word or (words[0] if words else None)
        if word:
            at = next((n for n, w in enumerate(words) if w is word), 0)
            text = " ".join(w.text for w in words[at : at + 9])
            x, y = word.rect.cx, word.rect.cy
        else:
            text, x, y = "Page without text", 0.0, 0.0
        added = self.library.add_bookmark(self.record, self.page, x, y, text)
        self._fill_bookmarks()
        self._show_text()
        self._show_cursor()
        self.notify(f"Bookmark added on page {self.page + 1}." if added
                    else "This spot already has a bookmark.")  # fmt: skip

    def _fill_bookmarks(self) -> None:
        marks = self.record["bookmarks"] if self.record else []
        self.bookmarks.clear()
        for mark in marks:
            item = QListWidgetItem(f"Page {mark['page'] + 1}: {mark['text']}")
            item.setData(Qt.ItemDataRole.UserRole, mark)
            self.bookmarks.addItem(item)
        self.no_bookmarks.setVisible(not marks)
        self.bookmarks.setVisible(bool(marks))
        self.remove_mark.setVisible(bool(marks))

    def _open_bookmark(self, item: QListWidgetItem) -> None:
        mark = item.data(Qt.ItemDataRole.UserRole)
        if mark["page"] >= len(self.book):
            return
        playing = self.player.state in (PLAYING, LOADING)
        self.player.stop()
        self.cursor = self.book.nearest_word(mark["page"], mark["x"], mark["y"])
        self.go_to_page(mark["page"])
        if playing and self.cursor:
            self._play_from(mark["page"], self.cursor)

    def _bookmark_menu(self, point) -> None:
        if item := self.bookmarks.itemAt(point):
            self.bookmarks.setCurrentItem(item)
            menu = QMenu(self)
            remove = QAction("Remove bookmark", menu, triggered=self._remove_bookmark)
            menu.addAction(remove)
            menu.exec(self.bookmarks.viewport().mapToGlobal(point))

    def _remove_bookmark(self) -> None:
        row = self.bookmarks.currentRow()
        if row < 0:
            self.notify("Select a bookmark first.")
            return
        self.library.remove_bookmark(self.record, self.record["bookmarks"][row])
        self._fill_bookmarks()
        self._show_text()

    def _save_position(self) -> None:
        if self.book and self.record is not None:
            if self.cursor:
                r = self.cursor.rect
                position = {"page": self.cursor.page, "x": r.cx, "y": r.cy}
            elif self.page:
                position = {"page": self.page, "x": 0.0, "y": 0.0}
            else:
                return
            if position != self.record.get("position"):
                self._remember("position", position)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_position()
        self.settings.setValue("geometry", self.saveGeometry())
        QApplication.instance().removeEventFilter(self)
        self.player.shutdown()
        self._saver.stop()
        self._warmer.stop()
        if self.book:
            self.book.close()
            self.book = None
        super().closeEvent(event)
