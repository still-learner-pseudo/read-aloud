"""Turns words on the page into sentences, and sentences into speakable text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..geometry import Word
from ..pdf import is_cjk

MAX_CHARS = 230

_ABBREVIATIONS = {
    "dr.": "Doctor", "mr.": "Mister", "mrs.": "Missus", "ms.": "Miz", "prof.": "Professor",
    "st.": "Saint", "fig.": "Figure", "figs.": "Figures", "eq.": "Equation", "eqs.": "Equations",
    "sec.": "Section", "ch.": "Chapter", "vol.": "Volume", "no.": "Number", "pp.": "pages",
    "ref.": "Reference", "refs.": "References", "al.": "al", "etc.": "etcetera", "vs.": "versus",
    "e.g.": "for example", "i.e.": "that is", "cf.": "compare", "approx.": "approximately",
    "dept.": "Department", "jr.": "Junior", "sr.": "Senior", "inc.": "Incorporated",
}  # fmt: skip
# These can end a sentence too, so a capital letter after them starts a new one.
_MAY_END = {"etc.", "inc.", "jr.", "sr.", "no.", "al."}
_SYMBOLS = {"✓": "yes", "✔": "yes", "✗": "no", "✘": "no", "&": "and", "→": "to", "×": "by",
            "=": "equals", "+": "plus", "≤": "at most", "≥": "at least", "≈": "about"}  # fmt: skip
_END = re.compile(r"[.!?…。！？]+[\"'”’»)\]」』]*$")
_OPENING = "([{\"'“‘«"
_INITIAL = re.compile(r"^[(\[]?[A-Z]\.$")
_CITATION_PART = re.compile(r"^\d{1,4}([-–—]\d{1,4})?$")


@dataclass(eq=False)
class Utterance:
    """A sentence, or part of a long one, with the spoken form of every word."""

    words: list[Word]
    spoken: list[str]
    ends_paragraph: bool = False

    @property
    def text(self) -> str:
        out = ""
        for part in self.spoken:
            if not part:
                continue
            if out and not (is_cjk(out[-1]) and is_cjk(part[0])):
                out += " "
            out += part
        return out

    @property
    def silent(self) -> bool:
        return not any(ch.isalnum() for ch in self.text)


def split_sentences(words: list[Word]) -> list[list[Word]]:
    out: list[list[Word]] = []
    current: list[Word] = []
    for n, word in enumerate(words):
        current.append(word)
        follower = words[n + 1].text if n + 1 < len(words) else None
        if follower is None or _ends_sentence(word.text, follower):
            out.append(current)
            current = []
    return [piece for sentence in out for piece in _limit(sentence)]


def _ends_sentence(text: str, follower: str) -> bool:
    if not _END.search(text):
        return False
    if text[-1] in "。！？」』":
        return True
    bare = text.lstrip(_OPENING).lower()
    if bare in _ABBREVIATIONS and bare not in _MAY_END or _INITIAL.match(text):
        return False
    start = follower.lstrip(_OPENING)
    return not start or start[0].isupper() or start[0].isdigit() or not start[0].isalpha()


def _limit(sentence: list[Word]) -> list[list[Word]]:
    """Cut very long sentences at a comma so speech can start without a long wait."""
    if sum(len(w.text) + 1 for w in sentence) <= MAX_CHARS or len(sentence) < 8:
        return [sentence]
    middle = len(sentence) / 2
    inner = range(3, len(sentence) - 3)
    stops = [n for n in inner if sentence[n - 1].text[-1] in ",;:—–、；："]
    cut = min(stops or inner, key=lambda n: abs(n - middle))
    return _limit(sentence[:cut]) + _limit(sentence[cut:])


def make_utterance(
    words: list[Word], skip_citations: bool = True, ends_paragraph: bool = False
) -> Utterance:
    spoken = [speakable(w.text) for w in words]
    if skip_citations:
        for start, end in _citations(words):
            tail = words[end].text.rsplit("]", 1)[-1]
            for n in range(start, end + 1):
                spoken[n] = ""
            head = words[start].text.split("[", 1)[0]
            if head:
                spoken[start] = speakable(head + tail)
            elif tail and start > 0:
                spoken[start - 1] = spoken[start - 1].rstrip(".,;:") + tail
    # A word broken by the end of a page is spoken whole.
    for n in range(len(words) - 1):
        if words[n].page != words[n + 1].page and re.search(r"[^\W\d_][-‐]$", words[n].text):
            if words[n + 1].text[0].islower():
                spoken[n] = speakable(words[n].text[:-1] + words[n + 1].text)
                spoken[n + 1] = ""
    return Utterance(words, spoken, ends_paragraph)


def _citations(words: list[Word]) -> list[tuple[int, int]]:
    """Find runs such as ``[6]``, ``[6, 15].`` or ``word[3]``."""
    found = []
    n = 0
    while n < len(words):
        text = words[n].text
        if "[" in text:
            for m in range(n, min(n + 8, len(words))):
                if "]" in words[m].text:
                    joined = " ".join(w.text for w in words[n : m + 1])
                    inside = joined.split("[", 1)[1].rsplit("]", 1)[0]
                    parts = [p for p in re.split(r"[\s,;]+|\]\s*\[", inside) if p]
                    if parts and all(_CITATION_PART.match(p) for p in parts):
                        found.append((n, m))
                        n = m
                    break
        n += 1
    return found


def speakable(text: str) -> str:
    """The way a word should be handed to a voice; empty if it is only decoration."""
    if text in _SYMBOLS:
        return _SYMBOLS[text]
    bare = text.lstrip(_OPENING).rstrip(")]}\"'”’,;:")
    if bare.lower() in _ABBREVIATIONS:
        trailing = "," if text[-1] in ",;:" else ""
        return _ABBREVIATIONS[bare.lower()] + trailing
    if re.match(r"(https?://|www\.)", bare):
        host = re.sub(r"^(https?://)?(www\.)?", "", bare).split("/")[0]
        return host.rstrip(".") + (text[-1] if text[-1] in ".,;:" else "")
    if not any(ch.isalnum() for ch in text):
        return "," if text in {"–", "—", "--"} else ""
    text = re.sub(r"(?<=\w)\)$", ",", text)  # a short pause after an aside
    text = re.sub(r"[\[\](){}\"“”«»]", "", text)
    text = re.sub(r"[<>|*_•◦▪‣●○■□\\^~`]", " ", text)
    text = re.sub(r"(?<=\w)/(?=\w)", " ", text)
    return re.sub(r" (?=[.,;:!?]+$)", "", " ".join(text.split()))
