"""Choose a voice, listen to samples, and download better voices once."""

from __future__ import annotations

import html
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QLocale, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..speech.engines import SystemVoice
from ..speech.voices import BASE_URL, Cancelled, DownloadError, Voice, VoiceStore

_QUALITY = {"high": "High quality", "medium": "Good quality", "low": "Basic", "x_low": "Basic"}


def megabytes(size: int) -> str:
    return f"{size / 1e6:.0f} MB"


class SamplePlayer:
    def __init__(self, parent):
        self.player = QMediaPlayer(parent)
        self._output = QAudioOutput(parent)
        self.player.setAudioOutput(self._output)

    def play(self, path) -> None:
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.setPosition(0)
        self.player.play()

    def stop(self) -> None:
        self.player.stop()


class ConfirmDialog(QDialog):
    """Plays the sample, says what will be downloaded and asks to go ahead."""

    replay = Signal()

    def __init__(self, voice: Voice, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Download this voice?")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        title = QLabel(f"{voice.label}, {voice.language}", objectName="heading")
        self.status = QLabel("Fetching the sample…", wordWrap=True)
        listen = QPushButton("Play the sample again", clicked=self.replay.emit)
        listen.setAutoDefault(False)
        card = html.escape(BASE_URL + voice.folder + "/MODEL_CARD")
        facts = QLabel(
            f"The download is {megabytes(voice.size)}. It is saved on this computer, so you only "
            f'download it once and it works offline. <a href="{card}">Licence and source</a>',
            wordWrap=True,
            openExternalLinks=True,
        )
        buttons = QDialogButtonBox()
        self.go = buttons.addButton("Download", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("primary")
        self.go.setEnabled(False)
        buttons.addButton("Not now", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for widget in (title, self.status, listen, facts, buttons):
            layout.addWidget(widget)

    def sample_ready(self, problem: str = "") -> None:
        self.go.setEnabled(True)
        self.status.setText(problem or "This is how the voice sounds.")


class VoiceDialog(QDialog):
    """``chosen`` carries ("system", id) or ("piper", key)."""

    chosen = Signal(str, str)
    _catalogue_ready = Signal(object)
    _sample_ready = Signal(str, object)
    _progress = Signal(str, int, int)
    _download_done = Signal(str, object)

    def __init__(self, store: VoiceStore, system: list[SystemVoice], current, parent=None):
        super().__init__(parent)
        self.store, self.system, self.current = store, system, tuple(current)
        self.setWindowTitle("Voices")
        self._voices: list[Voice] = []
        self._bars: dict[str, QProgressBar] = {}
        self._shares: dict[str, tuple[int, int]] = {}
        self._cancels: dict[str, threading.Event] = {}
        self._confirm: tuple[str, ConfirmDialog] | None = None
        self._pool = ThreadPoolExecutor(3)
        self.samples = SamplePlayer(self)

        area = (parent or self).screen().availableGeometry()
        self.resize(min(680, int(area.width() * 0.94)), min(720, int(area.height() * 0.86)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        row = QHBoxLayout()
        label = QLabel("Language")
        self.language = QComboBox()
        label.setBuddy(self.language)
        row.addWidget(label)
        row.addWidget(self.language, 1)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.here = QPushButton("On this computer", checkable=True, checked=True)
        self.more = QPushButton("More natural voices", checkable=True)
        self._tabs = QButtonGroup(self)
        for button in (self.here, self.more):
            button.setAutoDefault(False)
            self._tabs.addButton(button)
            row.addWidget(button, 1)
        layout.addLayout(row)
        self.status = QLabel("Loading the list of voices…", objectName="hint", wordWrap=True)
        layout.addWidget(self.status)
        self.area = QScrollArea(objectName="voices", widgetResizable=True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.area, 1)
        buttons = QDialogButtonBox()
        done = buttons.addButton("Done", QDialogButtonBox.ButtonRole.AcceptRole)
        done.clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._catalogue_ready.connect(self._on_catalogue)
        self._sample_ready.connect(self._on_sample)
        self._progress.connect(self._on_progress)
        self._download_done.connect(self._on_download)
        self._fill_languages()
        self.language.currentIndexChanged.connect(self._rebuild)
        self._tabs.buttonClicked.connect(lambda _: self._rebuild(top=True))
        self._rebuild()
        self._submit(self._catalogue_ready, store.catalogue)

    def _submit(self, signal, work, *prefix) -> None:
        def run():
            try:
                result = work()
            except (DownloadError, Cancelled) as exc:
                result = exc
            except Exception:  # noqa: BLE001 - shown to the user instead of lost in a thread
                result = DownloadError("Something went wrong. Please try again.")
            try:
                signal.emit(*prefix, result)
            except RuntimeError:
                pass  # the dialog is gone

        self._pool.submit(run)

    # --- list ---

    def _fill_languages(self) -> None:
        names: dict[str, str] = {}
        for voice in self._voices:
            names.setdefault(voice.code.split("_")[0], voice.language.split(" (")[0])
        for item in [v.language for v in self.system] + [v["code"] for v in self.store.installed()]:
            family = item.replace("-", "_").split("_")[0]
            if family not in names:
                known = QLocale(family)
                if known.language() != QLocale.Language.C:
                    names[family] = QLocale.languageToString(known.language())
        wanted = self.language.currentData() or self._current_family()
        self.language.blockSignals(True)
        self.language.clear()
        for family, name in sorted(names.items(), key=lambda item: item[1]):
            self.language.addItem(name, family)
        index = self.language.findData(wanted)
        self.language.setCurrentIndex(max(0, index if index >= 0 else self.language.findData("en")))
        self.language.blockSignals(False)

    def _current_family(self) -> str:
        kind, key = self.current
        if kind == "system":
            code = next((v.language for v in self.system if v.id == key), "en")
        else:
            code = key
        return code.replace("-", "_").split("_")[0]

    def _rebuild(self, *_args, top: bool = False) -> None:
        family = self.language.currentData()
        body = QWidget(objectName="voiceRows")
        rows = QVBoxLayout(body)
        rows.setContentsMargins(14, 6, 14, 14)
        rows.setSpacing(0)
        group = QButtonGroup(body)
        self._bars = {}

        def heading(text):
            rows.addWidget(QLabel(text, objectName="heading"))

        installed = [v for v in self.store.installed() if v["code"].split("_")[0] == family]
        here = self.here.isChecked()
        if here and installed:
            heading("Downloaded")
            for v in installed:
                detail = f"{v['language']}. {_QUALITY.get(v['quality'], '')}"
                self._row(rows, group, v["label"], detail, ("piper", v["key"]))
        local = [v for v in self.system if v.language.replace("-", "_").split("_")[0] == family]
        if here and local:
            heading("Came with this computer")
            for v in local:
                self._row(rows, group, v.name, v.language.replace("_", "-"), ("system", v.id))
        have = {v["key"] for v in installed}
        online = [v for v in self._voices if v.code.split("_")[0] == family and v.key not in have]
        if here and not installed and not local:
            rows.addWidget(QLabel("No voices for this language yet.", objectName="hint"))
        if not here and online:
            heading("Downloaded once, then kept")
            for v in online:
                self._online_row(rows, v)
        rows.addStretch(1)
        place = 0 if top else self.area.verticalScrollBar().value()
        self.area.setWidget(body)
        self.area.verticalScrollBar().setValue(place)

    def _frame(self, rows, title: str, detail: str) -> QHBoxLayout:
        frame = QFrame(objectName="voiceRow")
        line = QHBoxLayout(frame)
        line.setContentsMargins(0, 8, 0, 8)
        text = QLabel(
            f"<b>{html.escape(title)}</b><br><span>{html.escape(detail)}</span>", wordWrap=True
        )
        line.addWidget(text, 1)
        rows.addWidget(frame)
        return line

    def _row(self, rows, group, title: str, detail: str, choice: tuple[str, str]) -> None:
        line = self._frame(rows, title, detail)
        if choice[0] == "piper":
            remove = QPushButton("Remove")
            remove.setAccessibleName(f"Remove {title}")
            remove.setAutoDefault(False)
            remove.setEnabled(choice != self.current)
            remove.clicked.connect(lambda: self._remove(choice[1], title))
            line.addWidget(remove)
        use = QPushButton("In use" if choice == self.current else "Use", checkable=True)
        use.setAccessibleName(f"Use {title}")
        use.setAutoDefault(False)
        use.setChecked(choice == self.current)
        group.addButton(use)
        use.clicked.connect(lambda: self._choose(choice))
        line.addWidget(use)

    def _online_row(self, rows, voice: Voice) -> None:
        quality = _QUALITY.get(voice.quality, voice.quality)
        detail = f"{voice.language}. {quality}, {megabytes(voice.size)}"
        line = self._frame(rows, voice.label, detail)
        if voice.key in self._cancels:
            bar = QProgressBar(textVisible=False)
            bar.setFixedWidth(110)
            bar.setRange(0, 1000)
            self._bars[voice.key] = bar
            line.addWidget(bar)
            stop = QPushButton("Cancel")
            stop.clicked.connect(self._cancels[voice.key].set)
            line.addWidget(stop)
            if voice.key in self._shares:
                self._on_progress(voice.key, *self._shares[voice.key])
            return
        listen = QPushButton("Listen")
        listen.setAccessibleName(f"Listen to {voice.label}")
        listen.clicked.connect(lambda: self._listen(voice))
        get = QPushButton("Download…")
        get.setAccessibleName(f"Download {voice.label}")
        get.clicked.connect(lambda: self.confirm_download(voice))
        for button in (listen, get):
            button.setAutoDefault(False)
            line.addWidget(button)

    # --- actions ---

    def _choose(self, choice: tuple[str, str]) -> None:
        self.current = choice
        self.chosen.emit(*choice)
        self._rebuild()

    def _remove(self, key: str, title: str) -> None:
        question = f"Remove {title} from this computer? You can download it again later."
        buttons = QMessageBox.StandardButton
        if QMessageBox.question(self, "Remove voice", question) == buttons.Yes:
            self.store.remove(key)
            self._rebuild()

    def _listen(self, voice: Voice) -> None:
        self.status.setText(f"Fetching a sample of {voice.label}…")
        self._submit(self._sample_ready, lambda: self.store.sample(voice), voice.key)

    def confirm_download(self, voice: Voice) -> None:
        dialog = ConfirmDialog(voice, self)
        self._confirm = (voice.key, dialog)
        dialog.replay.connect(lambda: self._listen(voice))
        self._listen(voice)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._confirm = None
        self.samples.stop()
        if accepted:
            self.start_download(voice)

    def start_download(self, voice: Voice) -> None:
        cancel = self._cancels[voice.key] = threading.Event()
        self.status.setText(f"Downloading {voice.label}…")
        self._rebuild()
        shown = [-1]

        def progress(done: int, total: int) -> None:
            if done * 200 // max(1, total) != shown[0]:
                shown[0] = done * 200 // max(1, total)
                self._progress.emit(voice.key, done, total)

        self._submit(
            self._download_done, lambda: self.store.download(voice, progress, cancel), voice.key
        )

    # --- results from the background ---

    def _on_catalogue(self, result) -> None:
        if isinstance(result, Exception):
            self.status.setText(f"{result} The voices on this computer still work.")
            return
        self._voices = result
        self.status.setText("Press Listen to hear a voice before you download it.")
        self._fill_languages()
        self._rebuild()

    def _on_sample(self, key: str, result) -> None:
        problem = str(result) if isinstance(result, Exception) else ""
        dialog = self._confirm[1] if self._confirm and self._confirm[0] == key else None
        if dialog:
            dialog.sample_ready(problem)
        self.status.setText(problem or "Playing a sample.")
        if not problem:
            self.samples.play(result)

    def _on_progress(self, key: str, done: int, total: int) -> None:
        self._shares[key] = (done, total)
        if bar := self._bars.get(key):
            bar.setValue(done * 1000 // max(1, total))

    def _on_download(self, key: str, result) -> None:
        self._cancels.pop(key, None)
        self._shares.pop(key, None)
        if isinstance(result, Cancelled):
            self.status.setText("Download cancelled.")
            self._rebuild()
        elif isinstance(result, Exception):
            self.status.setText(str(result))
            self._rebuild()
        else:
            self.status.setText("Voice downloaded. It is now in use.")
            self.here.setChecked(True)
            self._choose(("piper", key))

    def done(self, code: int) -> None:
        if self._cancels:
            question = "A voice is still downloading. Stop the download and close?"
            if QMessageBox.question(self, "Voices", question) != QMessageBox.StandardButton.Yes:
                return
        self.samples.stop()
        for cancel in self._cancels.values():
            cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        super().done(code)
