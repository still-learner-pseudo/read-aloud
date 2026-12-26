import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import read_aloud.ui.main_window as main_window
from fakes import FakeEngine, FakeOut
from read_aloud.player import PAUSED, PLAYING, STOPPED, Player
from read_aloud.speech.engines import SystemVoice

WORDS = "alpha bravo charlie delta echo foxtrot golf hotel india juliet".split()


def page(n):
    first = " ".join(f"{w}{n}" for w in WORDS)
    return [
        ("text", 50, 150, 500, 14, f"Start{n} {first}. Second{n} {first}."),
        ("text", 50, 300, 500, 14, f"Third{n} {first}."),
    ]


@pytest.fixture
def make_window(tmp_path, settings, monkeypatch):
    monkeypatch.setattr(main_window, "system_voices", lambda: [SystemVoice("t", "Test", "en_US")])
    monkeypatch.setattr(main_window, "system_engine", lambda voice: FakeEngine())
    windows = []

    def make():
        window = main_window.MainWindow(tmp_path / "data", settings, Player(FakeOut()))
        window.resize(1200, 800)
        window.show()
        window.activateWindow()
        windows.append(window)
        QTest.qWait(10)
        return window

    yield make
    for window in windows:
        window.close()


@pytest.fixture
def window(make_window, make_pdf):
    window = make_window()
    assert window.open_file(make_pdf([page(n) for n in range(1, 5)]))
    return window


def run(window, seconds=None, until=None, step=0.04):
    """Let the fake sound card play; return the words highlighted meanwhile."""
    heard = []
    window.player.wordChanged.connect(lambda word, _: heard.append(word.text))
    clock, limit = 0.0, time.time() + 20
    while time.time() < limit:
        QApplication.processEvents()
        window.player._tick() if window.player.state not in (STOPPED, PAUSED) else None
        window.player.out.advance(step)
        clock += step if window.player.state == PLAYING else 0
        if (seconds and clock >= seconds) or (until and until()):
            break
        time.sleep(0.0005)
    else:
        raise AssertionError(f"timed out; heard {heard[-5:]}")
    return heard


def finished(window):
    return lambda: window.player.state == STOPPED


def expected(*pages):
    out = []
    for n in pages:
        names = [f"{w}{n}" for w in WORDS]
        for opening in ("Start", "Second", "Third"):
            out += [f"{opening}{n}", *names[:-1], names[-1] + "."]
    return out


def test_reads_every_word_in_order_and_turns_pages(window):
    window._set_speed(4)
    window.toggle()
    assert run(window, until=finished(window)) == expected(1, 2, 3, 4)
    assert window.page == 3


def test_click_on_a_word_starts_there(window):
    word = next(w for w in window.view.words if w.text == "echo1")
    point = window.view._to_view(word.rect).center().toPoint()
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    heard = run(window, seconds=1)
    assert heard[:3] == ["echo1", "foxtrot1", "golf1"]


def test_space_pauses_and_resumes(window):
    QTest.keyClick(window.view, Qt.Key.Key_Space)
    run(window, seconds=1)
    QTest.keyClick(window.view, Qt.Key.Key_Space)
    assert window.player.state == PAUSED
    place = window.cursor
    QTest.keyClick(window.view, Qt.Key.Key_Space)
    assert window.player.state == PLAYING
    heard = run(window, seconds=0.5)
    words = [w.text for w in window.book.words(0)]
    at = words.index(place.text)
    assert heard[0] == words[at + 1]


def test_page_range(window):
    window.first.setValue(2)
    window.last.setValue(3)
    window._set_speed(4)
    window.play_range()
    assert run(window, until=finished(window)) == expected(2, 3)


def test_range_ends_cannot_cross(window):
    window.last.setValue(2)
    window.first.setValue(4)
    assert (window.first.value(), window.last.value()) == (4, 4)


def test_changing_page_while_reading_goes_on_there(window):
    window.toggle()
    run(window, seconds=0.5)
    QTest.keyClick(window, Qt.Key.Key_PageDown)
    assert window.page == 1
    assert run(window, seconds=0.4)[0] == "Start2"
    window.player.pause()
    window.prev_page.click()
    assert window.page == 0 and window.player.state == STOPPED


def test_sentence_steps(window):
    window.toggle()
    run(window, seconds=0.5)
    window.next_sentence()
    assert run(window, seconds=0.4)[0] == "Second1"
    window.previous_sentence()
    assert run(window, seconds=0.4)[0] == "Start1"
    window.player.pause()
    for _ in range(3):
        window.next_sentence()
    assert window.cursor.text == "Start2" and window.page == 1


def test_speed_is_limited_and_changes_during_playback(window):
    window._set_speed(9)
    assert window.player.speed == 4 and window.speed_label.text() == "4×"
    window._set_speed(0.2)
    assert window.player.speed == 1
    window.toggle()
    slow = len(run(window, seconds=1.2))
    window.speed_slider.setValue(80)
    fast = len(run(window, seconds=1.2))
    assert window.player.speed == 4 and fast > 2 * slow


def test_resumes_where_it_stopped(make_window, make_pdf, settings):
    path = make_pdf([page(n) for n in range(1, 5)])
    first = make_window()
    first.open_file(path)
    first.go_to_page(2, by_user=True)
    first._set_speed(1.5)
    first.toggle()
    run(first, seconds=2)
    place = first.cursor
    first.close()

    second = make_window()
    assert [second.recent.item(0).text()] == [path.name]
    second.open_file(path)
    assert second.page == 2 and second.cursor.text == place.text
    assert second.player.speed == 1.5
    second.toggle()
    assert run(second, seconds=0.4)[0] == place.text


def test_bookmarks(make_window, make_pdf):
    path = make_pdf([page(n) for n in range(1, 5)])
    window = make_window()
    window.open_file(path)
    window.go_to_page(1, by_user=True)
    window.read_from(next(w for w in window.view.words if w.text == "golf2"))
    window.player.stop()
    window.add_bookmark()
    window.add_bookmark()
    assert window.bookmarks.count() == 1
    window.close()

    window = make_window()
    window.open_file(path)
    window.go_to_page(3, by_user=True)
    window._open_bookmark(window.bookmarks.item(0))
    assert window.page == 1 and window.cursor.text == "golf2"
    assert window.view.marks
    window.bookmarks.setCurrentRow(0)
    window._remove_bookmark()
    assert window.record["bookmarks"] == [] and not window.view.marks


def drag(view, start, end):
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    for kind, p, buttons in (
        (QEvent.Type.MouseButtonPress, start, left),
        (QEvent.Type.MouseMove, end, left),
        (QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton),
    ):
        event = QMouseEvent(kind, QPointF(p), view.viewport().mapToGlobal(QPointF(p)),
                            left, buttons, none)  # fmt: skip
        QApplication.sendEvent(view.viewport(), event)


def test_dragging_the_guide_skips_the_header(window):
    view = window.view
    grip = view._grip("top").center().toPoint()
    third = next(w for w in view.words if w.text == "Third1")
    target = view._to_view(third.rect).topLeft().toPoint() - QPoint(0, 20)
    drag(view, grip, QPoint(grip.x(), target.y()))
    assert 25 < window.top.value() < 40
    assert view.words[0].text == "Third1"
    window.top.setValue(0)
    assert view.words[0].text == "Start1"


def test_marking_margins_by_clicking(window):
    window.pick.setChecked(True)
    view, area = window.view, window.view._page_rect()
    for share in (0.1, 0.9):
        y = int(area.top() + share * area.height())
        view.verticalScrollBar().setValue(0)
        view._press(QPointF(200, y))
        view._release()
    assert window.top.value() == pytest.approx(10, abs=0.5)
    assert window.bottom.value() == pytest.approx(10, abs=0.5)
    window.close()
    assert window.record["margins"][0] == pytest.approx(0.1, abs=0.005)


def test_layout_follows_window_shape(window):
    def shape(width, height):
        window.resize(width, height)
        QApplication.processEvents()
        return window._shape

    assert shape(1600, 900) == "True1"
    assert window.panel.isVisible()
    assert shape(800, 1200) == "False1"
    assert not window.panel.isVisible()
    window.panel_button.click()
    assert window.panel.isVisible()
    assert shape(390, 800) == "False3"
    assert window.width() == 390
    for group in (window.pages_group, window.play_group, window.speed_group):
        assert group.geometry().right() <= 390 and group.geometry().left() >= 0
    assert shape(1600, 900) == "True1"
    assert window.panel.isVisible()


def test_engine_failure_is_reported(window):
    class Broken(FakeEngine):
        def synthesize(self, utterance):
            raise RuntimeError("boom")

    window.player.set_engine(Broken())
    window.toggle()
    run(window, until=finished(window))
    assert "stopped working" in window.notice.text()


def test_bad_file_keeps_the_open_one(window, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 no")
    assert not window.open_file(bad)
    assert "damaged" in window.notice.text()
    assert window.book and window.view.words


def offset_from_middle(view, word):
    return view._to_view(word.rect).center().y() - view.viewport().height() / 2


def test_spoken_line_stays_in_the_middle(window):
    window.resize(1200, 600)
    QApplication.processEvents()
    view, words = window.view, window.view.words
    for word in (words[0], words[len(words) // 2], words[-1], words[0]):
        view.highlight(word, [word])
        QTest.qWait(400)
        assert abs(offset_from_middle(view, word)) <= word.height * view._scale
    # The next page starts in the middle at once, without gliding there.
    window.go_to_page(1)
    word = view.words[0]
    view.highlight(word, [word])
    assert abs(offset_from_middle(view, word)) <= word.height * view._scale


def test_words_on_one_line_do_not_move_the_page(window):
    window.resize(1200, 600)
    QApplication.processEvents()
    view = window.view
    line = [w for w in view.words if abs(w.baseline - view.words[0].baseline) < 1]
    view.highlight(line[0], line)
    QTest.qWait(400)
    place = view.verticalScrollBar().value()
    for word in line[1:]:
        view.highlight(word, line)
        QTest.qWait(20)
        assert view.verticalScrollBar().value() == place


def test_page_waits_after_the_reader_scrolls(window):
    window.resize(1200, 600)
    QApplication.processEvents()
    view, words = window.view, window.view.words
    view.highlight(words[0], [words[0]])
    QTest.qWait(400)
    view._reader_scrolled()
    view.verticalScrollBar().setValue(200)
    view.highlight(words[-1], [words[-1]])
    QTest.qWait(400)
    assert view.verticalScrollBar().value() == 200
    view._hands_off_until = 0
    view.highlight(words[-1], [words[-1]])
    QTest.qWait(400)
    assert abs(offset_from_middle(view, words[-1])) <= words[-1].height * view._scale


def test_page_that_fits_the_window_stays_still(window):
    window.view.set_zoom(0.4)
    view = window.view
    view.highlight(view.words[-1], [view.words[-1]])
    QTest.qWait(400)
    assert view.verticalScrollBar().value() == 0
