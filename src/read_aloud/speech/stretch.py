"""Changes playback speed without changing pitch (WSOLA).

Speech is made once at normal speed and stretched while it plays, so a new speed takes
effect at once and word timings stay exact.
"""

from __future__ import annotations

import numpy as np


class Stretcher:
    """Plays one clip; ``position`` is where in the original audio playback has got to."""

    def __init__(self, audio: np.ndarray, rate: int, start: int = 0):
        self.hop = max(64, int(rate * 0.012))
        self.seek = int(rate * 0.008)
        self._pad = self.hop + self.seek
        self._audio = np.concatenate(
            [np.zeros(self._pad, np.float32), audio, np.zeros(3 * self._pad, np.float32)]
        )
        self._length = len(audio)
        ramp = np.arange(self.hop, dtype=np.float32) / self.hop
        self._rise = np.sin(ramp * np.pi / 2) ** 2
        self._ideal = float(start)
        self._natural = start + self._pad  # where the last piece would simply go on
        self._tail = self._audio[self._natural : self._natural + self.hop] * (1 - self._rise)

    @property
    def position(self) -> int:
        return min(int(self._ideal), self._length)

    @property
    def done(self) -> bool:
        return self._ideal >= self._length

    def step(self, speed: float) -> np.ndarray:
        """Return the next ``hop`` samples."""
        hop, audio = self.hop, self._audio
        centre = int(self._ideal) + self._pad
        if abs(speed - 1) < 0.01 and abs(centre - self._natural) <= self.seek:
            best = self._natural  # plain playback, bit for bit
            self._ideal = float(best - self._pad)
        else:
            target = audio[self._natural : self._natural + hop]
            region = audio[centre - self.seek : centre + self.seek + hop]
            score = np.correlate(region, target, "valid")
            energy = np.cumsum(np.concatenate([[0.0], region.astype(np.float64) ** 2]))
            score = score / np.sqrt(energy[hop:] - energy[:-hop] + 1e-4)
            best = centre - self.seek + int(np.argmax(score))
        out = self._tail + audio[best : best + hop] * self._rise
        self._natural = best + hop
        self._tail = audio[self._natural : self._natural + hop] * (1 - self._rise)
        self._ideal += hop * speed
        # Past the end there is only padding left to fade into.
        self._natural = min(self._natural, len(audio) - hop)
        self._ideal = min(self._ideal, float(self._length))
        return out


def resample(audio: np.ndarray, source: int, target: int) -> np.ndarray:
    """Band-limited resampling of a whole clip."""
    if source == target or not len(audio):
        return audio
    pad = source // 20
    padded = np.concatenate([audio, np.zeros(pad, audio.dtype)])
    size = max(1, round(len(padded) * target / source))
    spectrum = np.fft.rfft(padded)
    wanted = size // 2 + 1
    if wanted <= len(spectrum):
        spectrum = spectrum[:wanted]
    else:
        spectrum = np.concatenate([spectrum, np.zeros(wanted - len(spectrum), spectrum.dtype)])
    out = np.fft.irfft(spectrum, size) * (size / len(padded))
    return out[: round(len(audio) * target / source)].astype(np.float32)
