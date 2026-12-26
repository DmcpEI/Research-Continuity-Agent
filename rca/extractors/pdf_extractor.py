"""Deterministic PDF text extraction."""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from rca.extractors.pdf_title import printed_title
from rca.extractors.pdf_visible import page_text, visible_text
from rca.extractors.table_headers import Rule, with_table_headers

# PDFium serves one thread at a time per process (pypdfium2's documentation), and uploads are
# extracted in FastAPI's thread pool.
PDFIUM_LOCK = threading.Lock()

# PDFium marks every hyphen at a line end with U+FFFE (or U+0002), a word split ("fea-|tures") or a
# real one ("Hodgkin-|Huxley"). Before a capital or a digit it is real and stays a hyphen; otherwise
# the halves join. A real hyphen before a lower-case word ("self-|supervised") is joined too: the
# rarer case, and pypdf's "self- supervised" did not match either.
# A capital in any script ("Schrödinger-|Équation"); a word split in CamelCase ("Tensor-|Flow")
# keeps its hyphen too, the price of the rule.
_HYPHEN_MARKER = re.compile(r"[\ufffe\x02](?=(.?))", re.DOTALL)


def _hyphen(match: re.Match[str]) -> str:
    following = match.group(1)
    real = following.isupper() or following.isdigit()
    return "-" if real else ""


# Other control characters stand for glyphs with no text, mostly TeX delimiters in maths: a space
# keeps the words around them apart.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# The blank lines left where hidden text was.
_GAP = re.compile(r"\s*\n\s*\n\s*")


class UnreadablePDFError(ValueError):
    """PDFium could not load the file: password-protected, not a PDF, damaged, or no pages."""

    def __init__(self, file_name: str, encrypted: bool = False) -> None:
        self.encrypted = encrypted
        super().__init__(self.for_file(file_name))

    def for_file(self, file_name: str) -> str:
        """The message, naming the file as the user knows it (an upload is stored renamed)."""
        if self.encrypted:
            return (
                f"{file_name} is password-protected: save a copy without the password and add that."
            )
        return (
            f"{file_name} could not be read as a PDF: it may be damaged, have no pages, "
            "or not be a PDF."
        )


def clean_page_text(text: str) -> str:
    """One page of PDFium text as plain text: newline line ends, no layout control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HYPHEN_MARKER.sub(_hyphen, text)
    return _CONTROL.sub(" ", text)


# A hyphen marker is part of its word; any other control character stands between words.
_WORD = re.compile(r"(?:[^\s\x00-\x1f\x7f]|\x02)+")


def word_places(text: str) -> Iterator[re.Match[str]]:
    """The words of a page's raw PDFium text, where they stand in it."""
    return _WORD.finditer(text)


def _rebuild_table_headers(raw: str, page: Any, text_page: Any) -> str:
    """The page's raw text, with each stacked table header rebuilt as one line above its rows."""
    import pypdfium2 as pdfium
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH

    if len(raw) != text_page.count_chars():
        return raw  # characters cannot be matched to their boxes

    def rules() -> list[Rule]:
        boxes = [
            shape.get_bounds()
            for shape in page.get_objects(filter=[FPDF_PAGEOBJ_PATH], max_depth=3)
        ]
        return [
            (left, right, bottom)
            for left, bottom, right, top in boxes
            if top - bottom < 2 and right - left > 8
        ]

    try:
        return with_table_headers(raw, text_page.get_charbox, rules)
    except pdfium.PdfiumError:
        return raw  # a box or a shape PDFium cannot read: the text alone, as before


class PDFExtractor:
    """Extract page text from PDFs without any model inference.

    PDFium (pypdfium2), not pypdf: pypdf reads a gap between words in a TJ array as a space only
    when it is wider than half the font's width at code 32, and subset fonts often put a wide glyph
    there, so whole lines came out as "Thisensuredconsistentperformance" (step 24).
    """

    name = "pdfium+table-headers+visible+title"

    def extract(self, path: str | Path) -> dict[str, Any]:
        pdf_path = Path(path)
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:
            raise RuntimeError(
                "PDF extraction requires the optional 'pypdfium2' dependency."
            ) from exc

        pages: list[str] = []
        plain_pages: list[str] = []
        sections: list[dict[str, Any]] = []
        title: str | None = None
        # Read by Python, not opened by PDFium: given a path, PDFium kept the file open when
        # loading failed after parsing (a bad page tree), one handle per such upload.
        data = pdf_path.read_bytes()
        with PDFIUM_LOCK:
            try:
                document = pdfium.PdfDocument(data)
            except pdfium.PdfiumError as exc:
                # Its text ("PDFium: Success", "Data format error") comes from a process-wide last
                # error that some failures do not reset, so it does not tell the cases apart.
                # An /Encrypt entry that failed to load means a user password (an owner password
                # alone loads).
                raise UnreadablePDFError(pdf_path.name, encrypted=b"/Encrypt" in data) from exc
            try:
                page_count = len(document)
                for index in range(page_count):
                    try:
                        page = document[index]
                    except pdfium.PdfiumError:
                        # A page the page tree promises but PDFium cannot load (a /Count too high,
                        # a missing page object): counted as a page without text, as pypdf read
                        # the pages it could.
                        continue
                    try:
                        text_page = page.get_textpage()
                        try:
                            plain = text_page.get_text_range()
                            seen = visible_text(page, text_page)
                            hides = seen != page_text(text_page)
                            if index == 0:
                                title = printed_title(pdf_path.stem, seen, text_page)
                            raw = _rebuild_table_headers(seen if hides else plain, page, text_page)
                            if hides:
                                raw = _GAP.sub("\n\n", raw)
                        finally:
                            text_page.close()
                    finally:
                        page.close()
                    text = clean_page_text(raw).strip()
                    if text:
                        pages.append(text)
                        plain_pages.append(text if raw == plain else clean_page_text(plain).strip())
                        sections.append(
                            {"heading": f"Page {index + 1}", "text": text, "page": index + 1}
                        )
            finally:
                document.close()

        return {
            "title": title or pdf_path.stem,
            "printed_title": title,
            "content": "\n\n".join(pages).strip(),
            # What a copy of the paper is known by: the text before any step that rewrites it, so a
            # new rewriting step does not make a paper already in the library look like another.
            "identity_text": "\n\n".join(plain_pages).strip(),
            "sections": sections,
            "metadata": {
                "kind": "pdf",
                "path": str(pdf_path),
                "page_count": page_count,
                # Pages with no text layer (scanned): RCA has no OCR, so they are not searchable.
                "pages_without_text": page_count - len(pages),
                # Stored with each revision: a file read by another extractor is read again.
                "text_extractor": self.name,
            },
        }
