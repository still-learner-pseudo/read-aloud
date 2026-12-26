"""Remembers, for every document, where reading stopped, its bookmarks and settings."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

MAX_RECENT = 12
MAX_DOCUMENTS = 500


def fingerprint(path: Path) -> str:
    """Identify a document by content, so it is recognised after a move or rename."""
    size = path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with path.open("rb") as file:
        digest.update(file.read(1 << 18))
        if size > 1 << 19:
            file.seek(-(1 << 18), os.SEEK_END)
            digest.update(file.read())
    return digest.hexdigest()[:32]


class Library:
    """A small JSON file; every change is written at once and atomically."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data: dict[str, Any] = {"documents": {}, "recent": []}
        try:
            loaded = json.loads(self.path.read_text("utf-8"))
            if isinstance(loaded.get("documents"), dict) and isinstance(loaded.get("recent"), list):
                self.data = loaded
        except FileNotFoundError:
            pass
        except (ValueError, OSError, AttributeError):
            # Keep an unreadable file for rescue instead of overwriting it.
            try:
                os.replace(self.path, self.path.with_suffix(".damaged"))
            except OSError:
                pass

    def save(self) -> None:
        documents = self.data["documents"]
        if len(documents) > MAX_DOCUMENTS:
            # Forget the oldest, but never a document with bookmarks.
            plain = [k for k, d in documents.items() if not d.get("bookmarks")]
            plain.sort(key=lambda k: documents[k].get("opened", 0))
            for key in plain[: len(documents) - MAX_DOCUMENTS]:
                del documents[key]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".part")
        partial.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
        os.replace(partial, self.path)

    def open(self, path: Path) -> dict[str, Any]:
        """Return the live record of a document and put it on top of the recent list."""
        key = fingerprint(path)
        record = self.data["documents"].setdefault(key, {"bookmarks": []})
        record.setdefault("bookmarks", [])
        record["name"] = path.name
        record["opened"] = time.time()
        entry = str(path.resolve())
        recent = [p for p in self.data["recent"] if p != entry]
        self.data["recent"] = [entry, *recent][:MAX_RECENT]
        self.save()
        return record

    def recent(self) -> list[Path]:
        return [Path(p) for p in self.data["recent"] if os.path.exists(p)]

    def add_bookmark(self, record: dict, page: int, x: float, y: float, text: str) -> bool:
        for mark in record["bookmarks"]:
            if mark["page"] == page and abs(mark["x"] - x) < 1 and abs(mark["y"] - y) < 1:
                return False
        record["bookmarks"].append({"page": page, "x": x, "y": y, "text": text})
        record["bookmarks"].sort(key=lambda m: (m["page"], m["y"], m["x"]))
        self.save()
        return True

    def remove_bookmark(self, record: dict, mark: dict) -> None:
        record["bookmarks"].remove(mark)
        self.save()
