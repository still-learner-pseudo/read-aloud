"""The catalogue of downloadable Piper voices, and the ones already on this computer."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import certifi

BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
CATALOGUE_MAX_AGE = 14 * 24 * 3600
# These need extra Python packages that are not installed with the program.
_UNSUPPORTED_LANGUAGES = {"zh", "ja", "th"}
_SAFE_KEY = re.compile(r"^[\w-]+$")


class DownloadError(Exception):
    """A download failed; the message is fit to show the user."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class VoiceFile:
    path: str
    size: int
    md5: str


@dataclass(frozen=True)
class Voice:
    key: str
    name: str
    language: str  # "English (United States)"
    code: str  # "en_US"
    quality: str
    files: tuple[VoiceFile, ...]

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def folder(self) -> str:
        return self.files[0].path.rsplit("/", 1)[0]

    @property
    def sample_url(self) -> str:
        return f"{self.folder}/samples/speaker_0.mp3"

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


def parse_catalogue(data: dict) -> list[Voice]:
    voices = []
    for key, item in data.items():
        language = item["language"]
        if language["family"] in _UNSUPPORTED_LANGUAGES or not _SAFE_KEY.match(key):
            continue
        files = tuple(
            VoiceFile(path, int(f["size_bytes"]), f["md5_digest"])
            for path, f in item["files"].items()
            if ".." not in path and not path.startswith("/")
        )
        if not any(f.path.endswith(".onnx") for f in files):
            continue
        place = language.get("country_english")
        title = language["name_english"] + (f" ({place})" if place else "")
        voices.append(Voice(key, item["name"], title, language["code"], item["quality"], files))
    order = {"high": 0, "medium": 1, "low": 2, "x_low": 3}
    return sorted(voices, key=lambda v: (v.language, order.get(v.quality, 9), v.name))


class VoiceStore:
    """Voices are kept under ``root/<key>/`` and downloaded only once."""

    def __init__(self, root: Path, base_url: str = BASE_URL):
        self.root = Path(root)
        self.base_url = base_url
        self._context = ssl.create_default_context(cafile=certifi.where())

    def _open(self, path: str):
        request = urllib.request.Request(self.base_url + path, headers={"User-Agent": "read-aloud"})
        context = self._context if self.base_url.startswith("https") else None
        return urllib.request.urlopen(request, timeout=20, context=context)

    def _fetch_small(self, path: str) -> bytes:
        try:
            with self._open(path) as response:
                return response.read(16 << 20)
        except (OSError, urllib.error.URLError) as exc:
            raise DownloadError("Could not reach the voice library. Are you online?") from exc

    def catalogue(self) -> list[Voice]:
        saved = self.root / "voices.json"
        fresh = saved.exists() and time.time() - saved.stat().st_mtime < CATALOGUE_MAX_AGE
        if not fresh:
            try:
                data = self._fetch_small("voices.json")
                voices = parse_catalogue(json.loads(data))
                _write(saved, data)
                return voices
            except (DownloadError, ValueError, KeyError) as exc:
                if not saved.exists():
                    if isinstance(exc, DownloadError):
                        raise
                    raise DownloadError("The voice library sent an unreadable list.") from exc
        try:
            return parse_catalogue(json.loads(saved.read_text("utf-8")))
        except (ValueError, KeyError) as exc:
            saved.unlink(missing_ok=True)
            raise DownloadError("The voice list was damaged. Please try again.") from exc

    def sample(self, voice: Voice) -> Path:
        """Fetch the short recording that lets people hear a voice before downloading it."""
        target = self.root / "samples" / f"{voice.key}.mp3"
        if not target.exists():
            _write(target, self._fetch_small(voice.sample_url))
        return target

    def model_path(self, key: str) -> Path:
        return self.root / key / f"{key}.onnx"

    def is_installed(self, key: str) -> bool:
        return self.model_path(key).exists() and (self.root / key / "voice.json").exists()

    def installed(self) -> list[dict]:
        found = []
        for info in sorted(self.root.glob("*/voice.json")):
            try:
                data = json.loads(info.read_text("utf-8"))
                if self.is_installed(data["key"]):
                    found.append(data)
            except (ValueError, KeyError, OSError):
                continue
        return found

    def download(
        self,
        voice: Voice,
        progress: Callable[[int, int], None] = lambda done, total: None,
        cancel: threading.Event | None = None,
    ) -> Path:
        """Download, check and install a voice. Nothing is left behind if it fails."""
        if self.is_installed(voice.key):
            return self.model_path(voice.key)
        partial = self.root / f".{voice.key}.part"
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        done = 0
        try:
            if shutil.disk_usage(self.root).free < voice.size * 1.1:
                raise DownloadError("There is not enough free disk space for this voice.")
            for item in voice.files:
                digest = hashlib.md5(usedforsecurity=False)
                name = item.path.rsplit("/", 1)[-1]
                with self._open(item.path) as response, (partial / name).open("wb") as file:
                    while block := response.read(1 << 17):
                        if cancel and cancel.is_set():
                            raise Cancelled
                        file.write(block)
                        digest.update(block)
                        done += len(block)
                        progress(done, voice.size)
                if digest.hexdigest() != item.md5:
                    raise DownloadError("The download was damaged on the way. Please try again.")
            info = {"key": voice.key, "label": voice.label, "language": voice.language,
                    "code": voice.code, "quality": voice.quality}  # fmt: skip
            _write(partial / "voice.json", json.dumps(info).encode())
            target = self.root / voice.key
            shutil.rmtree(target, ignore_errors=True)
            os.replace(partial, target)
        except (OSError, urllib.error.URLError) as exc:
            raise DownloadError("The download was interrupted. Please try again.") from exc
        finally:
            shutil.rmtree(partial, ignore_errors=True)
        return self.model_path(voice.key)

    def remove(self, key: str) -> None:
        if _SAFE_KEY.match(key):
            shutil.rmtree(self.root / key, ignore_errors=True)


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(data)
    os.replace(partial, target)
