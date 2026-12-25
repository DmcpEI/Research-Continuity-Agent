import pytest

from rca.extractors.pdf_extractor import PDFExtractor
from tests.pdf_fixtures import (
    make_pdf,
    make_pdf_with_cropped_text,
    make_pdf_with_word_gaps,
    make_table_pdf,
)


def test_pdf_extractor_counts_pages_without_text(tmp_path) -> None:
    path = tmp_path / "partly_scanned.pdf"
    path.write_bytes(make_pdf(["A cover page with text.", None, None]))

    payload = PDFExtractor().extract(path)

    assert "cover page" in payload["content"]
    assert payload["metadata"]["page_count"] == 3
    assert payload["metadata"]["pages_without_text"] == 2


def test_pdf_extractor_reports_zero_for_a_normal_pdf(tmp_path) -> None:
    path = tmp_path / "paper.pdf"
    path.write_bytes(make_pdf(["Page one.", "Page two."]))

    assert PDFExtractor().extract(path)["metadata"]["pages_without_text"] == 0


def test_words_apart_only_by_a_kerning_gap_stay_separate(tmp_path) -> None:
    # pdfTeX puts the words of a line in one TJ array, apart by a gap; with a wide glyph at
    # code 32 in a subset font, pypdf read the gap as no space: "Thisensuredconsistent..."
    path = tmp_path / "gaps.pdf"
    path.write_bytes(make_pdf_with_word_gaps("This ensured consistent performance".split()))

    content = PDFExtractor().extract(path)["content"]

    assert "This ensured consistent performance" in content


def test_page_text_is_cleaned_of_line_ends_hyphen_markers_and_control_characters() -> None:
    from rca.extractors.pdf_extractor import clean_page_text

    raw = "fea\ufffetures and re\x02use\r\nnext line\rthird\nmax \x12x\x13 + \x01y\ttab"

    assert clean_page_text(raw) == "features and reuse\nnext line\nthird\nmax  x  +  y\ttab"


def test_extraction_records_which_extractor_read_the_text(tmp_path) -> None:
    path = tmp_path / "paper.pdf"
    path.write_bytes(make_pdf(["Page one."]))

    assert (
        PDFExtractor().extract(path)["metadata"]["text_extractor"]
        == "pdfium+table-headers+visible+title"
    )


def test_several_threads_extract_the_same_text_as_one(tmp_path) -> None:
    # uploads run in FastAPI's thread pool; PDFium allows one thread at a time per process
    from concurrent.futures import ThreadPoolExecutor

    paths = []
    for index in range(8):
        path = tmp_path / f"paper{index}.pdf"
        # 40 pages each: with fewer, a missing lock failed only now and then
        path.write_bytes(make_pdf([f"Page {page} of paper {index}." for page in range(40)]))
        paths.append(path)
    serial = [PDFExtractor().extract(path)["content"] for path in paths]

    with ThreadPoolExecutor(max_workers=8) as pool:
        parallel = list(pool.map(lambda p: PDFExtractor().extract(p)["content"], paths * 4))

    assert parallel == serial * 4


def _open_files() -> int:
    import os

    return len(os.listdir("/dev/fd"))


@pytest.mark.parametrize(
    "data",
    [
        make_pdf([]),  # no pages: pypdf read it as 0 pages, PDFium refuses to load it
        make_pdf(["Hello."]).replace(b"/Pages 2 0 R", b"/Pages 9 0 R"),  # broken page tree
        b"%PDF-1.4\n%minimal\n",  # a header and nothing else
    ],
    ids=["no_pages", "broken_page_tree", "header_only"],
)
def test_a_pdf_that_cannot_be_loaded_says_so_and_leaves_no_file_open(tmp_path, data) -> None:
    # Opened by path, PDFium kept the file open when loading failed after parsing: one handle
    # left per such upload in a long-running server. Its error text comes from a process-wide
    # "last error" that such a failure does not reset, so it is not used to tell cases apart.
    from rca.extractors.pdf_extractor import UnreadablePDFError

    path = tmp_path / "bad.pdf"
    path.write_bytes(data)
    before = _open_files()

    for _ in range(10):
        with pytest.raises(UnreadablePDFError, match="bad.pdf"):
            PDFExtractor().extract(path)

    assert _open_files() == before


def test_a_hyphen_at_a_line_end_is_kept_before_a_capital_or_a_digit() -> None:
    # PDFium marks every line-final hyphen the same way: "fea-|tures" (a word split) and
    # "Hodgkin-|Huxley" (a real hyphen). Before a capital or a digit it is a real one.
    from rca.extractors.pdf_extractor import clean_page_text

    assert clean_page_text("the Hodgkin\ufffeHuxley model") == "the Hodgkin-Huxley model"
    assert clean_page_text("GPT\ufffe4 and fea\ufffetures") == "GPT-4 and features"
    # Capitals outside ASCII too
    assert (
        clean_page_text("Schr\u00f6dinger\ufffe\u00c9quation") == "Schr\u00f6dinger-\u00c9quation"
    )
    assert clean_page_text("model \u03b1\ufffe\u0394") == "model \u03b1-\u0394"
    assert clean_page_text("fea\ufffe\ufffetures\ufffe") == "features"


@pytest.mark.parametrize(
    "damage",
    [(b"/Count 2", b"/Count 3"), (b"[3 0 R 5 0 R]", b"[3 0 R 50 0 R]")],
    ids=["count_too_high", "missing_page_object"],
)
def test_a_page_that_cannot_be_loaded_counts_as_a_page_without_text(tmp_path, damage) -> None:
    # pypdf read the pages it could; PDFium raised "Failed to load page." and the upload got a 500.
    data = make_pdf(["Hello.", "World."])
    assert damage[0] in data
    path = tmp_path / "damaged.pdf"
    path.write_bytes(data.replace(*damage))

    payload = PDFExtractor().extract(path)

    assert payload["content"].startswith("Hello.")
    assert payload["metadata"]["pages_without_text"] >= 1


def test_a_password_protected_pdf_says_so(tmp_path) -> None:
    # A user password PDFium cannot open: "may be damaged ... or not be a PDF" sent the user looking
    # for the wrong problem. The trailer's /Encrypt is checked, not PDFium's last error (stale).
    from rca.extractors.pdf_extractor import UnreadablePDFError

    data = make_pdf(["Secret."])
    encrypt = (
        b"/Encrypt << /Filter /Standard /V 1 /R 2 /O <"
        + b"00" * 32
        + b"> /U <"
        + b"11" * 32
        + b"> /P -4 >> /ID [<0123456789abcdef0123456789abcdef> <0123456789abcdef0123456789abcdef>] "
    )
    at = data.index(b"<<", data.index(b"trailer")) + 2
    path = tmp_path / "locked.pdf"
    path.write_bytes(data[:at] + b" " + encrypt + data[at:])

    with pytest.raises(UnreadablePDFError, match="locked.pdf is password-protected"):
        PDFExtractor().extract(path)


def test_identity_text_is_the_cleaned_text_before_table_headers_are_rebuilt(tmp_path) -> None:
    # A copy of a paper is known by this text, so it must be what the extractor before step 41t gave.
    words = [(40, 700, "Method"), (160, 700, "Max"), (220, 700, "Big"), (160, 686, "Find")]
    words += [(220, 686, "Pick"), (40, 670, "Alpha"), (160, 670, "49.2"), (220, 670, "42.8")]
    words += [(40, 656, "Beta"), (160, 656, "50.1"), (220, 656, "43.9")]
    rules = [(40, 250, 714), (40, 250, 682)]
    (tmp_path / "ruled.pdf").write_bytes(make_table_pdf(words, rules))
    (tmp_path / "plain.pdf").write_bytes(make_table_pdf(words, []))

    ruled = PDFExtractor().extract(tmp_path / "ruled.pdf")
    plain = PDFExtractor().extract(tmp_path / "plain.pdf")

    assert "Columns:" in ruled["content"] and "Columns:" not in plain["content"]
    assert ruled["identity_text"] == plain["identity_text"] == plain["content"]
    assert "\r" not in ruled["identity_text"]


def test_text_cropped_out_of_sight_is_not_read(tmp_path) -> None:
    """Two papers of a real library held a whole earlier draft of a page inside a cropped figure:
    answers could cite sentences that are not in the paper as anyone sees it (step 60a)."""
    path = tmp_path / "paper.pdf"
    path.write_bytes(
        make_pdf_with_cropped_text("The final text.", hidden="The old draft.", caption="Axis")
    )
    payload = PDFExtractor().extract(path)
    assert payload["content"].split() == "Axis The final text.".split()
    # The paper is still known by all of its text, as it was before.
    assert "The old draft." in payload["identity_text"]
