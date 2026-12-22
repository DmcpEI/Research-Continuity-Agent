"""Rebuild a table's stacked header as one line, from where its words sit on the page.

PDF text keeps a table's rows on their own lines but breaks a header of several lines apart
("Overall" / "SR" / "Partial" / "SR"), so a reader cannot tell which number is under which name.
A wrong header is worse than a broken one: a column without a name, two equal names or a group name
that could cover different columns leave the text as it was. How often it is still wrong is
measured in docs/EVAL.md, "Tables with stacked headers".
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import NamedTuple

Box = tuple[float, float, float, float]  # left, bottom, right, top (PDF units, y grows upwards)
Rule = tuple[float, float, float]  # left, right, y of a horizontal line drawn on the page
CharBox = Callable[[int], Box]


class _Word(NamedTuple):
    text: str
    start: int
    end: int


class _Placed(NamedTuple):
    text: str
    box: Box
    start: int


class _Span(NamedTuple):
    text: str
    low: int
    high: int
    ruled: bool


MAX_LINE = 600  # characters: half a chunk; a wider table's line would crowd out its rows
_MAX_ROWS = 12  # rows read to place the columns

_NUMBER = re.compile(
    r"[+\-−–]?\$?\d[\d.,]*(?:/\d[\d.]*)?(?:%|[xX×kKMBs])?[*†‡]?"
    r"|[-–—✓✗×]|[\d.]+%?[±↑↓][\d.]+%?|[\d.]+%?→[\d.]+%?"
)
# "± 0.6", "(+50%)", "%": belongs to the number before it
_AFTER_NUMBER = re.compile(r"±.*|\([^)]*\)|\(?[+\-−±]?[\d.]+%?\)|[↑↓%]")
_CAPTION = re.compile(
    r"\s*(?:(?:table|tab\.|fig\.|figure|algorithm)\s*[\dIVX]|\([a-z]\)\s)", re.IGNORECASE
)
# A value among a row's name: "80.0(-10.8)", "n/a", the slash of "12.1 / 3"
_MISSED = re.compile(r"[-−–]?\d+\.\d|/$|n/?a$", re.IGNORECASE)
_DATA = re.compile(r"\d\.\d{2}|\d[±↑↓]\d|^[<>=±]$|.%$|^n/?a$", re.IGNORECASE)


class TableHeader(NamedTuple):
    at: int  # where the new line goes: in place of the old header's last line
    line: str  # "Columns: ..."
    replaced: list[tuple[int, int]]  # the header's old lines, whose every word is in the new one


def with_table_headers(text: str, char_box: CharBox, page_rules: Callable[[], list[Rule]]) -> str:
    """The page's text with each stacked header as one line, in the place of the broken one.

    The broken header goes: with both there, the model still read the broken one."""
    for header in reversed(table_headers(text, char_box, page_rules)):
        text = f"{text[: header.at]}{header.line}\n{text[header.at :]}"
        for start, end in reversed(header.replaced):
            text = text[:start] + text[end:]
    return text


def table_headers(
    text: str, char_box: CharBox, page_rules: Callable[[], list[Rule]]
) -> list[TableHeader]:
    """The headers to rebuild, in text order.

    char_box(i) is the box of text[i]. page_rules is only called on a page with a table: listing
    the shapes of a page full of plots is slow."""
    lines: list[list[_Word]] = []
    starts, position = [], 0
    for line in text.split("\n"):
        starts.append(position)
        lines.append(
            [
                _Word(m.group(), position + m.start(), position + m.end())
                for m in re.finditer(r"\S+", line)
            ]
        )
        position += len(line) + 1
    numbers = [_number_cells(line) for line in lines]
    rules = None
    found, first = [], 0
    while first < len(lines):
        count, last = len(numbers[first]), first
        while count >= 2 and last < len(lines) and len(numbers[last]) == count:
            last += 1
        if last - first < 2:
            first += 1
            continue
        header = _header_lines(lines, numbers, first, count)
        if header and rules is None:
            rules = page_rules()
        rows = range(first, min(last, first + _MAX_ROWS))
        rebuilt = header and _columns(
            [word for line in header for word in line],
            [lines[r] for r in rows],
            [numbers[r] for r in rows],
            char_box,
            rules,
        )
        if rebuilt and len(rebuilt[0]) <= MAX_LINE:
            columns, used = rebuilt
            above = range(first - len(header), first)
            replaced = [
                (starts[r], starts[r + 1]) for r in above if all(w.start in used for w in lines[r])
            ]
            # Not above the first row counted: rows with an empty cell may stand before it.
            at = replaced[-1][1] if replaced else starts[first]
            found.append(TableHeader(at, columns, replaced))
        first = last
    return found


def _number_cells(words: list[_Word]) -> list[tuple[int, int]]:
    """The numbers a line ends with, as (start, end) offsets."""
    joined: list[_Word] = []
    for word in words:  # "0 → 15" is one cell
        if joined and (word.text == "→" or joined[-1].text.endswith("→")):
            joined[-1] = _Word(joined[-1].text + word.text, joined[-1].start, word.end)
        else:
            joined.append(word)
    cells: list[tuple[int, int]] = []
    end = None
    for index in range(len(joined) - 1, -1, -1):
        word = joined[index]
        if _AFTER_NUMBER.fullmatch(word.text) or (index and joined[index - 1].text == "±"):
            end = end or word.end
        elif _NUMBER.fullmatch(word.text):
            cells.append((word.start, end or word.end))
            end = None
        else:
            break
    return cells[::-1]


def _header_lines(
    lines: list[list[_Word]], numbers: list[list[tuple[int, int]]], first: int, count: int
) -> list[list[_Word]]:
    """The lines above the first row that can be its header: no prose, caption or other row."""
    header: list[list[_Word]] = []
    for index in range(first - 1, max(-1, first - 12), -1):
        line = " ".join(word.text for word in lines[index])
        if (
            not line
            or _CAPTION.match(line)
            or len(numbers[index]) >= max(2, count - 1)
            or len(lines[index]) > 2 * count + 8
            or re.search(r"[a-z]{3,}\.$", line)
        ):
            break
        header.insert(0, lines[index])
    return header


def _joined(rules: Iterable[Rule]) -> list[Rule]:
    """Rules drawn in pieces (one per cell) as one."""
    out: list[Rule] = []
    for left, right, y in sorted(rules, key=lambda rule: (round(rule[2]), rule[0])):
        if out and abs(out[-1][2] - y) < 1.2 and left - out[-1][1] < 3:
            out[-1] = (out[-1][0], max(right, out[-1][1]), y)
        else:
            out.append((left, right, y))
    return out


def _extent(start: int, end: int, char_box: CharBox) -> Box | None:
    boxes = [box for box in map(char_box, range(start, end)) if box[2] > box[0]]
    if not boxes:
        return None
    left, bottom, right, top = zip(*boxes)
    return min(left), min(bottom), max(right), max(top)


def _columns(
    header: list[_Word],
    rows: list[list[_Word]],
    numbers: list[list[tuple[int, int]]],
    char_box: CharBox,
    rules: list[Rule],
) -> tuple[str, set[int]] | None:
    """The rebuilt header line, and where the words in it start in the text."""
    cells = [[_extent(start, end, char_box) for start, end in row] for row in numbers]
    if any(cell is None for row in cells for cell in row):
        return None
    tops = [row[0][3] for row in cells]
    columns = [(min(c[0] for c in cs), max(c[2] for c in cs)) for cs in zip(*cells)]
    before = [[w.text for w in row if w.start < n[0][0]] for row, n in zip(rows, numbers)]
    if 2 * sum(_has_values(texts) for texts in before) > len(rows):
        return None  # a column the number pattern missed, or a second table beside this one
    size = cells[0][0][3] - cells[0][0][1]
    reach = max((tops[0] - tops[-1]) / (len(tops) - 1), size)
    row_starts = [_extent(row[0].start, row[0].end, char_box) for row in rows]
    table_left = min([columns[0][0], *(box[0] for box in row_starts if box)])
    floor = tops[0] - size / 2

    placed = [
        _Placed(w.text, box, w.start) for w in header if (box := _extent(w.start, w.end, char_box))
    ]
    placed = [w for w in placed if floor < w.box[1] < tops[0] + 7 * reach]
    if any(
        w.box[0] < table_left - 2 * size or w.box[2] > columns[-1][1] + 3 * size for w in placed
    ):
        return None
    # A table has a rule across it above its rows; figure text and continued rows have none.
    across = [
        y
        for left, right, y in _joined(rules)
        if left < table_left + 3 * size
        and right > columns[-1][0]
        and floor < y < tops[0] + 9 * reach
    ]
    if not placed:
        return None
    below = [sum(y < w.box[1] + 0.2 * size for y in across) for w in placed]
    zones = sorted(set(below), reverse=True)
    # Words above the top rule are a caption, unless no rule stands above the header. Words below
    # the header's own rule are a section heading ("Image VLM"). Without a rule below them, they
    # may as well be rows the number pattern missed ("Epochs 1E-3 All").
    zone = zones[1] if len(zones) > 1 and zones[0] == len(across) else zones[0]
    if not zone:
        return None
    placed = [w for w, n in zip(placed, below) if n == zone]
    if any(_DATA.search(w.text) for w in placed):
        return None
    if sum(bool(re.fullmatch(r"\d+\.\d+", w.text)) for w in placed) > 1:
        return None  # rows the number pattern missed ("20 FAIL 17.2"); one is a name ("Llama 3.1")
    if any(w.box[3] - w.box[1] > max(2.5 * size, w.box[2] - w.box[0]) for w in placed):
        return None  # vertical text

    levels: list[tuple[float, list[_Placed]]] = []
    for word in sorted(placed, key=lambda w: -(w.box[1] + w.box[3])):
        middle = (word.box[1] + word.box[3]) / 2
        if levels and levels[-1][0] - middle < 0.6 * size:
            levels[-1][1].append(word)
        else:
            levels.append((middle, [word]))
    if len(levels) < 2:
        return None  # a one-line header is already right
    group_rules = [
        rule
        for rule in rules
        if rule[2] > floor
        and rule[1] - rule[0] < 0.9 * (columns[-1][1] - table_left)
        and abs(rule[2] - min(across)) > 1.2  # a piece of the rule under the header
    ]
    named = _named([words for _, words in levels], columns, group_rules, size)
    if not named:
        return None
    row_name, labels = named
    # Without text before the first number, that number is the first column.
    first = [row_name or "(row)"] if row_name or any(before) else []
    return "Columns: " + " | ".join(first + labels), {w.start for w in placed}


def _has_values(row_name: list[str]) -> bool:
    numbers = sum(text.isdigit() for text in row_name)
    return numbers > 1 or any(_MISSED.match(text) for text in row_name)


def _phrases(words: list[_Placed], size: float) -> list[_Placed]:
    out: list[_Placed] = []
    for text, box, start in sorted(words, key=lambda w: w.box[0]):
        if out and box[0] - out[-1].box[2] < 0.75 * size:
            last = out[-1]
            joined = (
                last.box[0],
                min(last.box[1], box[1]),
                max(last.box[2], box[2]),
                max(last.box[3], box[3]),
            )
            out[-1] = _Placed(f"{last.text} {text}", joined, last.start)
        else:
            out.append(_Placed(text, box, start))
    return out


def _named(
    levels: list[list[_Placed]],
    columns: list[tuple[float, float]],
    rules: list[Rule],
    size: float,
) -> tuple[str, list[str]] | None:
    """The name over the row names, and each column's name."""
    count = len(columns)
    names: list[list[str]] = [[] for _ in columns]
    group_names: list[list[str]] = [[] for _ in columns]
    depths: list[list[int]] = [[] for _ in columns]
    row_names: list[str] = []
    alone: list[tuple[int, int]] = []
    groups: list[tuple[int, int]] = []
    over = [
        [d for d, level in enumerate(levels) if any(_overlap(w.box, column) for w in level)]
        for column in columns
    ]
    for depth, level in enumerate(levels):
        spans: list[_Span] = []
        middles: list[float] = []
        bottom = min(w.box[1] for w in level)
        for text, box, _ in _phrases(level, size):
            if box[2] <= columns[0][0]:
                row_names.append(text)
                continue
            under = _under_rule(box, bottom, columns, rules, size)
            hit = under or _columns_at(box, columns)
            if not hit:
                return None
            if len(hit) > 1 and not under:
                if box[0] < columns[0][0] - 2 * size:
                    return None  # starts over the row names: a heading, not a group's name
                if _two_names(box, level, columns[hit[0]], columns[hit[-1]], size):
                    return None
            spans.append(_Span(text, hit[0], hit[-1], bool(under)))
            middles.append((box[0] + box[2]) / 2)
        if any(a.high >= b.low for a, b in zip(spans, spans[1:])):
            return None
        for index, span in enumerate(spans):
            if span.low < span.high and not span.ruled:
                low = spans[index - 1].high + 1 if index else 0
                high = spans[index + 1].low - 1 if index + 1 < len(spans) else count - 1
                span = _widened(span, middles[index], low, high, columns, over, depth)
                if span is None:
                    return None
                spans[index] = span
            for column in range(span.low, span.high + 1):
                depths[column].append(depth)
                if span.low < span.high:
                    group_names[column].insert(0, span.text)
                    groups.append((column, depth))
                else:
                    names[column].append(span.text)
            if span.low == span.high and not span.ruled:
                alone.append((span.low, depth))
    # A group has names beneath it; without one it is two names that nearly touch ("DINO-I CLIP-T").
    if any(depths[column][-1] == depth for column, depth in groups):
        return None
    # A name over one column, beside columns named only on the lines below, may be a group's name.
    for column, depth in alone:
        beside = [depths[c] for c in (column - 1, column + 1) if 0 <= c < count and depths[c]]
        last = depths[column][-1]
        if last > depth and any(d[0] > depth and d[-1] == last for d in beside):
            return None
    # A column's own name first, then its groups from the nearest up: with the group first, the
    # model mixed up columns whose names began alike.
    labels = [" ".join(own + above) for own, above in zip(names, group_names)]
    if len(set(labels)) < count or not all(re.search(r"\w", label) for label in labels):
        return None
    if len(row_names) > 8:
        return None  # two tables side by side
    return " ".join(row_names), labels


def _two_names(
    name: Box, words: list[_Placed], a: tuple[float, float], b: tuple[float, float], size: float
) -> bool:
    """Whether a name over columns a to b is two that nearly touch ("MAC Acc"): each part is
    centred on its own column, where the parts of a group's name ("Success Rate") are not."""
    inside = sorted(w.box for w in words if name[0] <= w.box[0] and w.box[2] <= name[2])
    return any(
        abs((name[0] + left[2]) / 2 - _centre(a)) < 0.25 * size
        and abs((right[0] + name[2]) / 2 - _centre(b)) < 0.25 * size
        for left, right in zip(inside, inside[1:])
    )


def _overlap(box: Box, column: tuple[float, float]) -> bool:
    return min(box[2], column[1]) > max(box[0], column[0])


def _centre(column: tuple[float, float]) -> float:
    return (column[0] + column[1]) / 2


def _under_rule(
    box: Box,
    bottom: float,
    columns: list[tuple[float, float]],
    rules: list[Rule],
    size: float,
) -> list[int]:
    """The columns under the thin rule drawn below a group's name, if there is one."""
    for left, right, y in rules:
        if 0 <= bottom - y < size and left - size < box[0] and box[2] < right + size:
            return [
                index
                for index, column in enumerate(columns)
                if left - size / 2 <= _centre(column) <= right + size / 2
            ]
    return []


def _columns_at(box: Box, columns: list[tuple[float, float]]) -> list[int]:
    """The columns a name stands over; beside all of them, the two it is centred on or the nearest."""
    hit = [index for index, column in enumerate(columns) if _overlap(box, column)]
    if hit:
        return hit
    middle, centres = (box[0] + box[2]) / 2, [_centre(column) for column in columns]
    for index, (a, b) in enumerate(zip(centres, centres[1:])):
        if a < middle < b and abs((a + b) / 2 - middle) < 0.2 * (b - a):
            return [index, index + 1]
    return [min(range(len(columns)), key=lambda index: abs(centres[index] - middle))]


def _widened(
    span: _Span,
    middle: float,
    low: int,
    high: int,
    columns: list[tuple[float, float]],
    over: list[list[int]],
    depth: int,
) -> _Span | None:
    """The columns a group's name covers: the widest run within low..high it is centred over.

    Either only columns named on the group's own bottom line ("MNLI" over two of ten), or any
    columns named below it (a title over groups). None when both fit and differ: real tables are
    split on which is right."""
    centres = [_centre(column) for column in columns]
    tolerance = 0.3 * min(b - a for a, b in zip(centres, centres[1:]))

    def widest(free: Callable[[list[int]], bool]) -> tuple[int, int] | None:
        fits = [
            (b - a, -a, a, b)
            for a in range(low, span.low + 1)
            for b in range(span.high, high + 1)
            if abs((columns[a][0] + columns[b][1]) / 2 - middle) <= tolerance
            and all(free(over[c]) for c in (*range(a, span.low), *range(span.high + 1, b + 1)))
        ]
        return max(fits)[2:] if fits else None

    narrow = widest(lambda lines: lines == over[span.low][-1:])
    broad = widest(lambda lines: bool(lines) and lines[0] > depth)
    chosen = narrow if narrow == broad else None if narrow else broad
    if chosen:
        a, b = chosen
        off = abs((columns[a][0] + columns[b][1]) / 2 - middle)
        beside = [c for c in (a - 1, b + 1) if low <= c <= high and over[c] and over[c][0] > depth]
        if beside and off > tolerance / 3:
            return None  # not quite centred, and the next column has no name on this line
    return chosen and span._replace(low=chosen[0], high=chosen[1])
