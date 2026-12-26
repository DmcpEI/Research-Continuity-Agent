"""Words marked in a paper are found again, or said to be lost (step 66a-2)."""

from __future__ import annotations

import os
import random

from rca.extractors import marks
from rca.extractors.marks import Marked, PaperWords, Place, letters

rng = random.Random(7)
VOCABULARY = [f"{a}{b}{c}" for a in "bdgklm" for b in "aeiou" for c in ("n", "rst", "lk", "ps")]
PAGES = [[rng.choice(VOCABULARY) for _ in range(120)] for _ in range(4)]
MARK = Place(2, 40, 2, 47)
NEW = ["Some", "entirely", "new", "words", "of", "another", "kind"] * 10


def test_words_are_read_again_when_the_file_changes_and_only_then(tmp_path, monkeypatch) -> None:
    read: list[int] = []

    def words(path, number):
        read.append(number)
        return [{"text": text} for text in path.read_text().split()]

    monkeypatch.setattr(marks, "page_words", words)
    monkeypatch.setattr(marks, "page_sizes", lambda path: [(1.0, 1.0)] * 1500)
    path = tmp_path / "long.pdf"
    path.write_text("one")
    os.utime(path, ns=(1, 1))
    first = marks.paper_words(path)
    for _ in range(2):
        assert marks.paper_words(path).version == first.version
    assert len(read) == 1500  # also for more pages than a cache of pages would hold
    path.write_text("two")  # as long as before
    os.utime(path, ns=(2, 2))
    later = marks.paper_words(path)
    assert later.words_of(1) == ("two",)
    assert later.file != first.file


def paper(pages: list[list[str]]) -> PaperWords:
    return PaperWords(len(pages), lambda number: pages[number - 1])


def marked(place: Place = MARK, pages: list[list[str]] = PAGES) -> Marked:
    mark = paper(pages).mark(place)
    assert mark is not None
    return mark


def with_page(number: int, words: list[str], pages: list[list[str]] = PAGES) -> list[list[str]]:
    return [*pages[: number - 1], words, *pages[number:]]


def test_a_mark_holds_its_words_and_those_around_them_over_pages() -> None:
    mark = marked(Place(2, 118, 3, 1))
    assert mark.text == " ".join([*PAGES[1][118:], *PAGES[2][:2]])
    assert mark.before == " ".join(PAGES[1][88:118])
    assert mark.after == " ".join(PAGES[2][2:32])
    first = marked(Place(1, 0, 1, 0))
    assert (first.text, first.before) == (PAGES[0][0], "")


def test_no_mark_where_there_are_no_words() -> None:
    read = paper([["one", "two", "–"], []])
    for place in (
        *(Place(1, 0, 1, 3), Place(1, 1, 1, 0), Place(1, 3, 1, 3), Place(2, 0, 2, 0)),
        *(Place(0, 0, 1, 0), Place(3, 0, 3, 0), Place(1, 0, 3, 0), Place(1, -1, 1, 0)),
        Place(1, 2, 1, 2),  # a dash alone says nothing to look for
    ):
        assert read.mark(place) is None


def test_it_is_found_where_the_words_went() -> None:
    mark = marked()
    assert paper(PAGES).find(mark, MARK) == MARK
    assert paper([NEW, *PAGES]).find(mark, MARK) == Place(3, 40, 3, 47)
    # Words before it on the page, a hyphen at a line end, a ligature, capitals.
    page = [*NEW[:5], *PAGES[1]]
    page[45] = page[45].upper()
    page[46] = f"{page[46][:2]}-{page[46][2:]}"
    assert paper(with_page(2, page)).find(mark, MARK) == Place(2, 45, 2, 52)
    assert letters("e\ufb03-\u00ad cient") == "efficient"


def test_a_minus_is_not_a_hyphen() -> None:
    assert (
        letters("by -3.2")
        == letters("by \u22123.2")
        == letters("by \u20133.2")
        != letters("by 3.2")
    )
    assert letters("\u2212 x") != letters("x")
    page = [*PAGES[1]]
    page[43] = "-3.2"
    mark = marked(MARK, with_page(2, page))
    page = [*page]
    page[43] = "3.2"
    assert paper(with_page(2, page)).find(mark, MARK) is None


def test_the_likest_must_be_three_words_ahead_of_the_next() -> None:
    other = [*PAGES[1]]
    pages = [NEW, PAGES[1], other]
    mark = marked(MARK, [NEW, PAGES[1]])
    for changed, found in ((20, None), (21, None), (22, Place(2, 40, 2, 47))):
        other[changed] = "changed"
        assert paper(pages).find(mark, Place(1, 0, 1, 0)) == found


def test_it_is_lost_when_its_words_are_gone_or_changed() -> None:
    mark = marked()
    assert paper(with_page(2, NEW)).find(mark, MARK) is None
    changed = [*PAGES[1]]
    changed[43] = "different"
    assert paper(with_page(2, changed)).find(mark, MARK) is None
    assert paper([]).find(mark, MARK) is None


def test_the_same_words_elsewhere_are_not_it() -> None:
    word = Place(2, 40, 2, 40)
    pages = with_page(4, [*NEW, PAGES[1][40], *NEW])
    mark = marked(word, pages)
    # Its page is gone; the word stands on another one, also at the place the mark had.
    assert paper([pages[0], NEW, *pages[2:]]).find(mark, word) is None
    at_its_place = [*NEW[:40], PAGES[1][40], *NEW]
    assert paper([pages[0], at_its_place, *pages[2:]]).find(mark, word) is None
    # Part of a longer word is not the word.
    for longer in (f"x{PAGES[1][40]}", f"{PAGES[1][40]}y"):
        inside = [*PAGES[1][:40], longer, *PAGES[1][41:]]
        assert paper([PAGES[0], inside, *PAGES[2:]]).find(marked(word), word) is None


def test_of_a_passage_printed_twice_neither_is_guessed() -> None:
    pages = [PAGES[0], PAGES[1], PAGES[2], PAGES[1]]
    mark = marked(MARK, pages)
    assert mark.alike == 2
    assert paper(pages).find(mark, MARK) == MARK
    assert paper([NEW, *pages]).find(mark, MARK) is None  # both are there, and look the same
    assert paper([PAGES[0], NEW, PAGES[2], PAGES[1]]).find(mark, MARK) is None  # one of them went
    # The other one comes to stand where the mark was, with the same words around it.
    assert paper([PAGES[2], PAGES[1], NEW]).find(mark, MARK) is None


def test_a_few_changed_words_around_it_do_not_lose_it() -> None:
    page = [*PAGES[1]]
    page[36] = page[52] = "changed"
    assert paper([NEW, *with_page(2, page)]).find(marked(), MARK) == Place(3, 40, 3, 47)
    # At a page end that got another neighbour, one side of it is new.
    last, few = Place(2, 105, 2, 119), Place(2, 118, 2, 119)
    pages = [PAGES[0], PAGES[1], NEW]
    assert paper(pages).find(marked(last), Place(1, 0, 1, 0)) == last
    assert paper(pages).find(marked(few), Place(1, 0, 1, 0)) is None  # too few to be sure
