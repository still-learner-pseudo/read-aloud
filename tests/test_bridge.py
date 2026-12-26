"""The Android bridge, run on this computer."""

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "android/app/src/main/python"))

import bridge

LINES = [
    "Rivers begin in high ground [3]. They join together and grow wide.",
    "The sea is never full. Rain carries the water back again.",
]


@pytest.fixture
def opened(make_pdf, tmp_path):
    bridge.start(str(tmp_path / "app"))
    pdf = make_pdf([[("text", 50, 150, 500, 14, line)] for line in LINES])
    shutil.copy(pdf, tmp_path / "incoming")
    key = json.loads(bridge.add_document(str(tmp_path / "incoming"), "Rivers.pdf"))["key"]
    book = json.loads(bridge.open_document(key))
    assert book["ok"], book
    yield key, book
    bridge._s.book.close()
    bridge._s.book = None


def test_open_read_and_render(opened):
    key, book = opened
    assert (book["name"], book["pages"], book["position"]) == ("Rivers.pdf", 2, None)
    assert json.loads(bridge.needs_typesetting(key))["html"] is None
    page = json.loads(bridge.page_text(0))
    first = json.loads(bridge.sentences(0, 1, False))[0]
    assert first["text"] == "Rivers begin in high ground."
    spoken = [
        (page["words"][n][0], first["text"][at:].split()[0])
        for (_, n), at in zip(first["words"], first["starts"], strict=True)
        if at >= 0
    ]
    assert spoken[0] == ("Rivers", "Rivers") and spoken[-1] == ("ground", "ground.")
    assert first["starts"][-1] == -1  # the citation is on the page but not spoken
    data, width, height = bridge.render(0, 0.5)
    assert len(data) == width * height * 4


def test_position_bookmarks_and_settings_survive(opened, tmp_path):
    key, _ = opened
    page = json.loads(bridge.page_text(1))
    bridge.save_position(1, 5)
    assert json.loads(bridge.add_bookmark(1, 2))["added"]
    assert not json.loads(bridge.add_bookmark(1, 2))["added"]
    bridge.set_range(2, 2)
    bridge.set_skip("table,code", False)
    assert json.loads(bridge.set_margins(0.1, 0.2))["top"] == 0.1

    bridge.start(str(tmp_path / "app"))
    assert json.loads(bridge.recent())[0] | {"opened": 0} == {
        "key": key, "name": "Rivers.pdf", "page": 2, "opened": 0}  # fmt: skip
    book = json.loads(bridge.open_document(key))
    position = book["position"]
    assert bridge.nearest_word(1, position["x"], position["y"]) == 5
    assert book["bookmarks"][0]["text"].startswith(page["words"][2][0])
    assert (book["first"], book["last"]) == (2, 2)
    assert book["options"] == {"top": 0.1, "bottom": 0.2, "skip": ["code", "table"],
                               "citations": False}  # fmt: skip
    assert json.loads(bridge.remove_bookmark(0))["bookmarks"] == []
    bridge.forget(key)
    assert json.loads(bridge.recent()) == []


def test_text_files_are_handed_over_for_typesetting(tmp_path):
    bridge.start(str(tmp_path / "app"))
    (tmp_path / "in").write_text("Hello there.\n\nSecond paragraph.")
    key = json.loads(bridge.add_document(str(tmp_path / "in"), "note.txt"))["key"]
    job = json.loads(bridge.needs_typesetting(key))
    assert job["html"] == "<p>Hello there.</p><p>Second paragraph.</p>"
    assert job["target"].endswith("typeset.pdf")


def test_problems_are_explained(tmp_path):
    bridge.start(str(tmp_path / "app"))
    (tmp_path / "in").write_bytes(b"xyz")
    answer = json.loads(bridge.add_document(str(tmp_path / "in"), "movie.mp4"))
    assert not answer["ok"] and "cannot be opened" in answer["error"]
    (tmp_path / "bad").write_bytes(b"%PDF-1.4 nonsense")
    key = json.loads(bridge.add_document(str(tmp_path / "bad"), "bad.pdf"))["key"]
    assert "damaged" in json.loads(bridge.open_document(key))["error"]


def test_no_desktop_code_is_needed():
    """Android has no Qt, NumPy or Piper, so the shared modules must not import them."""
    import subprocess

    code = (
        "import sys\n"
        "for name in ('PySide6', 'numpy', 'piper_tts', 'certifi'): sys.modules[name] = None\n"
        f"sys.path.insert(0, {str(Path(bridge.__file__).parent)!r})\n"
        "import bridge, markdown, mammoth, striprtf.striprtf\n"
    )
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 0
