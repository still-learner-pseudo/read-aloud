"""Plays sentences one after another and reports each word as it is heard."""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

from .geometry import Word
from .speech.engines import Clip, Engine, SpeechError
from .speech.stretch import Stretcher, resample
from .speech.text import Utterance

STOPPED, LOADING, PLAYING, PAUSED = "stopped", "loading", "playing", "paused"
MIN_SPEED, MAX_SPEED = 1.0, 4.0
_SENTENCE_GAP, _PARAGRAPH_GAP = 0.12, 0.38  # seconds at normal speed
_BUFFER = 0.25


class AudioOut:
    """The sound card. ``played`` counts the frames that have left the buffer."""

    def __init__(self) -> None:
        self._sink: QAudioSink | None = None
        self._io = None
        self._written = 0
        self.rate = 0
        self._channels = 1

    def start(self, rate: int) -> int:
        """Open the default device and return the sample rate it will be fed at."""
        self.stop()
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            raise SpeechError("No speakers or headphones were found.")
        fmt = QAudioFormat()
        fmt.setSampleRate(rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            preferred = device.preferredFormat()
            fmt.setSampleRate(preferred.sampleRate())
            if not device.isFormatSupported(fmt):
                fmt.setChannelCount(max(1, preferred.channelCount()))
        self.rate, self._channels = fmt.sampleRate(), fmt.channelCount()
        self._sink = QAudioSink(device, fmt)
        self._sink.setBufferSize(int(self.rate * _BUFFER) * 2 * self._channels)
        self._io = self._sink.start()
        self._written = 0
        if self._io is None or self._sink.error() == QAudio.Error.OpenError:
            self.stop()
            raise SpeechError("The sound device could not be opened.")
        return self.rate

    def free(self) -> int:
        return self._sink.bytesFree() // (2 * self._channels) if self._sink else 0

    def write(self, audio: np.ndarray) -> None:
        data = (np.clip(audio, -1, 1) * 32767).astype("<i2")
        if self._channels > 1:
            data = np.repeat(data, self._channels)
        self._io.write(data.tobytes())
        self._written += len(audio)

    def played(self) -> int:
        if not self._sink:
            return 0
        size = self._sink.bufferSize() // (2 * self._channels)
        return max(0, self._written - max(0, size - self.free()))

    def suspend(self) -> None:
        if self._sink:
            self._sink.suspend()

    def resume(self) -> None:
        if self._sink:
            self._sink.resume()

    def stop(self) -> None:
        if self._sink:
            self._sink.reset()
            self._sink.stop()
            self._sink = self._io = None


@dataclass(eq=False)
class _Item:
    utterance: Utterance
    first: int  # index of the word to start from
    clip: Clip | None = None
    shown: int = -1  # index of the last word announced


class Player(QObject):
    wordChanged = Signal(object, object)  # Word, Utterance
    stateChanged = Signal(str)
    finished = Signal()
    failed = Signal(str)
    _ready = Signal(object, object)  # key, and a Clip, an exception or None if dropped

    def __init__(self, out: AudioOut | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.out = out or AudioOut()
        self.state = STOPPED
        self.speed = 1.0
        self.engine: Engine | None = None
        self.current: tuple[Word, Utterance] | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._source: Iterator[tuple[Utterance, int]] | None = None
        self._queue: deque[_Item] = deque()
        self._stretch: Stretcher | None = None
        self._playing: _Item | None = None
        self._timeline: deque[tuple[int, _Item, int]] = deque()
        self._sent = 0
        self._rate = 0
        self._wanted: set[tuple[int, str]] = set()  # sentences still worth making
        self._making: set[tuple[int, str]] = set()
        self._cache: OrderedDict[tuple[int, str], Clip] = OrderedDict()
        self._timer = QTimer(self, interval=12, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._ready.connect(self._on_ready, Qt.ConnectionType.QueuedConnection)

    # --- controls ---

    def set_engine(self, engine: Engine | None) -> None:
        self.stop()
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
        old, self.engine = self.engine, engine
        self._cache.clear()
        self._pool = ThreadPoolExecutor(engine.workers) if engine else None
        if old:
            old.close()

    def set_speed(self, speed: float) -> None:
        self.speed = min(MAX_SPEED, max(MIN_SPEED, speed))

    def play(self, source: Iterator[tuple[Utterance, int]]) -> None:
        """Start on ``source``, which gives sentences and the word to start each from."""
        self._reset()
        if not self.engine:
            self.failed.emit("Choose a voice first.")
            return
        self._source = source
        self._set_state(LOADING)
        self._fill()
        self._timer.start()

    def prepare(self, source: Iterator[tuple[Utterance, int]]) -> None:
        """Make the first sentences while nothing is playing, so Play starts at once."""
        if self.state != STOPPED or not self.engine:
            return
        self._wanted = set()
        for _, (utterance, _first) in zip(range(2), source, strict=False):
            self._request(utterance)

    def pause(self) -> None:
        if self.state in (PLAYING, LOADING):
            self.out.suspend()
            self._timer.stop()
            self._set_state(PAUSED)

    def resume(self) -> None:
        if self.state == PAUSED:
            self.out.resume()
            self._set_state(PLAYING if self._playing else LOADING)
            self._timer.start()

    def stop(self) -> None:
        self._reset()
        self._set_state(STOPPED)

    def shutdown(self) -> None:
        self.set_engine(None)

    # --- internals ---

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.stateChanged.emit(state)

    def _reset(self) -> None:
        self._wanted = set()
        self._timer.stop()
        self.out.stop()
        self._rate = 0
        self._source = None
        self._queue.clear()
        self._timeline.clear()
        self._stretch = self._playing = None
        self._sent = 0
        self.current = None

    def _fill(self) -> None:
        """Prepare the next sentences ahead of time; more of them at higher speeds."""
        ahead = 2 + round(self.speed) + self.engine.workers
        while self._source and len(self._queue) < ahead:
            try:
                utterance, first = next(self._source)
            except StopIteration:
                self._source = None
                return
            item = _Item(utterance, first)
            self._queue.append(item)
            item.clip = self._request(utterance)

    def _request(self, utterance: Utterance) -> Clip | None:
        """Return the finished audio if there is any; otherwise see that it gets made."""
        key = (id(self.engine), utterance.text)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        self._wanted.add(key)
        if key not in self._making:
            self._making.add(key)
            self._pool.submit(self._work, key, utterance, self.engine)
        return None

    def _work(self, key, utterance: Utterance, engine: Engine) -> None:
        result: object = None
        if key in self._wanted:  # otherwise the reader has moved on
            try:
                result = engine.synthesize(utterance)
            except Exception as exc:  # noqa: BLE001 - reported to the user on the UI thread
                result = exc
        try:
            self._ready.emit(key, result)
        except RuntimeError:
            pass  # the window was closed meanwhile

    def _on_ready(self, key: tuple[int, str], result: object) -> None:
        self._making.discard(key)
        if key[0] != id(self.engine):
            return
        waiting = [i for i in self._queue if not i.clip and i.utterance.text == key[1]]
        if result is None:
            if waiting:  # dropped, and then wanted again
                self._request(waiting[0].utterance)
        elif isinstance(result, Exception):
            if waiting:
                self.stop()
                known = isinstance(result, SpeechError)
                self.failed.emit(str(result) if known else "This voice stopped working.")
        else:
            self._cache[key] = result
            while len(self._cache) > 80:
                self._cache.popitem(last=False)
            for item in waiting:
                item.clip = result

    def _begin(self, item: _Item) -> bool:
        clip = item.clip
        gap = _PARAGRAPH_GAP if item.utterance.ends_paragraph else _SENTENCE_GAP
        silence = np.zeros(int(gap * clip.rate), np.float32)
        clip = item.clip = Clip(np.concatenate([clip.audio, silence]), clip.rate, clip.starts)
        if not self._rate:
            try:
                self._rate = self.out.start(clip.rate)
            except SpeechError as exc:
                self.stop()
                self.failed.emit(str(exc))
                return False
        ratio = self._rate / clip.rate
        if ratio != 1:
            audio = resample(clip.audio, clip.rate, self._rate)
            item.clip = Clip(audio, self._rate, [int(s * ratio) for s in clip.starts])
        start = item.clip.starts[item.first] if item.first else 0
        self._stretch = Stretcher(item.clip.audio, self._rate, start)
        self._playing = item
        return True

    def _tick(self) -> None:
        if self._stretch is None or self._stretch.done:
            self._next()
        while self._stretch and self.out.free() >= self._stretch.hop:
            self._timeline.append((self._sent, self._playing, self._stretch.position))
            piece = self._stretch.step(self.speed)
            self.out.write(piece)
            self._sent += len(piece)
            if self._stretch.done:
                self._next()
        self._report()

    def _next(self) -> None:
        self._stretch = None
        if self.engine:
            self._fill()
        if self._queue and self._queue[0].clip:
            if self._begin(self._queue.popleft()):
                self._set_state(PLAYING)
        elif self._queue:
            if not self._timeline:
                self._set_state(LOADING)
        elif not self._timeline and self._source is None and self.state != STOPPED:
            self.stop()
            self.finished.emit()

    def _report(self) -> None:
        """Announce the word that is leaving the speakers now."""
        played = self.out.played() if self._rate else 0
        reached: dict[int, tuple[_Item, int]] = {}
        while self._timeline and self._timeline[0][0] <= played:
            _, item, position = self._timeline.popleft()
            reached[id(item)] = (item, position)
        for item, position in reached.values():
            self._announce(item, position)

    def _announce(self, item: _Item, position: int) -> None:
        starts = item.clip.starts
        index = item.first
        while index + 1 < len(starts) and starts[index + 1] <= position:
            index += 1
        # Include words that went by faster than the audio steps.
        for n in range(max(item.first, item.shown + 1), index + 1):
            if item.utterance.spoken[n]:
                item.shown = n
                self.current = (item.utterance.words[n], item.utterance)
                self.wordChanged.emit(*self.current)
