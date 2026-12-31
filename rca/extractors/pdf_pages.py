"""Pages of a PDF as pictures, and where on them a passage stands."""

from __future__ import annotations

import ctypes
import re
import struct
import unicodedata
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from rca.extractors.pdf_extractor import (
    PDFIUM_LOCK,
    UnreadablePDFError,
    clean_page_text,
    word_places,
)
from rca.extractors.pdf_visible import page_text, visible_text

_LONGEST_SIDE = 3400  # a poster would otherwise take hundreds of megabytes
_SEED = 24
_LINE_END_HYPHEN = re.compile("[\ufffe\x02]")
_AROUND_A_WORD = ".,;:!?()[]\"'“”‘’"
# PDFium gives places in whole device units, so the page is mapped to a fine grid.
_GRID = 100_000


@contextmanager
def _open(path: Path) -> Iterator[Any]:
    import pypdfium2 as pdfium

    data = path.read_bytes()
    with PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            raise UnreadablePDFError(path.name, encrypted=b"/Encrypt" in data) from exc
        try:
            yield document
        finally:
            document.close()


def _png(width: int, height: int, stride: int, rgb: bytes) -> bytes:
    def part(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    # Filter 0 before each row; the bitmap's rows may be padded.
    rows = b"".join(b"\0" + rgb[y * stride : y * stride + width * 3] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", header)
        + part(b"IDAT", zlib.compress(rows, 3))
        + part(b"IEND", b"")
    )


def _sizes(document: Any) -> list[dict[str, float]]:
    """The size of every page. A damaged one keeps its place, as big as a letter page, so that the
    others can be read."""
    import pypdfium2 as pdfium

    sizes = []
    for index in range(len(document)):
        try:
            width, height = document.get_page_size(index)
        except pdfium.PdfiumError:
            width, height = 612.0, 792.0
        sizes.append({"width": width, "height": height})
    return sizes


def page_sizes(path: Path) -> list[dict[str, float]]:
    """The width and height of every page, in points."""
    with _open(path) as document:
        return _sizes(document)


def page_png(path: Path, number: int, scale: float = 2) -> bytes | None:
    """Page `number` (from 1) as a PNG with `scale` picture points per PDF point; None when the
    PDF has no such page or cannot show it."""
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    with _open(path) as document:
        if not 1 <= number <= len(document):
            return None
        try:
            page = document[number - 1]
            scale = min(scale, _LONGEST_SIDE / max(*page.get_size(), 1))
            bitmap = page.render(
                scale=scale, rev_byteorder=True, force_bitmap_format=raw.FPDFBitmap_BGR
            )
        except pdfium.PdfiumError:
            return None
        size = (bitmap.width, bitmap.height, bitmap.stride)
        pixels = bytes(bitmap.buffer)
        bitmap.close()  # while the lock is held, not when Python gets to it
    return _png(*size, pixels)


def _key(text: str) -> tuple[str, list[int]]:
    """The letters and digits of a text, and the place each came from.

    Spacing, hyphens at line ends and punctuation differ between readings of one PDF; the
    letters do not.
    """
    letters: list[str] = []
    places: list[int] = []
    for place, char in enumerate(text):
        for letter in (
            unicodedata.normalize("NFKC", char).casefold() if char > "\x7f" else char.lower()
        ):
            if letter.isalnum():
                letters.append(letter)
                places.append(place)
    return "".join(letters), places


def _stretch(wanted: str, key: str) -> tuple[int, int, int] | None:
    """(start, end, letters matched) of the part of `key` that holds `wanted`, or part of it.

    Whole if possible; otherwise by short pieces at the same distance from each other, so a few
    different letters, a rebuilt table header or a page end do not lose the rest.
    """
    if len(wanted) < _SEED // 2:
        return None
    start = key.find(wanted)
    if start >= 0:
        return start, start + len(wanted), len(wanted)
    hits = []
    for offset in range(0, len(wanted) - _SEED + 1, _SEED // 2):
        place = key.find(wanted[offset : offset + _SEED])
        if place >= 0:
            hits.append((place - offset, place))
    if not hits:
        return None
    shifts = sorted(shift for shift, _place in hits)
    middle = shifts[len(shifts) // 2]
    near = [place for shift, place in hits if abs(shift - middle) <= 200]
    return min(near), max(near) + _SEED, min(len(near) * _SEED // 2, len(wanted))


def parts_holding(wanted: str, parts: Sequence[str], limit: int) -> list[int]:
    """Which of the parts of a text hold `wanted`, or a good piece of it, in the order they stand."""
    key = _key(wanted)[0]
    held = {
        index: place[2]
        for index, part in enumerate(parts)
        if (place := _stretch(key, _key(part)[0])) is not None
    }
    # A few words that also stand elsewhere are not it.
    best = sorted(held, key=held.__getitem__, reverse=True)[:limit]
    return sorted(index for index in best if held[index] * 4 >= held[best[0]])


def _without_echoes(
    parts: dict[int, tuple[int, int, int]], length: int
) -> dict[int, tuple[int, int]]:
    """The places on each page, or none when they hold less than half of the text.

    A page that holds nearly all of it is the only one: a few of its words on the next page are
    other text.
    """
    if not parts or sum(part[2] for part in parts.values()) < 0.5 * length:
        return {}
    most = max(parts, key=lambda index: parts[index][2])
    kept = [most] if parts[most][2] >= 0.85 * length else parts
    return {index: parts[index][:2] for index in kept}


def _placer(page: Any) -> Callable[[tuple[float, float, float, float]], dict[str, float] | None]:
    """Turns a rectangle of the text (left, bottom, right, top) into a box in fractions of the page
    as it is shown; None when it is outside."""
    from pypdfium2 import raw

    def shown(x: float, y: float) -> tuple[float, float]:
        across, down = ctypes.c_int(), ctypes.c_int()
        # Knows the page's rotation and crop box, which the text's own places do not.
        raw.FPDF_PageToDevice(page, 0, 0, _GRID, _GRID, 0, x, y, across, down)
        return across.value / _GRID, down.value / _GRID

    def place(rect: tuple[float, float, float, float]) -> dict[str, float] | None:
        left, bottom, right, top = rect
        (x1, y1), (x2, y2) = shown(left, bottom), shown(right, top)
        x1, x2 = sorted((min(max(x1, 0), 1), min(max(x2, 0), 1)))
        y1, y2 = sorted((min(max(y1, 0), 1), min(max(y2, 0), 1)))
        if x2 > x1 and y2 > y1:
            return {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1}
        return None

    return place


def _boxes(page: Any, text_page: Any, first: int, last: int) -> list[dict[str, float]]:
    """The lines of characters first to last, as fractions of the page as it is shown.

    Characters cropped out of sight between them get no box.
    """
    text, seen = page_text(text_page), visible_text(page, text_page)
    runs: list[tuple[int, int]] = []
    start = first
    for index in range(first, last + 2):
        if index > last or text[index] != seen[index]:
            if seen[start:index].strip():
                runs.append((start, index - start))
            start = index + 1

    place = _placer(page)
    # The rectangles of a run are asked for before the next run's are counted.
    rects = (
        text_page.get_rect(index) for run in runs for index in range(text_page.count_rects(*run))
    )
    return [box for box in map(place, rects) if box]


def _one_per_line(boxes: list[dict[str, float]]) -> list[dict[str, float]]:
    """The pieces of a word on one line as one box: PDFium starts a new one with every font, and a
    raised "2" after a word has its own."""
    lines: list[dict[str, float]] = []
    for box in boxes:
        last = lines[-1] if lines else None
        if last:
            top = min(last["y"], box["y"])
            bottom = max(last["y"] + last["height"], box["y"] + box["height"])
            shared = last["height"] + box["height"] - (bottom - top)
            # Two lines set close share a little of their height, pieces of one line most of it.
            if shared >= 0.5 * min(last["height"], box["height"]):
                left = min(last["x"], box["x"])
                right = max(last["x"] + last["width"], box["x"] + box["width"])
                last.update(x=left, y=top, width=right - left, height=bottom - top)
                continue
        lines.append(dict(box))
    return lines


def first_page_text(path: Path) -> str:
    """All that is written on the first page, also along its edge, where arXiv puts its number."""
    import pypdfium2 as pdfium

    with _open(path) as document:
        try:
            page = document[0]
            text_page = page.get_textpage()
        except (pdfium.PdfiumError, IndexError):
            return ""
        text = str(text_page.get_text_range())
        text_page.close()
        page.close()
    return text


def page_words(path: Path, number: int) -> list[dict[str, Any]] | None:
    """The words of page `number` (from 1) in reading order, each with its boxes: two when it is
    cut at a line end. Empty for a page that is only a picture; None when there is no such page."""
    import pypdfium2 as pdfium

    with _open(path) as document:
        if not 1 <= number <= len(document):
            return None
        try:
            page = document[number - 1]
            text_page = page.get_textpage()
        except pdfium.PdfiumError:
            return None
        place = _placer(page)
        words = []
        raw = visible_text(page, text_page)
        for match in word_places(raw):
            rects = [
                text_page.get_rect(index)
                for index in range(text_page.count_rects(match.start(), len(match[0])))
            ]
            boxes = _one_per_line([box for box in map(place, rects) if box])
            # A letter outside the basic plane (an italic x in a formula) comes as two halves.
            whole = match[0].encode("utf-16", "surrogatepass").decode("utf-16", "replace")
            # PDFium drops a hyphen at a line end: "self-|attention" keeps it when the page has the
            # word in one piece elsewhere.
            hyphened = _LINE_END_HYPHEN.sub("-", whole)
            bare = hyphened.lower().strip(_AROUND_A_WORD)
            is_written_so = hyphened != whole and bare in raw.lower()
            text = clean_page_text(hyphened if is_written_so else whole)
            if boxes and text:
                words.append({"text": text, "boxes": boxes})
        text_page.close()
        page.close()
    return words


def locate(
    path: Path, passage: str, quote: str = "", page_hint: int | None = None
) -> dict[str, Any]:
    """Where a passage stands in a PDF: the size of every page, and boxes on those that hold it.

    With a quote (a sentence of the passage) only that is boxed, looked for where the passage is.
    `found` is empty when less than half of the passage is in the PDF: never a guess.
    """
    import pypdfium2 as pdfium

    wanted = _key(passage)[0]
    wanted_quote = _key(quote)[0]
    with _open(path) as document:
        sizes = _sizes(document)
        order = sorted(
            range(len(sizes)),
            key=lambda index: (
                (abs(index + 1 - page_hint) > 1, index) if page_hint else (False, index)
            ),
        )
        pages: dict[int, tuple[str, list[int], tuple[int, int, int]]] = {}

        # A passage is on one page or runs on to the next; words that repeat elsewhere, such as a
        # running header, are not it.
        def held(index: int) -> int:
            return sum(pages[near][2][2] for near in (index, index + 1) if near in pages)

        for index in order:
            try:
                page = document[index]
                text_page = page.get_textpage()
            except pdfium.PdfiumError:
                continue  # a page that cannot be read holds nothing to find
            key, places = _key(visible_text(page, text_page))
            text_page.close()
            page.close()
            part = _stretch(wanted, key)
            if part:
                pages[index] = (key, places, part)
                if max(held(index - 1), held(index)) >= 0.95 * len(wanted):
                    break

        best = max(pages, key=held, default=None)
        found: list[dict[str, Any]] = []
        if best is not None and held(best) >= 0.5 * len(wanted):
            parts = {index: pages[index][2] for index in (best, best + 1) if index in pages}
            quoted = {}
            # Too short to look for by pieces, such as a row of a table: only when it is there once.
            is_short = 0 < len(wanted_quote) < _SEED // 2
            if is_short:
                held_parts = (
                    pages[index][0][start:end] for index, (start, end, _) in parts.items()
                )
                is_short = sum(text.count(wanted_quote) for text in held_parts) == 1
            for index, (start, end, matched) in parts.items():
                # A passage found in part may start before what was found of it.
                margin = 0 if matched == len(wanted) else len(wanted_quote)
                around = max(0, start - margin)
                near = pages[index][0][around : end + margin]
                part = _stretch(wanted_quote, near)
                if part is None and is_short and wanted_quote in near:
                    place = near.find(wanted_quote)
                    part = (place, place + len(wanted_quote), len(wanted_quote))
                if part:
                    quoted[index] = (around + part[0], around + part[1], part[2])
            spans = _without_echoes(quoted, len(wanted_quote)) or _without_echoes(
                parts, len(wanted)
            )
            for index, (start, end) in sorted(spans.items()):
                places = pages[index][1]
                page = document[index]
                text_page = page.get_textpage()
                boxes = _boxes(page, text_page, places[start], places[end - 1])
                text_page.close()
                page.close()
                if boxes:
                    found.append({"page": index + 1, "boxes": boxes})
    return {"pages": sizes, "found": found}
