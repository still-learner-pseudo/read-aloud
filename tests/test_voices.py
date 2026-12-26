import hashlib
import json
import threading

import pytest

from read_aloud.speech.voices import Cancelled, DownloadError, VoiceStore, parse_catalogue

KEY = "en_US-test-medium"
FOLDER = "en/en_US/test/medium"


@pytest.fixture
def server(tmp_path):
    """A voice library served from disk."""
    root = tmp_path / "server"
    (root / FOLDER / "samples").mkdir(parents=True)
    files = {f"{KEY}.onnx": b"m" * 300_000, f"{KEY}.onnx.json": b"{}", "MODEL_CARD": b"card"}
    for name, data in files.items():
        (root / FOLDER / name).write_bytes(data)
    (root / FOLDER / "samples" / "speaker_0.mp3").write_bytes(b"mp3")
    item = {
        "name": "test",
        "quality": "medium",
        "language": {"code": "en_US", "family": "en", "name_english": "English",
                     "country_english": "United States"},
        "files": {
            f"{FOLDER}/{name}": {"size_bytes": len(d), "md5_digest": hashlib.md5(d).hexdigest()}
            for name, d in files.items()
        },
    }  # fmt: skip
    (root / "voices.json").write_text(json.dumps({KEY: item, "../evil": item}))
    return root


@pytest.fixture
def store(server, tmp_path):
    return VoiceStore(tmp_path / "voices", server.as_uri() + "/")


def test_download_once_and_reuse(store, server):
    voices = store.catalogue()
    assert [v.key for v in voices] == [KEY]
    assert voices[0].language == "English (United States)"
    assert store.sample(voices[0]).read_bytes() == b"mp3"
    seen = []
    path = store.download(voices[0], lambda done, total: seen.append((done, total)))
    assert path.stat().st_size == 300_000
    assert seen[-1][0] == seen[-1][1] == voices[0].size
    assert store.installed()[0]["label"] == "Test"
    for file in server.rglob("*.*"):
        file.unlink()  # the library is gone, yet everything still works
    assert store.download(voices[0]) == path
    assert store.sample(voices[0]).exists()
    assert store.catalogue()[0].key == KEY
    store.remove(KEY)
    assert store.installed() == []


def test_damaged_download_leaves_nothing(store, server):
    voice = store.catalogue()[0]
    (server / FOLDER / f"{KEY}.onnx").write_bytes(b"x" * 300_000)
    with pytest.raises(DownloadError, match="damaged"):
        store.download(voice)
    assert not store.is_installed(KEY)
    assert not list(store.root.glob(".*part"))


def test_cancel(store):
    voice, cancel = store.catalogue()[0], threading.Event()
    with pytest.raises(Cancelled):
        store.download(voice, lambda *_: cancel.set(), cancel)
    assert not store.is_installed(KEY)


def test_offline_message(tmp_path):
    with pytest.raises(DownloadError, match="online"):
        VoiceStore(tmp_path / "v", (tmp_path / "nowhere").as_uri() + "/").catalogue()


def test_catalogue_skips_languages_that_need_more_packages(server):
    data = json.loads((server / "voices.json").read_text())
    data[KEY]["language"]["family"] = "zh"
    assert parse_catalogue(data) == []
