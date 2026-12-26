"""Speech engines: the operating system's own voices, and downloadable Piper voices.

Every engine turns the words of a sentence into a ``Clip``: audio at normal speed plus
the sample at which each word starts.
"""

from __future__ import annotations

import json
import locale
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .align import estimate, from_phonemes
from .text import Utterance

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MAC_JOKES = {
    "Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Fred", "Good News",
    "Jester", "Junior", "Kathy", "Organ", "Ralph", "Superstar", "Trinoids", "Whisper", "Wobble",
    "Zarvox",
}  # fmt: skip


class SpeechError(Exception):
    """Speech could not be made; the message is fit to show the user."""


@dataclass(eq=False)
class Clip:
    audio: np.ndarray  # float32, mono
    rate: int
    starts: list[int]  # one per word of the utterance


@dataclass(frozen=True)
class SystemVoice:
    id: str
    name: str
    language: str  # such as "en_US"


class Engine:
    workers = 1  # how many sentences may be prepared at the same time

    def synthesize(self, utterance: Utterance) -> Clip:
        raise NotImplementedError

    def close(self) -> None:
        pass


# --- helpers ----------------------------------------------------------------------

_espeak = None
_espeak_lock = threading.Lock()


def _phonemizer(language: str):
    """Use the phoneme tables bundled with Piper to judge how long words take to say."""
    code = language.replace("_", "-").lower()

    def phonemize(text: str) -> list[str]:
        global _espeak
        with _espeak_lock:
            if _espeak is None:
                from piper_tts.phonemize_espeak import EspeakPhonemizer
                from piper_tts.voice import ESPEAK_DATA_DIR

                _espeak = EspeakPhonemizer(ESPEAK_DATA_DIR)
            for name in (code, code.split("-")[0], "en-us"):
                try:
                    return [p for part in _espeak.phonemize(name, text) for p in part]
                except Exception:  # noqa: BLE001 - unknown language: try the next name
                    continue
        return list(text)

    return phonemize


def _read_wave(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as file:
        channels, rate = file.getnchannels(), file.getframerate()
        if file.getsampwidth() != 2:
            raise SpeechError("The system voice returned audio in an unknown format.")
        data = np.frombuffer(file.readframes(file.getnframes()), dtype="<i2")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data.astype(np.float32) / 32768, rate


def _trim(audio: np.ndarray, rate: int, starts: list[int]) -> tuple[np.ndarray, list[int]]:
    """Shorten the silence some voices add around a sentence."""
    loud = np.flatnonzero(np.abs(audio) > 0.005)
    if not len(loud):
        return audio[: rate // 10], [0] * len(starts)
    begin = max(0, int(loud[0]) - rate // 50)
    end = min(len(audio), int(loud[-1]) + rate // 8)
    return audio[begin:end], [min(max(0, s - begin), end - begin) for s in starts]


# --- system voices ----------------------------------------------------------------


class CommandEngine(Engine):
    """Base for voices reached through a command that writes a WAV file."""

    workers = 3

    def __init__(self, voice: SystemVoice):
        self.voice = voice
        self._phonemize = _phonemizer(voice.language or "en-us")

    def _command(self, text_file: Path, target: Path) -> list[str]:
        raise NotImplementedError

    def synthesize(self, utterance: Utterance) -> Clip:
        with tempfile.TemporaryDirectory(prefix="read-aloud-") as folder:
            source, target = Path(folder, "text.txt"), Path(folder, "speech.wav")
            source.write_text(utterance.text, "utf-8")
            try:
                subprocess.run(
                    self._command(source, target), check=True, capture_output=True, timeout=60
                )
                audio, rate = _read_wave(target)
            except (OSError, subprocess.SubprocessError, wave.Error, EOFError) as exc:
                raise SpeechError(f"The system voice “{self.voice.name}” failed.") from exc
        starts = estimate(utterance.spoken, audio, rate, self._phonemize)
        audio, starts = _trim(audio, rate, starts)
        return Clip(audio, rate, starts)


class MacEngine(CommandEngine):
    def _command(self, text_file, target):
        voice = ["-v", self.voice.id] if self.voice.id else []
        return ["/usr/bin/say", *voice, "-o", str(target), "--file-format=WAVE",
                "--data-format=LEI16@22050", "-f", str(text_file)]  # fmt: skip


class EspeakEngine(CommandEngine):
    def _command(self, text_file, target):
        program = shutil.which("espeak-ng") or shutil.which("espeak") or "espeak-ng"
        voice = ["-v", self.voice.id] if self.voice.id else []
        return [program, *voice, "-b", "1", "-w", str(target), "-f", str(text_file)]


_WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$script:marks = New-Object System.Collections.ArrayList
$synth.add_SpeakProgress({ param($s, $e)
  [void]$script:marks.Add(@($e.CharacterPosition, [int]$e.AudioPosition.TotalMilliseconds)) })
while (($line = [Console]::In.ReadLine()) -ne $null) {
  try {
    $job = $line | ConvertFrom-Json
    if ($job.voice) { $synth.SelectVoice($job.voice) }
    $script:marks.Clear()
    $synth.SetOutputToWaveFile($job.path)
    $synth.Speak($job.text)
    $synth.SetOutputToNull()
    $out = @{ ok = $true; marks = @($script:marks | ForEach-Object { ,@($_[0], $_[1]) }) }
  } catch { $out = @{ ok = $false; error = "$_" } }
  [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress -Depth 4))
}
"""


class WindowsEngine(Engine):
    """Keeps one PowerShell process alive; starting one per sentence would be slow."""

    def __init__(self, voice: SystemVoice):
        self.voice = voice
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._folder = tempfile.TemporaryDirectory(prefix="read-aloud-")
        self._phonemize = _phonemizer(voice.language or "en-us")

    def _ask(self, job: dict) -> dict:
        if self._process is None or self._process.poll() is not None:
            script = Path(self._folder.name, "speak.ps1")
            script.write_text(_WINDOWS_SCRIPT, "utf-8")
            self._process = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                creationflags=_NO_WINDOW,
            )
        self._process.stdin.write(json.dumps(job) + "\n")
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        if not line:
            raise SpeechError("The Windows speech service stopped.")
        return json.loads(line)

    def synthesize(self, utterance: Utterance) -> Clip:
        text = utterance.text
        with self._lock:
            target = Path(self._folder.name, "speech.wav")
            try:
                answer = self._ask({"voice": self.voice.id, "text": text, "path": str(target)})
                if not answer.get("ok"):
                    raise SpeechError(f"The system voice “{self.voice.name}” failed.")
                audio, rate = _read_wave(target)
            except (OSError, ValueError, wave.Error, EOFError) as exc:
                raise SpeechError("The Windows speech service failed.") from exc
        guess = estimate(utterance.spoken, audio, rate, self._phonemize)
        marks = starts_from_marks(utterance.spoken, text, answer.get("marks") or [], rate)
        starts = correct_clock(marks, guess, rate) if marks else guess
        audio, starts = _trim(audio, rate, starts)
        return Clip(audio, rate, starts)

    def close(self) -> None:
        if self._process and self._process.poll() is None:
            self._process.stdin.close()
            try:
                self._process.wait(2)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._folder.cleanup()


def starts_from_marks(
    spoken: Sequence[str], text: str, marks: Sequence[Sequence[int]], rate: int
) -> list[int] | None:
    """Match (character, millisecond) reports from the voice to words."""
    if not marks:
        return None
    marks = sorted((int(c), int(ms)) for c, ms in marks)
    starts, cursor, last = [], 0, 0
    for word in spoken:
        if word:
            begin = text.index(word, cursor)
            cursor = begin + len(word)
            hits = [ms for c, ms in marks if begin <= c < cursor]
            if hits:
                last = max(last, hits[0] * rate // 1000)
        starts.append(last)
    return starts


def correct_clock(starts: list[int], guess: list[int], rate: int) -> list[int]:
    """Undo a fault in Windows, which often counts time as if all audio were 16 kHz.

    The estimate from the audio is close enough to tell which clock was used. If neither
    clock fits, the estimate itself is the better answer.
    """

    def error(times: Sequence[int]) -> float:
        return float(np.mean(np.abs(np.subtract(times, guess))))

    fits = [[int(s * scale) for s in starts] for scale in (1, 16000 / rate)]
    best = min(fits, key=error)
    return best if error(best) < 0.4 * rate else guess


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command, capture_output=True, timeout=20, creationflags=_NO_WINDOW, check=False
        )
        return result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_say_voices(listing: str) -> list[SystemVoice]:
    voices = []
    for line in listing.splitlines():
        match = re.match(r"^(.+?)\s+([a-z]{2,3}_[A-Z0-9]{2,3})\s+#", line)
        if match and match.group(1) not in _MAC_JOKES:
            voices.append(SystemVoice(match.group(1), match.group(1), match.group(2)))
    return voices


def parse_espeak_voices(listing: str) -> list[SystemVoice]:
    voices = []
    for line in listing.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4:
            voices.append(SystemVoice(parts[1], parts[3].replace("_", " "), parts[1]))
    return voices


def system_voices() -> list[SystemVoice]:
    """Voices that come with this computer, the one matching its language first."""
    if sys.platform == "darwin":
        voices = parse_say_voices(_run(["/usr/bin/say", "-v", "?"]))
    elif sys.platform == "win32":
        script = (
            "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
            "Add-Type -AssemblyName System.Speech;"
            "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()|"
            "?{$_.Enabled}|%{$_.VoiceInfo.Name+'|'+$_.VoiceInfo.Culture.Name}"
        )
        listing = _run(["powershell", "-NoProfile", "-Command", script])
        rows = [line.strip().split("|") for line in listing.splitlines() if "|" in line]
        voices = [SystemVoice(r[0], r[0], r[1].replace("-", "_")) for r in rows]
    else:
        program = shutil.which("espeak-ng") or shutil.which("espeak")
        voices = parse_espeak_voices(_run([program, "--voices"])) if program else []
    return sorted(voices, key=lambda v: _preference(v.language))


def _preference(language: str) -> int:
    try:
        own = (locale.getlocale()[0] or "en_US").replace("-", "_").lower()
    except ValueError:
        own = "en_us"
    if own in ("c", "posix") or "_" not in own:
        own = "en_us"
    language = language.replace("-", "_").lower()
    if language == own:
        return 0
    return 1 if language.split("_")[0] == own.split("_")[0] else 2


def system_engine(voice: SystemVoice) -> Engine:
    if sys.platform == "darwin":
        return MacEngine(voice)
    if sys.platform == "win32":
        return WindowsEngine(voice)
    return EspeakEngine(voice)


# --- Piper ------------------------------------------------------------------------


class PiperEngine(Engine):
    """A neural voice that runs on this computer and reports exact word timing."""

    def __init__(self, model: Path):
        from piper_tts import PiperVoice

        try:
            self._voice = PiperVoice.load(model, include_alignments=True, download_dir=model.parent)
        except Exception as exc:
            raise SpeechError("This voice could not be loaded. Try downloading it again.") from exc
        self._known: dict[str, list[str]] = {}

    def _phonemes(self, text: str) -> list[str]:
        if text not in self._known:
            if len(self._known) > 20000:
                self._known.clear()
            self._known[text] = [p for part in self._voice.phonemize(text) for p in part]
        return self._known[text]

    def synthesize(self, utterance: Utterance) -> Clip:
        rate = self._voice.config.sample_rate
        pieces, timed = [], []
        try:
            for chunk in self._voice.synthesize(utterance.text, include_alignments=True):
                rate = chunk.sample_rate
                audio = chunk.audio_float_array
                pieces.append(audio)
                if timed is not None and chunk.phoneme_alignments:
                    spans = [(a.phoneme, int(a.num_samples)) for a in chunk.phoneme_alignments]
                    timed.extend(spans)
                    timed.append(("_", len(audio) - sum(n for _, n in spans)))
                else:
                    timed = None
        except Exception as exc:
            raise SpeechError("This voice could not say a sentence.") from exc
        audio = np.concatenate(pieces) if pieces else np.zeros(rate // 10, np.float32)
        if timed:
            starts = from_phonemes(utterance.spoken, timed, self._phonemes)
        else:
            starts = estimate(utterance.spoken, audio, rate, self._phonemes)
        return Clip(audio, rate, starts)
