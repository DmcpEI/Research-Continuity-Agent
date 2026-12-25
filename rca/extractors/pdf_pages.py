"""Pages of a PDF as pictures, and where on them a passage stands."""

from __future__ import annotations

import ctypes
import struct
import unicodedata
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from rca.extractors.pdf_extractor import PDFIUM_LOCK, UnreadablePDFError

# Two picture points per PDF point: sharp on a high-density screen at the panel's width.
_SCALE = 2.0
_LONGEST_SIDE = 2600  # a poster would otherwise take hundreds of megabytes
_SEED = 24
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


def page_png(path: Path, number: int) -> bytes | None:
    """Page `number` (from 1) as a PNG; None when the PDF has no such page or cannot show it."""
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    with _open(path) as document:
        if not 1 <= number <= len(document):
            return None
        try:
            page = document[number - 1]
            scale = min(_SCALE, _LONGEST_SIDE / max(*page.get_size(), 1))
            bitmap = page.render(
                scale=scale, rev_byteorder=True, force_bitmap_format=raw.FPDFBitmap_BGR
            )
        except pdfium.PdfiumError:
            return None
        size = (bitmap.width, bitmap.height, bitmap.stride)
        pixels = bytes(bitmap.buffer)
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


def _clip_box(item: Any, matrix: Any) -> tuple[float, float, float, float] | None:
    """The part of the page a clipped object can be seen in, or None when it is not clipped."""
    from pypdfium2 import raw

    clip = raw.FPDFPageObj_GetClipPath(item)
    box = (-1e9, -1e9, 1e9, 1e9)
    found = False
    for path in range(max(raw.FPDFClipPath_CountPaths(clip), 0) if clip else 0):
        xs, ys = [], []
        for index in range(raw.FPDFClipPath_CountPathSegments(clip, path)):
            x, y = ctypes.c_float(), ctypes.c_float()
            segment = raw.FPDFClipPath_GetPathSegment(clip, path, index)
            if raw.FPDFPathSegment_GetPoint(segment, x, y):
                xs.append(matrix.a * x.value + matrix.c * y.value + matrix.e)
                ys.append(matrix.b * x.value + matrix.d * y.value + matrix.f)
        if xs:
            found = True
            box = (
                max(box[0], min(xs)),
                max(box[1], min(ys)),
                min(box[2], max(xs)),
                min(box[3], max(ys)),
            )
    return box if found else None


def _cropped_text(page: Any) -> dict[int, tuple[float, float, float, float]]:
    """The text objects drawn inside a crop, by address, with the box they can be seen in.

    A figure can hold the whole page of an earlier draft, cropped to the drawing. PDFium reads
    that text too, and a passage would be found in it, where the reader sees something else.
    """
    from pypdfium2 import raw

    cropped = {}
    # ponytail: one level of forms; a figure inside a figure is read as if it were not cropped.
    for index in range(raw.FPDFPage_CountObjects(page)):
        form = raw.FPDFPage_GetObject(page, index)
        if raw.FPDFPageObj_GetType(form) != raw.FPDF_PAGEOBJ_FORM:
            continue
        matrix = raw.FS_MATRIX()
        if not raw.FPDFPageObj_GetMatrix(form, matrix):
            continue
        for child in range(max(raw.FPDFFormObj_CountObjects(form), 0)):
            item = raw.FPDFFormObj_GetObject(form, child)
            if raw.FPDFPageObj_GetType(item) == raw.FPDF_PAGEOBJ_TEXT:
                box = _clip_box(item, matrix)
                if box:
                    cropped[ctypes.cast(item, ctypes.c_void_p).value] = box
    return cropped


def _page_text(page: Any, text_page: Any) -> str:
    """One character per PDFium character, so a place in it is a place on the page.

    Text cropped out of sight is blank.
    """
    from pypdfium2 import raw

    count = text_page.count_chars()
    text = text_page.get_text_range()
    if len(text) != count:
        codes = (raw.FPDFText_GetUnicode(text_page, index) for index in range(count))
        text = "".join(chr(code) if code < 0x110000 else " " for code in codes)
    cropped = _cropped_text(page)
    if not cropped:
        return text
    seen = list(text)
    for index in range(count):
        item = raw.FPDFText_GetTextObject(text_page, index)
        box = cropped.get(ctypes.cast(item, ctypes.c_void_p).value) if item else None
        if box:
            left, bottom, right, top = text_page.get_charbox(index)
            across, up = (left + right) / 2, (bottom + top) / 2
            if not (box[0] <= across <= box[2] and box[1] <= up <= box[3]):
                seen[index] = " "
    return "".join(seen)


def _boxes(page: Any, text_page: Any, first: int, last: int) -> list[dict[str, float]]:
    """The lines of characters first to last, as fractions of the page as it is shown."""
    from pypdfium2 import raw

    def shown(x: float, y: float) -> tuple[float, float]:
        across, down = ctypes.c_int(), ctypes.c_int()
        # Knows the page's rotation and crop box, which the text's own places do not.
        raw.FPDF_PageToDevice(page, 0, 0, _GRID, _GRID, 0, x, y, across, down)
        return across.value / _GRID, down.value / _GRID

    boxes = []
    for index in range(text_page.count_rects(first, last - first + 1)):
        left, bottom, right, top = text_page.get_rect(index)
        (x1, y1), (x2, y2) = shown(left, bottom), shown(right, top)
        x1, x2 = sorted((min(max(x1, 0), 1), min(max(x2, 0), 1)))
        y1, y2 = sorted((min(max(y1, 0), 1), min(max(y2, 0), 1)))
        if x2 > x1 and y2 > y1:
            boxes.append({"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1})
    return boxes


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
        sizes = [document.get_page_size(index) for index in range(len(document))]
        order = sorted(
            range(len(sizes)),
            key=lambda index: (
                (abs(index + 1 - page_hint) > 1, index) if page_hint else (False, index)
            ),
        )
        pages: dict[int, tuple[str, list[int], tuple[int, int, int]]] = {}
        for index in order:
            try:
                page = document[index]
                text_page = page.get_textpage()
            except pdfium.PdfiumError:
                continue  # a page that cannot be read holds nothing to find
            key, places = _key(_page_text(page, text_page))
            text_page.close()
            page.close()
            part = _stretch(wanted, key)
            if part:
                pages[index] = (key, places, part)
                if sum(held_part[2] for _, _, held_part in pages.values()) >= 0.95 * len(wanted):
                    break

        # A passage is on one page or runs on to the next; words that repeat elsewhere are not it.
        def held(index: int) -> int:
            return sum(pages[near][2][2] for near in (index, index + 1) if near in pages)

        best = max(pages, key=held, default=None)
        found: list[dict[str, Any]] = []
        if best is not None and held(best) >= 0.5 * len(wanted):
            parts = {index: pages[index][2] for index in (best, best + 1) if index in pages}
            quoted = {}
            for index, (start, end, _matched) in parts.items():
                around = max(0, start - len(wanted_quote))
                part = _stretch(wanted_quote, pages[index][0][around : end + len(wanted_quote)])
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
    return {"pages": [{"width": w, "height": h} for w, h in sizes], "found": found}
