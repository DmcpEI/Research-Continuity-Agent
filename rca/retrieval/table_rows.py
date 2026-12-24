"""Column names beside the numbers of a table's rows.

A small model that reads "ModelA 21.1 0.81" under a header miscounts the columns of a wide table, and
a table's later rows can stand in a passage without the header, because passages are cut by length.
So each number gets its name, from the header in the passage or in one of the passages before.
Unless the header has exactly one name per column, all different, the text stays as it was: a wrong
name is worse than a missing one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import islice
from typing import NamedTuple

from rca.extractors.table_headers import _CAPTION, _has_values, _number_cells, _Word

MAX_BACK = 3  # passages read before giving up: a table of about a hundred rows
MAX_SHOWN = 3600  # characters, three passages: more would crowd out the other passages
_MAX_OVERLAP = 1000  # characters two passages can share (chunk_overlap, 150 by default)
_MIN_OVERLAP = 10  # fewer is chance: "0.12" before "29.10"
_MAX_GAP = 2  # lines that are no row (a group's name) inside a table

# What a header says over the rows' own names. Without one the first name may belong to the first
# number, and any line with the right number of words would do: "Isomap LLE t-SNE MDS".
_ROW_LABEL = re.compile(
    r"(method|model|approach|algorithm|system|network|architecture|backbone|baseline|variant|version"
    r"|configuration|config|setting|strategy|strategie|technique|component|module|ablation|dataset"
    r"|data|benchmark|corpus|task|domain|language|split|subset|scene|scenario|category|categorie"
    r"|class|classe|type|group|name|label|topic|feature|parameter|metric|measure|author|detector"
    r"|classifier|attack|loss)s?\b",
    re.IGNORECASE,
)
# A sentence, a line such as "Task: Captioning", or arrows in front of their names ("Method ↑ PCC ↓ MAE")
_NO_HEADER = re.compile(r"[a-z]{3,}\.$|,(\s|$)|^\S+:|^\S+ [↑↓]")
# No name of a number column: a word of a sentence, or a name for words (then a column is missing or
# split, and the names after it are out of step)
_NO_NAME = re.compile(
    r"(the|are|was|were|than|and|does|not|to|in|of|on|with|for|that|this|we|from|by|more|which|when"
    r"|per|under)"
    r"|(method|model|data|dataset|backbone|type|task|name|split|metric|venue|language|modality|encoder"
    r"|decoder|llm|setting|rate|change|length)s?",
    re.IGNORECASE,
)
_UNIT = re.compile(r"[↑↓]|\([^()\s]*\)")  # "PSNR ↑", "Acc (%)": part of the name before it


class _Line(NamedTuple):
    start: int
    text: str
    cells: list[tuple[int, int]]  # the numbers the line ends with, as offsets in it


def with_column_names(text: str, before: Iterable[str]) -> str | None:
    """`text` with the names of its tables' columns beside their numbers ("ModelA: PSNR = 21.1,
    SSIM = 0.81"), or None when no row has a clear header.

    `before` gives the passages before it, nearest first; they are only read while the first rows
    have no header."""
    whole, at = text, 0
    passages = islice(before, MAX_BACK)
    while True:
        lines = _lines(whole)
        names = _names_of_rows(lines)
        first = _first_row(lines, at)
        if first is None:
            return None
        previous = None if first in names else next(passages, None)
        if previous is None:
            break
        shared = next(
            (
                n
                for n in range(min(len(whole), _MAX_OVERLAP), _MIN_OVERLAP - 1, -1)
                if previous.endswith(whole[:n])
            ),
            0,
        )
        above = previous[: len(previous) - shared] if shared else previous + "\n"
        whole, at = above + whole, at + len(above)
    names = {row: named for row, named in names.items() if lines[row].start >= at}
    while names:
        shown = "\n".join(
            _named(line, names[index]) if index in names else line.text[max(0, at - line.start) :]
            for index, line in enumerate(lines)
            if line.start + len(line.text) >= at
        )
        if len(shown) <= MAX_SHOWN:
            return shown
        last = names[max(names)]  # too long: the last table keeps its bare numbers
        names = {row: named for row, named in names.items() if named is not last}
    return None


def _lines(text: str) -> list[_Line]:
    lines, start = [], 0
    for line in text.split("\n"):
        words = [_Word(m.group(), m.start(), m.end()) for m in re.finditer(r"\S+", line)]
        lines.append(_Line(start, line, _number_cells(words)))
        start += len(line) + 1
    return lines


def _first_row(lines: list[_Line], at: int) -> int | None:
    """The first row at or after `at`; of the next few, one that another has as many cells as."""
    near = [i for i, line in enumerate(lines) if line.start >= at and len(line.cells) >= 2][:6]
    return next(
        (i for i, j in zip(near, near[1:]) if len(lines[i].cells) == len(lines[j].cells)),
        near[0] if near else None,
    )


def _names_of_rows(lines: list[_Line]) -> dict[int, list[str]]:
    """The names of the number columns, for each row under a header that has one for each."""
    found: dict[int, list[str]] = {}
    for start, header in enumerate(lines):
        names = _names(header)
        if not names:
            continue
        rows, gap = [], 0
        for index in range(start + 1, len(lines)):
            line = lines[index]
            if len(line.cells) == len(names):
                rows.append(index)
                gap = 0
                continue
            gap += 1
            if (
                gap > _MAX_GAP
                or _CAPTION.match(line.text)
                or _names(line)
                or _second_header(line, len(names))
            ):
                break
        values = sum(_has_values(_row_name(lines[row]).split()) for row in rows)
        if len(rows) >= 3 and 2 * values <= len(rows):
            found.update(dict.fromkeys(rows, names))
    return found


def _names(line: _Line) -> list[str]:
    """The names of the number columns if the line is a header with one for each and one for the
    rows, all different; else nothing."""
    if line.text.startswith("Columns: "):  # rebuilt by rca/extractors/table_headers.py
        names = [name.strip() for name in line.text[9:].split("|")]
    elif not _ROW_LABEL.match(line.text) or _NO_HEADER.search(line.text):
        return []
    else:
        names = _words(line)
    row = len(line.cells) == len(names) - 1  # "Parameters 7.5M 8M 11.5M"
    clear = len(names) >= 3 and len(set(names)) == len(names) and not row
    return names[1:] if clear and all(map(_is_name, names[1:])) else []


def _words(line: _Line) -> list[str]:
    """The words of a line, each with the arrow or unit after it."""
    words: list[str] = []
    for word in line.text.split():
        if words and _UNIT.fullmatch(word):
            words[-1] += f" {word}"
        else:
            words.append(word)
    return words


def _second_header(line: _Line, count: int) -> bool:
    """Whether a line that is no row has one word per number column: then the header above it is
    the upper half of one, or the rows below are another table's."""
    words = _words(line)
    return len(words) == count and all(re.search(r"[^\W\d_]", word) for word in words)


def _is_name(name: str) -> bool:
    return (
        re.search(r"[^\W\d_]", name) is not None
        and not _NO_NAME.fullmatch(name)
        and name.count("(") == name.count(")")
    )


def _row_name(line: _Line) -> str:
    return line.text[: line.cells[0][0]].strip()


def _named(line: _Line, names: list[str]) -> str:
    row = _row_name(line)
    values = ", ".join(f"{name} = {line.text[a:b]}" for name, (a, b) in zip(names, line.cells))
    return f"{row}: {values}" if row else values
