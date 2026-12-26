"""Stand-ins for the sound card and the voice."""

import numpy as np

from read_aloud.speech.engines import Clip, Engine


class FakeOut:
    """A sound card whose clock only moves when a test says so."""

    def __init__(self):
        self.rate = self.written = self.clock = 0
        self.running = False
        self.audio = []

    def start(self, rate):
        self.rate, self.written, self.clock, self.running = rate, 0, 0, True
        return rate

    def free(self):
        return max(0, self.rate // 4 - (self.written - self.clock)) if self.rate else 0

    def write(self, audio):
        self.audio.append(audio)
        self.written += len(audio)

    def played(self):
        return self.clock

    def advance(self, seconds):
        if self.running:
            self.clock = min(self.written, self.clock + int(seconds * self.rate))

    def suspend(self):
        self.running = False

    def resume(self):
        self.running = True

    def stop(self):
        self.rate = self.written = self.clock = 0
        self.running = False


class FakeEngine(Engine):
    """Every word is a 0.2 second tone."""

    rate = 8000

    def __init__(self):
        self.said = []

    def synthesize(self, utterance):
        self.said.append(utterance.text)
        step = self.rate // 5
        starts, clock = [], 0
        for text in utterance.spoken:
            starts.append(clock)
            clock += step if text else 0
        tone = np.sin(np.arange(clock) * 2 * np.pi * 200 / self.rate) * 0.3
        return Clip(tone.astype(np.float32), self.rate, starts)
