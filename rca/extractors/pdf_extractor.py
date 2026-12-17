"""Deterministic PDF text extraction."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

# PDFium serves one thread at a time per process (pypdfium2's documentation), and uploads are
# extracted in FastAPI's thread pool.
_PDFIUM_LOCK = threading.Lock()

# PDFium marks every hyphen at a line end with U+FFFE (or U+0002), a word split ("fea-|tures") or a
# real one ("Hodgkin-|Huxley"). Before a capital or a digit it is real and stays a hyphen; otherwise
# the halves join. A real hyphen before a lower-case word ("self-|supervised") is joined too: the
# rarer case, and pypdf's "self- supervised" did not match either.
_REAL_HYPHEN = re.compile(r"[\ufffe\x02](?=[A-Z0-9])")
_HYPHEN_MARKERS = re.compile(r"[\ufffe\x02]")
# Other control characters stand for glyphs with no text, mostly TeX delimiters in maths: a space
# keeps the words around them apart.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_page_text(text: str) -> str:
    """One page of PDFium text as plain text: newline line ends, no layout control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _REAL_HYPHEN.sub("-", text)
    text = _HYPHEN_MARKERS.sub("", text)
    return _CONTROL.sub(" ", text)


class PDFExtractor:
    """Extract page text from PDFs without any model inference.

    PDFium (pypdfium2), not pypdf: pypdf reads a gap between words in a TJ array as a space only
    when it is wider than half the font's width at code 32, and subset fonts often put a wide glyph
    there, so whole lines came out as "Thisensuredconsistentperformance" (step 24).
    """

    name = "pdfium"

    def extract(self, path: str | Path) -> dict[str, Any]:
        pdf_path = Path(path)
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:
            raise RuntimeError(
                "PDF extraction requires the optional 'pypdfium2' dependency."
            ) from exc

        pages: list[str] = []
        sections: list[dict[str, Any]] = []
        with _PDFIUM_LOCK:
            document = pdfium.PdfDocument(str(pdf_path))
            try:
                page_count = len(document)
                for index in range(page_count):
                    page = document[index]
                    try:
                        text_page = page.get_textpage()
                        try:
                            raw = text_page.get_text_range()
                        finally:
                            text_page.close()
                    finally:
                        page.close()
                    text = clean_page_text(raw).strip()
                    if text:
                        pages.append(text)
                        sections.append(
                            {"heading": f"Page {index + 1}", "text": text, "page": index + 1}
                        )
            finally:
                document.close()

        return {
            "title": pdf_path.stem,
            "content": "\n\n".join(pages).strip(),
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
