import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QPushButton

from read_aloud.speech.engines import SystemVoice
from read_aloud.ui.voice_dialog import ConfirmDialog, VoiceDialog
from test_voices import KEY, server, store  # noqa: F401 (fixtures)


def wait(condition, limit=5000):
    loop, poll, stop = QEventLoop(), QTimer(interval=10), QTimer(singleShot=True)
    poll.timeout.connect(lambda: condition() and loop.quit())
    stop.timeout.connect(loop.quit)
    poll.start()
    stop.start(limit)
    loop.exec()
    assert condition()


@pytest.fixture
def dialog(store):  # noqa: F811
    window = VoiceDialog(store, [SystemVoice("a", "Ann", "en_US")], ("system", "a"))
    window.samples.play = lambda path: window.__setattr__("heard", path)
    window.show()
    wait(lambda: window._voices)
    yield window
    window.done(0)


def buttons(window):
    return [b.text() for b in window.area.widget().findChildren(QPushButton)]


def test_download_needs_a_sample_and_a_yes(dialog, monkeypatch):
    chosen, enabled = [], []
    dialog.chosen.connect(lambda *choice: chosen.append(choice))
    assert buttons(dialog) == ["In use"]
    dialog.more.click()
    assert buttons(dialog) == ["Listen", "Download…"]

    def answer(result):
        def run(confirm):
            enabled.append(confirm.go.isEnabled())
            wait(confirm.go.isEnabled)
            assert dialog.heard.name == f"{KEY}.mp3"
            return result

        return run

    monkeypatch.setattr(ConfirmDialog, "exec", answer(ConfirmDialog.DialogCode.Rejected))
    dialog.confirm_download(dialog._voices[0])
    assert not dialog._cancels and not dialog.store.is_installed(KEY)

    monkeypatch.setattr(ConfirmDialog, "exec", answer(ConfirmDialog.DialogCode.Accepted))
    dialog.confirm_download(dialog._voices[0])
    wait(lambda: chosen)
    assert enabled == [False, False]
    assert chosen == [("piper", KEY)]
    assert dialog.store.is_installed(KEY)
    assert buttons(dialog) == ["Remove", "In use", "Use"]
