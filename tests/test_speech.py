import numpy as np
import pytest

from conftest import typeset
from read_aloud.speech.align import estimate, from_phonemes
from read_aloud.speech.engines import (
    correct_clock,
    parse_espeak_voices,
    parse_say_voices,
    starts_from_marks,
)
from read_aloud.speech.stretch import Stretcher, resample
from read_aloud.speech.text import MAX_CHARS, make_utterance, speakable, split_sentences


def sentences(text):
    return [" ".join(w.text for w in s) for s in split_sentences(typeset(text, 0, 0, 1e6))]


def spoken(text, **options):
    return make_utterance(typeset(text, 0, 0, 1e6), **options).text


def test_sentence_splitting():
    assert sentences("Dr. Smith saw Fig. 3 today. It rained! Was it J. Doe? Yes.") == [
        "Dr. Smith saw Fig. 3 today.", "It rained!", "Was it J. Doe?", "Yes."]  # fmt: skip
    assert sentences('He said "stop." Then he left.') == ['He said "stop."', "Then he left."]
    assert sentences("version 2.5 works, e.g. here") == ["version 2.5 works, e.g. here"]


def test_long_sentences_are_cut_without_losing_words():
    text = " ".join(f"word{n}," for n in range(200))
    parts = sentences(text)
    assert " ".join(parts) == text
    assert all(len(p) <= MAX_CHARS for p in parts)


@pytest.mark.parametrize(
    "text, wanted",
    [
        ("as shown [6], and", "as shown, and"),
        ("works well [11, 12].", "works well."),
        ("result[3] holds", "result holds"),
        ("the range [low, high] is", "the range low, high is"),
        ("(see Fig. 3)", "see Figure 3,"),
        ("the web (WWW) grew (a lot).", "the web WWW, grew a lot."),
        ("a • b", "a b"),
    ],
)
def test_spoken_text(text, wanted):
    assert spoken(text) == wanted


def test_citations_can_be_kept():
    assert spoken("shown [6].", skip_citations=False) == "shown 6."


def test_speakable_words():
    assert speakable("https://www.example.org/a/b?c=1.") == "example.org."
    assert speakable("num_cpus") == "num cpus"
    assert speakable("...") == ""


def test_alignment_from_phonemes():
    letters = list
    timed = [("^", 100)]
    for ch in "the cat sat":
        timed.append((ch, 50 if ch == " " else 100))
    starts = from_phonemes(["the", "cat", "", "sat"], timed, letters)
    assert starts == [100, 450, 800, 800]


def test_alignment_survives_different_pronunciation():
    # The voice runs "of the" together and spells the number out.
    timed = [(p, 100) for p in "ovthe" + "nineteen" + "cats"]
    starts = from_phonemes(["of", "the", "19", "cats"], timed, list)
    assert starts[0] == 0
    assert starts == sorted(starts)
    assert starts[3] == 1300


def test_estimate_pins_pauses_to_punctuation():
    rate = 1000
    tone = np.sin(np.arange(1000) * 0.9).astype(np.float32) * 0.5
    audio = np.concatenate([tone, np.zeros(400, np.float32), tone, tone])
    starts = estimate(["abcd,", "efgh", "ijkl"], audio, rate)
    assert starts[0] == 0
    assert abs(starts[1] - 1400) < 60
    assert abs(starts[2] - 2400) < 150


@pytest.mark.parametrize("speed", [1.0, 1.5, 2.0, 3.0, 4.0])
def test_stretching_keeps_pitch_and_changes_length(speed):
    rate, tone = 22050, 220
    audio = (np.sin(np.arange(rate * 2) * 2 * np.pi * tone / rate) * 0.5).astype(np.float32)
    player, out = Stretcher(audio, rate), []
    while not player.done:
        out.append(player.step(speed))
    out = np.concatenate(out)
    assert len(out) / rate == pytest.approx(2 / speed, rel=0.03)
    middle = out[len(out) // 4 : -len(out) // 4]
    spectrum = np.abs(np.fft.rfft(middle * np.hanning(len(middle))))
    assert np.argmax(spectrum) * rate / len(middle) == pytest.approx(tone, abs=4)
    assert np.sqrt(np.mean(middle**2)) == pytest.approx(0.5 / 2**0.5, rel=0.12)


def test_normal_speed_is_untouched():
    audio = np.random.default_rng(1).normal(0, 0.1, 8000).astype(np.float32)
    player = Stretcher(audio, 16000)
    out = np.concatenate([player.step(1.0) for _ in range(30)])
    found = np.correlate(audio, out[2000:2400], "valid").argmax()
    assert np.allclose(audio[found : found + 400], out[2000:2400], atol=1e-4)


def test_speed_can_change_midway():
    player = Stretcher(np.zeros(16000, np.float32), 16000)
    for speed in (1, 4, 1, 2.5):
        before = player.position
        moved = [player.step(speed) for _ in range(5)]
        assert player.position - before == pytest.approx(5 * len(moved[0]) * speed, abs=140)


def test_resample():
    audio = np.sin(np.arange(22050) * 2 * np.pi * 300 / 22050).astype(np.float32)
    out = resample(audio, 22050, 48000)
    assert len(out) == 48000
    wanted = np.sin(np.arange(48000) * 2 * np.pi * 300 / 48000)
    assert np.abs(out[3000:-3000] - wanted[3000:-3000]).max() < 0.03


def test_voice_lists():
    listing = (
        "Bells               en_US    # Hello!\n"
        "Amélie              fr_CA    # Bonjour!\n"
        "Eddy (German (Germany)) de_DE    # Hallo!\n"
    )
    assert [(v.id, v.language) for v in parse_say_voices(listing)] == [
        ("Amélie", "fr_CA"), ("Eddy (German (Germany))", "de_DE")]  # fmt: skip
    table = "Pty Language Age/Gender VoiceName File\n 5  en-gb  --/M  English_(GB)  gmw/en\n"
    assert parse_espeak_voices(table)[0].id == "en-gb"


def test_windows_marks():
    text = "Hello big world"
    marks = [[0, 0], [6, 300], [10, 550]]
    assert starts_from_marks(["Hello", "", "big", "world"], text, marks, 1000) == [0, 0, 300, 550]
    assert starts_from_marks(["Hello"], text, [], 1000) is None


def test_windows_clock_is_corrected():
    # Measured with Microsoft David counting from one to ten at 22050 Hz.
    rate = 22050
    reported = [0.14, 1.24, 2.19, 3.31, 4.43, 5.6, 6.83, 8.05, 8.94, 10.07]
    audible = [0.0, 0.92, 1.64, 2.5, 3.31, 4.07, 4.97, 5.84, 6.48, 7.31]
    reported, audible = ([int(t * rate) for t in times] for times in (reported, audible))
    fixed = correct_clock(reported, audible, rate)
    assert np.abs(np.subtract(fixed, audible)).max() < 0.11 * rate
    assert correct_clock(audible, audible, rate) == audible
    assert correct_clock([0] * 9 + [40 * rate], audible, rate) == audible
