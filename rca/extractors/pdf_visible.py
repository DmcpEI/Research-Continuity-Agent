"""The text of a PDF page that a reader can see."""

from __future__ import annotations

import ctypes
from typing import Any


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
    that text too, though no reader of the paper can see it.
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


def page_text(text_page: Any) -> str:
    """One character per PDFium character, so a place in it is a place on the page."""
    from pypdfium2 import raw

    count = text_page.count_chars()
    text = str(text_page.get_text_range())
    if len(text) == count:
        return text
    codes = (raw.FPDFText_GetUnicode(text_page, index) for index in range(count))
    return "".join(chr(code) if code < 0x110000 else " " for code in codes)


def visible_text(page: Any, text_page: Any) -> str:
    """`page_text` with the text that is cropped out of sight left blank."""
    from pypdfium2 import raw

    text = page_text(text_page)
    cropped = _cropped_text(page)
    if not cropped:
        return text
    seen = list(text)
    for index in range(len(text)):
        item = raw.FPDFText_GetTextObject(text_page, index)
        box = cropped.get(ctypes.cast(item, ctypes.c_void_p).value) if item else None
        if box:
            left, bottom, right, top = text_page.get_charbox(index)
            across, up = (left + right) / 2, (bottom + top) / 2
            if not (box[0] <= across <= box[2] and box[1] <= up <= box[3]):
                seen[index] = " "
    return "".join(seen)
