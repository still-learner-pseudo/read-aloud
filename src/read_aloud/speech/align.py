"""Finds out when each word is spoken inside a piece of audio."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

_NOT_SOUNDS = set(" ^$_.,;:!?¡¿\"'()«»“”-–—…ˈˌ")


def sounds(phonemes: Sequence[str]) -> list[str]:
    return [p for p in phonemes if p not in _NOT_SOUNDS]


def from_phonemes(
    spoken: Sequence[str],
    timed: Sequence[tuple[str, int]],
    phonemize: Callable[[str], list[str]],
) -> list[int]:
    """Exact word starts, from the length of every phoneme the voice produced.

    A voice may say words differently in context ("of the" run together, numbers spelt
    out), so each word is phonemized alone and the two sequences are aligned.
    """
    actual, starts, clock = [], [], 0
    for phoneme, samples in timed:
        if phoneme not in _NOT_SOUNDS:
            actual.append(phoneme)
            starts.append(clock)
        clock += samples
    expected, owner = [], []
    for n, text in enumerate(spoken):
        for phoneme in sounds(phonemize(text)) if text else []:
            expected.append(phoneme)
            owner.append(n)
    first: dict[int, int] = {}
    for e, a in _align(expected, actual):
        first.setdefault(owner[e], starts[a])
    return _fill(spoken, first, clock)


def _align(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """Global alignment by edit distance, limited to a band around the diagonal."""
    n, m = len(a), len(b)
    if not n or not m:
        return []
    band = abs(n - m) + 24
    inf = 1 << 30
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    for j in range(min(m, band) + 1):
        cost[0][j] = j
    for i in range(1, n + 1):
        above, row, x = cost[i - 1], cost[i], a[i - 1]
        middle = i * m // n
        low, high = max(0, middle - band), min(m, middle + band)
        if low == 0:
            row[0] = i
        for j in range(max(1, low), high + 1):
            best = above[j - 1] + (0 if x == b[j - 1] else 1.2)
            if above[j] + 1 < best:
                best = above[j] + 1
            if row[j - 1] + 1 < best:
                best = row[j - 1] + 1
            row[j] = best
    pairs = []
    i, j = n, m
    while i and j:
        here = cost[i][j]
        if here == cost[i - 1][j - 1] + (0 if a[i - 1] == b[j - 1] else 1.2):
            i, j = i - 1, j - 1
            pairs.append((i, j))
        elif here == cost[i - 1][j] + 1:
            i -= 1
        else:
            j -= 1
    return pairs[::-1]


def _fill(spoken: Sequence[str], known: dict[int, int], end: int) -> list[int]:
    """Give words without a match a place between their neighbours, in order."""
    out: list[int] = []
    marks = [(n, known[n]) for n in sorted(known)]
    for n in range(len(spoken)):
        if n in known:
            value = known[n]
        else:
            before = max((m for m in marks if m[0] < n), default=(-1, 0))
            after = min((m for m in marks if m[0] > n), default=(len(spoken), end))
            share = (n - before[0]) / (after[0] - before[0])
            # A silent word (a skipped citation) must not take time from its neighbours.
            value = after[1] if not spoken[n] else round(before[1] + share * (after[1] - before[1]))
        out.append(max(value, out[-1] if out else 0))
    return out


def estimate(
    spoken: Sequence[str],
    audio: np.ndarray,
    rate: int,
    phonemize: Callable[[str], list[str]] | None = None,
) -> list[int]:
    """Approximate word starts for voices that do not report timing.

    Speech time is shared out by the length of each word's sounds. Pauses are found in
    the audio and pinned to the punctuation that caused them, which stops drift.
    """
    weights = []
    for text in spoken:
        length = (
            len(sounds(phonemize(text))) if phonemize and text else sum(c.isalnum() for c in text)
        )
        weights.append(length + 0.8 if text else 0.0)
    pauses, first, last = _pauses(audio, rate)
    total = sum(weights)
    if not total or last <= first:
        return _fill(spoken, {}, len(audio))

    # Boundary k lies before word k. Times below are in "voiced" samples.
    ends = np.cumsum([0.0, *weights])
    voiced = (last - first) - sum(b - a for a, b in pauses)
    anchors = [(0.0, 0.0)]
    used = 0.0
    stops = [n + 1 for n, t in enumerate(spoken[:-1]) if t and t[-1] in ",;:.!?。、，"]
    for start, stop in pauses:
        at = start - first - used
        used += stop - start
        span = ends[-1] - anchors[-1][0]
        room = voiced - anchors[-1][1]
        options = []
        for k in stops:
            if ends[k] > anchors[-1][0]:
                guess = anchors[-1][1] + (ends[k] - anchors[-1][0]) / span * room
                options.append((abs(guess - at), ends[k]))
        if options and min(options)[0] < 0.6 * rate:
            anchors.append((min(options)[1], at))
    anchors.append((total, voiced))
    xs, ys = zip(*anchors, strict=True)

    out = []
    for n in range(len(spoken)):
        time = float(np.interp(ends[n], xs, ys)) + 1
        for start, stop in pauses:  # back to real time
            if first + time <= start:
                break
            time += stop - start
        out.append(int(min(first + time, len(audio))) if n else 0)
    return [max(out[: n + 1]) for n in range(len(out))]


def _pauses(audio: np.ndarray, rate: int) -> tuple[list[tuple[int, int]], int, int]:
    """Silent stretches of at least 0.12 s, and where speech starts and stops."""
    step = max(1, rate // 100)
    frames = len(audio) // step
    if not frames:
        return [], 0, 0
    level = np.sqrt(np.mean(audio[: frames * step].reshape(frames, step) ** 2, axis=1))
    loud = np.flatnonzero(level > max(0.004, 0.04 * np.percentile(level, 95)))
    if not len(loud):
        return [], 0, 0
    pauses = [
        (int(a + 1) * step, int(b) * step)
        for a, b in zip(loud, loud[1:], strict=False)
        if b - a > 12
    ]
    return pauses, int(loud[0]) * step, int(loud[-1] + 1) * step
