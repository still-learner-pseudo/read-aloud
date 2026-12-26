"""Speaks with the real voice of whatever system the tests run on."""

import numpy as np
import pytest

from conftest import typeset
from read_aloud.speech.engines import system_engine, system_voices
from read_aloud.speech.text import make_utterance


def test_the_computers_own_voice():
    voices = system_voices()
    if not voices:
        pytest.skip("this computer has no system voice")
    english = [v for v in voices if v.language.lower().startswith("en")]
    engine = system_engine((english or voices)[0])
    text = "Hello there, this is a short test of the voice [3]."
    utterance = make_utterance(typeset(text, 0, 0, 1e6))
    try:
        clip = engine.synthesize(utterance)
        again = engine.synthesize(utterance)
    finally:
        engine.close()
    seconds = len(clip.audio) / clip.rate
    assert 1 < seconds < 10 and len(again.audio)
    assert np.abs(clip.audio).max() > 0.02
    assert len(clip.starts) == len(utterance.words)
    assert clip.starts == sorted(clip.starts)
    assert clip.starts[1] > 0 and clip.starts[-2] < len(clip.audio)
