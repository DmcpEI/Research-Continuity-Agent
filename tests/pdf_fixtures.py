"""Tiny PDFs built by hand for tests: pages with a text layer, or blank like a scan."""

from __future__ import annotations


def make_pdf(pages: list[str | None]) -> bytes:
    """One page per item: a string becomes that page's text, None a page with no text layer."""
    objects: list[bytes] = []
    kids = []
    page_numbers = []
    font_number = 3 + 2 * len(pages)
    for index, text in enumerate(pages):
        page_number, content_number = 3 + 2 * index, 4 + 2 * index
        page_numbers.append(page_number)
        kids.append(f"{page_number} 0 R".encode())
        stream = f"BT /F1 10 Tf 40 700 Td ({text}) Tj ET".encode() if text else b""
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
            b" /Resources << /Font << /F1 %d 0 R >> >> >>" % (content_number, font_number)
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    head = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(pages),
    ]
    body = head + objects + [b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(body, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(body) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(body) + 1, xref)
    return out


def make_pdf_with_word_gaps(words: list[str], gap: int = -225, width_at_space: int = 600) -> bytes:
    """One page whose words sit in a single TJ array, apart only by a kerning gap (no space
    character), in a font whose /Widths entry at code 32 is wide. pdfTeX writes text this way, and
    subset fonts often put a wide glyph at code 32 (STIX Two Text: 512)."""
    stream = (
        "BT /F1 10 Tf 40 700 Td [" + f" {gap} ".join(f"({w})" for w in words) + "] TJ ET"
    ).encode()
    widths = " ".join([str(width_at_space)] + ["500"] * 90)
    font = f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /LastChar 122 /Widths [{widths}] >>"
    pdf = make_pdf(["X"])
    pdf = pdf.replace(b"BT /F1 10 Tf 40 700 Td (X) Tj ET", stream)
    pdf = pdf.replace(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", font.encode())
    old_length = len(b"BT /F1 10 Tf 40 700 Td (X) Tj ET")
    pdf = pdf.replace(b"<< /Length %d >>" % old_length, b"<< /Length %d >>" % len(stream))
    return _with_xref(pdf)


def make_pdf_with_cropped_text(
    shown: str, hidden: str, caption: str = "", after: str = ""
) -> bytes:
    """One page with a figure cropped to its lower left corner: `hidden` stands outside the crop,
    so no reader sees it; `caption` stands inside. `after` is one line below `shown`, with the figure
    between them in the file."""
    figure = (
        f"q 0 0 300 50 re W n BT /F1 10 Tf 40 300 Td ({hidden}) Tj ET"
        f" BT /F1 10 Tf 5 20 Td ({caption}) Tj ET Q"
    ).encode()
    text = f"BT /F1 10 Tf 40 700 Td ({shown}) Tj ET".encode()
    pdf = make_pdf([shown])
    page = b"/Fig Do " + text
    if after:
        page = text + b" /Fig Do " + f"BT /F1 10 Tf 40 680 Td ({after}) Tj ET".encode()
    pdf = pdf.replace(text, page).replace(
        b"<< /Length %d >>" % len(text), b"<< /Length %d >>" % len(page)
    )
    pdf = pdf.replace(b"/Resources <<", b"/Resources << /XObject << /Fig 6 0 R >>")
    form = (
        b"6 0 obj\n<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Length %d"
        b" /Resources << /Font << /F1 5 0 R >> >> >>\nstream\n" % len(figure)
    )
    pdf = pdf.replace(b"xref\n0", form + figure + b"\nendstream\nendobj\nxref\n0", 1)
    return _with_xref(pdf)


def make_title_pdf(lines: list[tuple[str, int, str]]) -> bytes:
    """One page of (font, size, text) lines from the top down; the fonts are "sans" and "serif"."""
    y, parts = 740, []
    for font, size, text in lines:
        y -= size + 4
        name = {"sans": "F1", "serif": "F2"}[font]
        parts.append(f"BT /{name} {size} Tf 40 {y} Td ({text}) Tj ET")
    old = b"BT /F1 10 Tf 40 700 Td (X) Tj ET"
    stream = "\n".join(parts).encode("cp1252")
    pdf = make_pdf(["X"]).replace(old, stream)
    pdf = pdf.replace(b"<< /Length %d >>" % len(old), b"<< /Length %d >>" % len(stream))
    serif = b"/F2 << /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>"
    pdf = pdf.replace(b"/F1 5 0 R", b"/F1 5 0 R " + serif)
    encoded = b"/BaseFont /Helvetica /Encoding /WinAnsiEncoding"
    return _with_xref(pdf.replace(b"/BaseFont /Helvetica", encoded))


def _with_xref(pdf: bytes) -> bytes:
    """Rebuild the xref table and startxref after objects changed length."""
    body = pdf[: pdf.index(b"xref\n")]
    offsets = []
    position = body.index(b"1 0 obj")
    number = 1
    while True:
        marker = b"%d 0 obj" % number
        position = body.find(marker)
        if position < 0:
            break
        offsets.append(position)
        number += 1
    out = body
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(offsets) + 1,
        xref,
    )
    return out


def make_table_pdf(
    words: list[tuple[float, float, str]],
    rules: list[tuple[float, float, float]] = (),
    vertical: tuple[str, ...] = (),
    shades: list[tuple[float, float, float, float]] = (),
) -> bytes:
    """One page with each (x, y, text) put where it says, and each (left, right, y) line drawn.
    The texts in vertical are written upwards. Each (left, right, y, height) is a grey box."""

    def escaped(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    old = b"BT /F1 10 Tf 40 700 Td (X) Tj ET"
    stream = "\n".join(
        [
            f"BT /F1 10 Tf {'0 1 -1 0' if text in vertical else '1 0 0 1'} {x} {y} Tm"
            f" ({escaped(text)}) Tj ET"
            for x, y, text in words
        ]
        + [f"0.9 g {left} {y} {right - left} {height} re f" for left, right, y, height in shades]
        + [f"0.5 w {left} {y} m {right} {y} l S" for left, right, y in rules]
    ).encode()
    pdf = make_pdf(["X"]).replace(old, stream)
    pdf = pdf.replace(b"<< /Length %d >>" % len(old), b"<< /Length %d >>" % len(stream))
    return _with_xref(pdf)
