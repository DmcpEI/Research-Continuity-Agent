from rca.extractors.pdf_extractor import PDFExtractor
from tests.pdf_fixtures import make_pdf, make_pdf_with_word_gaps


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

    assert PDFExtractor().extract(path)["metadata"]["text_extractor"] == "pdfium"


def test_several_threads_extract_the_same_text_as_one(tmp_path) -> None:
    # uploads run in FastAPI's thread pool; PDFium allows one thread at a time per process
    from concurrent.futures import ThreadPoolExecutor

    paths = []
    for index in range(8):
        path = tmp_path / f"paper{index}.pdf"
        path.write_bytes(make_pdf([f"Page {index} of a paper.", "Second page."]))
        paths.append(path)
    serial = [PDFExtractor().extract(path)["content"] for path in paths]

    with ThreadPoolExecutor(max_workers=8) as pool:
        parallel = list(pool.map(lambda p: PDFExtractor().extract(p)["content"], paths * 4))

    assert parallel == serial * 4


def test_a_hyphen_at_a_line_end_is_kept_before_a_capital_or_a_digit() -> None:
    # PDFium marks every line-final hyphen the same way: "fea-|tures" (a word split) and
    # "Hodgkin-|Huxley" (a real hyphen). Before a capital or a digit it is a real one.
    from rca.extractors.pdf_extractor import clean_page_text

    assert clean_page_text("the Hodgkin￾Huxley model") == "the Hodgkin-Huxley model"
    assert clean_page_text("GPT￾4 and fea￾tures") == "GPT-4 and features"
