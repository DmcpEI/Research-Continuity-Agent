"""Words a reader marked in a paper, and where they are in its PDF now (step 66a-2)."""

from __future__ import annotations

import hashlib
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from functools import cache, cached_property, lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from rca.extractors.pdf_extractor import UnreadablePDFError
from rca.extractors.pdf_pages import page_sizes, page_words

_AROUND = 30  # words kept before and after a mark
# The part of them that must still be there. At a page end that has a new neighbour, one side goes.
_ENOUGH = 0.45
_ENOUGH_FOR_FEW = 0.75  # of a mark under _FEW letters: the same word stands in many places
_FEW = 40
_AHEAD = 3  # words by which one place must be more like it than any other
_MINUS = "\u2212"
_HYPHENS = "-\u00ad\u2010\u2011\u2012\u2013\u2014\ufffe\x02"


class Place(NamedTuple):
    """The first and the last word of a mark: a page from 1, and a word of it from 0."""

    first_page: int
    first_word: int
    last_page: int
    last_word: int


class Marked(NamedTuple):
    """The words of a mark, and those around it that tell it from the same words elsewhere."""

    text: str
    before: str
    after: str
    # In how many places these words stood among nearly the same ones, such as a prompt printed
    # twice. When there are fewer later, nobody can tell which of them went.
    alike: int = 1
    # The paper these words were read from: while it says the same, they are where they were.
    version: str = ""


def letters(text: str) -> str:
    """A text without what differs between two versions of a paper that say the same: spacing,
    hyphens at line ends, ligatures and capitals. A minus stays: -3.2 is not 3.2."""
    plain = unicodedata.normalize("NFKC", text).casefold()
    kept = []
    for at, char in enumerate(plain):
        if char in _HYPHENS:
            char = _MINUS if plain[at + 1 : at + 2].isdigit() else ""
        kept.append(char.strip())
    return "".join(kept)


def _parts(text: str) -> list[str]:
    return [part for word in text.split() if (part := letters(word))]


def _same(one: Marked, other: Marked) -> bool:
    return all(letters(one[part]) == letters(other[part]) for part in range(3))


class PaperWords:
    """The words of a paper, by page, each page read when it is needed."""

    def __init__(self, pages: int, words_of: Callable[[int], Sequence[str]]) -> None:
        self.pages = pages
        self.words_of = words_of
        self.file = ""  # as `file_version` gives it

    def read(self, place: Place) -> Marked | None:
        """The words at a place with those around them; None when there is no such place."""
        first_page, first_word, last_page, last_word = place
        if not 1 <= first_page <= last_page <= self.pages or min(first_word, last_word) < 0:
            return None
        if (first_page, first_word) > (last_page, last_word):
            return None
        if first_word >= len(self.words_of(first_page)):
            return None
        if last_word >= len(self.words_of(last_page)):
            return None
        words = [word for page in range(first_page, last_page + 1) for word in self.words_of(page)]
        end = len(words) - len(self.words_of(last_page)) + last_word + 1
        before, after = words[:first_word], words[end:]
        page = first_page - 1
        while len(before) < _AROUND and page >= 1:
            before = [*self.words_of(page), *before]
            page -= 1
        page = last_page + 1
        while len(after) < _AROUND and page <= self.pages:
            after = [*after, *self.words_of(page)]
            page += 1
        return Marked(
            " ".join(words[first_word:end]),
            " ".join(before[-_AROUND:]),
            " ".join(after[:_AROUND]),
        )

    @cached_property
    def _whole(
        self,
    ) -> tuple[str, list[str], list[tuple[int, int]], dict[int, int], dict[int, int]]:
        """All letters of the paper; its words and the place of each; and which word starts, and
        which ends, at a letter."""
        parts: list[str] = []
        places: list[tuple[int, int]] = []
        starts: dict[int, int] = {}
        ends: dict[int, int] = {}
        at = 0
        for page in range(1, self.pages + 1):
            for number, word in enumerate(self.words_of(page)):
                if part := letters(word):
                    starts[at] = len(parts)
                    at += len(part)
                    ends[at] = len(parts)
                    parts.append(part)
                    places.append((page, number))
        return "".join(parts), parts, places, starts, ends

    def mark(self, place: Place) -> Marked | None:
        """The words at a place, with all that is needed to find them again."""
        words = self.read(place)
        if words is None or not letters(words.text):
            return None
        return words._replace(alike=max(1, len(self._places_like(words))), version=self.version)

    def find(self, mark: Marked, kept: Place) -> Place | None:
        """Where the words of a mark are now. None when they are gone, or when no place, or more
        than one, has enough of the words that stood around them: never a guess."""
        there = self.read(kept)
        if there is not None and _same(there, mark):
            # A passage printed twice is the same in both places, so the look of it says nothing.
            if mark.alike == 1 or mark.version == self.version:  # the second reads all pages
                return kept
        found = self._places_like(mark)
        if len(found) < mark.alike or not found:
            return None
        if len(found) > 1 and found[0][0] - found[1][0] < _AHEAD:
            return None
        return found[0][1]

    @cached_property
    def version(self) -> str:
        pages = (" ".join(self.words_of(page)) for page in range(1, self.pages + 1))
        return hashlib.sha256("\f".join(pages).encode("utf-8", "replace")).hexdigest()

    def _places_like(self, mark: Marked) -> list[tuple[int, Place]]:
        """Where the words of a mark stand with enough of those around it, the likest first, each
        with how many of those are there."""
        wanted, before, after = letters(mark.text), _parts(mark.before), _parts(mark.after)
        whole, parts, places, starts, ends = self._whole
        words_before, words_after = Counter(before), Counter(after)
        enough = _ENOUGH if len(wanted) >= _FEW else _ENOUGH_FOR_FEW
        found: list[tuple[int, Place]] = []
        start = whole.find(wanted) if wanted else -1
        while start >= 0:
            first, last = starts.get(start), ends.get(start + len(wanted))
            if first is not None and last is not None:
                same = words_before & Counter(parts[max(0, first - len(before)) : first])
                same += words_after & Counter(parts[last + 1 : last + 1 + len(after)])
                if same.total() >= enough * (len(before) + len(after)):
                    found.append((same.total(), Place(*places[first], *places[last])))
            start = whole.find(wanted, start + 1)
        return sorted(found, key=lambda item: item[0], reverse=True)


def file_version(path: Path) -> str:
    """Another one when the file was replaced: words and places of two versions do not go together."""
    stat = path.stat()
    return f"{stat.st_mtime_ns}-{stat.st_size}"


# Whole papers, however long: with a limit on pages, one over it would be read again every time.
@lru_cache(maxsize=8)
def _pages_of(path: Path, _version: str) -> tuple[int, Callable[[int], tuple[str, ...]]]:
    return len(page_sizes(path)), cache(
        lambda number: tuple(word["text"] for word in page_words(path, number) or ())
    )


def paper_words(path: Path) -> PaperWords:
    """The words of a PDF, counted as `page_words` counts them."""
    version = file_version(path)
    words = PaperWords(*_pages_of(path, version))
    words.file = version
    return words


def place_now(row: Mapping[str, Any], words: PaperWords | None) -> Place | None:
    """Where the words of a kept highlight are now; None when they are not found."""
    marked = Marked(
        row["text"], row["text_before"], row["text_after"], row["alike"], row["version"]
    )
    try:
        return words.find(marked, Place(*(row[name] for name in Place._fields))) if words else None
    except (UnreadablePDFError, OSError):  # gone since it was opened
        return None
