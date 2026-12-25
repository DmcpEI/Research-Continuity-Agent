"""The title of a paper as it is printed on its first page."""

from __future__ import annotations

import ctypes
import re
import unicodedata
from typing import Any

# A file name says which printed line is the title; it often starts or ends with the arXiv number.
_ARXIV_NUMBER = re.compile(r"(?:^\d{4}\.\d{4,5}(?:v\d+)?[_\s-]+|[_\s-]+\d{4}\.\d{4,5}(?:v\d+)?$)")
_HYPHEN = re.compile(r"(\w)[\ufffe\x02]\s*(\w)")
_CLOSING = re.compile(r"[?!)\]\"”’]*")  # "" when nothing closes
_LONGEST = 300
_ITALICS = 40
_START = 20  # letters that name a title when the rest of the file name differs or is cut


def printed_title(file_stem: str, text: str, text_page: Any) -> str | None:
    """The title on the page that the file name stands for, or None when no line fits it.

    `text` has one character per character of `text_page`. The file name is the check that keeps
    this from guessing: "LLM-Pack_Intuitive_Grocery" is the start of one large line, which is read
    to its end with its own punctuation. A file name that is not the title gives nothing.
    """
    # macOS can spell "é" as two characters; the page has one.
    name = _ARXIV_NUMBER.sub("", unicodedata.normalize("NFC", file_stem))
    wanted = "".join(char.lower() for char in name if char.isalnum())
    places = [index for index, char in enumerate(text) if char.isalnum()]
    letters = "".join(text[index].lower()[:1] for index in places)
    if len(wanted) < 8 or not letters:
        return None

    def height(index: int) -> float:
        _left, bottom, _right, top = text_page.get_charbox(index, loose=True)
        return float(top - bottom)

    sample = sorted(height(index) for index in places[:: max(1, len(places) // 200)])
    body = sample[len(sample) // 2]

    best: tuple[float, str] | None = None
    for start in _starts(wanted, letters):
        size = height(places[start])
        first = start

        def same(at: int, size: float = size) -> bool:
            return abs(height(places[at]) - size) <= 0.05 * size

        while first > 0 and start - first < _LONGEST and same(first - 1):
            first -= 1
        if "".join(letters[first:start]).isdigit():
            first = start  # a page or line number before the title
        # A title set in small capitals changes size inside the name.
        named = len(wanted) if letters.startswith(wanted, start) else _START
        last = min(start + named, len(places)) - 1
        # Authors can stand below in the title's size, but not in its font. A word in italics is
        # followed by the title's font again.
        font = _font(text_page, places[last])
        ahead = last
        while ahead + 1 < len(places) and ahead - last <= _ITALICS and same(ahead + 1):
            ahead += 1
            if _font(text_page, places[ahead]) == font:
                last = ahead
            if last - start >= _LONGEST:
                break
        end = places[last] + 1
        if last - first >= _LONGEST or (end < len(text) and text[end].isalnum()):
            continue
        shown = _HYPHEN.sub(lambda match: _joined(match, name), text[places[first] : end])
        shown = " ".join(shown.split())
        shown += _CLOSING.match(text, end).group()  # type: ignore[union-attr]
        if size > 1.15 * body and (best is None or size > best[0]):
            best = (size, shown)
    return best[1] if best else None


def _font(text_page: Any, index: int) -> bytes:
    from pypdfium2 import raw

    name = ctypes.create_string_buffer(128)
    raw.FPDFText_GetFontInfo(text_page, index, name, len(name), None)
    return name.value


def _starts(wanted: str, letters: str) -> list[int]:
    for key in (wanted, wanted[:_START] if len(wanted) > _START else ""):
        found = [match.start() for match in re.finditer(re.escape(key), letters)] if key else []
        if found:
            return found[:20]
    return []


def _joined(match: re.Match[str], name: str) -> str:
    """The two halves of a word cut at a line end: one word if the file name writes it as one."""
    left, right = match.groups()
    whole = re.search(re.escape(left + right), name, re.IGNORECASE)
    return left + ("" if whole or right.islower() else "-") + right
