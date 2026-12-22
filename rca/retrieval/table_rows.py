"""Column names for table rows whose header is in a passage before.

Passages are cut by length, so a table's later rows can stand in a passage without its header, and
a reader cannot tell which number is under which name. The header is looked up in the passages
before, and each name is put beside its number: given only the header line, the model miscounts the
columns of a wide table. Unless the header has exactly one name per column, all different, the text
stays as it was: a wrong name is worse than a missing one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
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
_SENTENCE = re.compile(r"[a-z]{3,}\.$|,(\s|$)")
# No name of a number column: a word of a sentence, or a name for words (then a column is missing or
# split, and the names after it are out of step)
_NO_NAME = re.compile(
    r"(the|are|was|were|than|and|does|not|to|in|of|on|with|for|that|this|we|from|by|more|which|when)"
    r"|(method|model|data|dataset|backbone|type|task|name|split|metric|venue|language|modality|encoder"
    r"|decoder|llm)s?",
    re.IGNORECASE,
)
_UNIT = re.compile(r"[↑↓]|\([^()\s]*\)")  # "PSNR ↑", "Acc (%)": part of the name before it


class _Line(NamedTuple):
    start: int
    text: str
    cells: list[tuple[int, int]]  # the numbers the line ends with, as offsets in it


def with_column_names(text: str, before: Iterable[str]) -> str | None:
    """`text` with the names of its first rows' columns beside their numbers ("ModelA: PSNR = 21.1,
    SSIM = 0.81"), or None when it starts no table, has the header itself, or the header is unclear.

    `before` gives the passages before it, nearest first; only as many as needed are taken."""
    if _first_row(_lines(text), 0) is None:
        return None
    whole, at = text, 0
    for _, previous in zip(range(MAX_BACK), before):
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
        lines = _lines(whole)
        names, rows, look_further = _table_over(lines, at)
        if names:
            shown = "\n".join(
                _named(line, names) if index in rows else line.text[max(0, at - line.start) :]
                for index, line in enumerate(lines)
                if line.start + len(line.text) >= at
            )
            return shown if len(shown) <= MAX_SHOWN else None
        if not look_further:
            return None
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


def _table_over(lines: list[_Line], at: int) -> tuple[list[str], set[int], bool]:
    """(column names, the rows from `at` on, False), or ([], set(), whether the header can still
    be further up than these lines)."""
    nothing: tuple[list[str], set[int], bool] = ([], set(), False)
    first = _first_row(lines, at)
    if first is None:
        return nothing
    count = len(lines[first].cells)
    below, gap = {first}, 0
    for index in range(first + 1, len(lines)):
        if len(lines[index].cells) == count:
            below.add(index)
            gap = 0
            continue
        gap += 1
        text = lines[index].text
        if gap > _MAX_GAP or _CAPTION.match(text) or _names(lines[index], count):
            break
    above, gap = 0, 0
    for index in range(first - 1, -1, -1):
        line = lines[index]
        if len(line.cells) == count:
            above += 1
            gap = 0
        elif names := _names(line, count):
            enough = line.start < at and above + len(below) >= 3
            values = sum(_has_values(_row_name(lines[row]).split()) for row in below)
            return (names, below, False) if enough and 2 * values <= len(below) else nothing
        else:
            gap += 1
            if gap > _MAX_GAP or _CAPTION.match(line.text):
                return nothing
    return [], set(), True


def _names(line: _Line, count: int) -> list[str]:
    """The names of `count` number columns if the line is a header with one for each and one for the
    rows, all different; else nothing."""
    if line.text.startswith("Columns: "):  # rebuilt by rca/extractors/table_headers.py
        names = [name.strip() for name in line.text[9:].split("|")]
    elif not _ROW_LABEL.match(line.text) or _SENTENCE.search(line.text):
        return []
    else:
        names = []
        for word in line.text.split():
            if names and _UNIT.fullmatch(word):
                names[-1] += f" {word}"
            else:
                names.append(word)
    fits = len(set(names)) == len(names) == count + 1
    return names[1:] if fits and all(map(_is_name, names[1:])) else []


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
