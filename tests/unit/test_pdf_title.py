"""The title of a paper comes from its first page, checked by its file name (step 61a)."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from rca.config.settings import Settings
from rca.extractors.pdf_extractor import PDFExtractor
from rca.flows.ingest_flow import IngestFlow
from tests.pdf_fixtures import make_title_pdf

BODY = [
    ("serif", 10, f"Line {n} of the text says that packing grocery bags is hard.") for n in range(9)
]
TITLE = [
    ("sans", 18, "PackBot: Intuitive Grocery Handling"),
    ("sans", 18, "for Logistics \\(and Homes\\)?"),
]


def _title(folder: Path, name: str, lines: list[tuple[str, int, str]]) -> str:
    path = folder / f"{name}.pdf"
    path.write_bytes(make_title_pdf(lines))
    return PDFExtractor().extract(path)["title"]


@pytest.mark.parametrize(
    "name",
    [
        "PackBot_Intuitive_Grocery_Handling_for_Logistics_and_Homes",
        "PackBot_Intuitive_Grocery_Handli",  # cut short
        "packbot-intuitive grocery handling for homes",  # goes another way after a while
        "2503.07860v1_PackBot_Intuitive_Grocery_Handling",
        "PackBot_Intuitive_Grocery_Handling_2503.07860",
    ],
)
def test_the_printed_title_replaces_a_file_name_that_stands_for_it(tmp_path: Path, name) -> None:
    lines = [("sans", 9, "Journal of Packing"), *TITLE, ("serif", 12, "User A, User B"), *BODY]
    whole = "PackBot: Intuitive Grocery Handling for Logistics (and Homes)?"
    assert _title(tmp_path, name, lines) == whole


@pytest.mark.parametrize(
    "name",
    [
        "scan_0012",
        "my notes on grocery robots",
        "packing_grocery_bags_is_hard",
        "PackBot",
        "2503.07860v1",
    ],
)
def test_a_file_name_that_is_not_the_title_is_kept(tmp_path: Path, name: str) -> None:
    assert _title(tmp_path, name, [*TITLE, *BODY]) == name


def test_the_title_ends_before_authors_printed_as_large(tmp_path: Path) -> None:
    lines = [*TITLE[:1], ("serif", 18, "User A and User B, University of Somewhere"), *BODY]
    name = "PackBot_Intuitive_Grocery_Handling"
    assert _title(tmp_path, name, lines) == "PackBot: Intuitive Grocery Handling"


def test_a_word_in_another_font_does_not_end_the_title(tmp_path: Path) -> None:
    lines = [
        ("sans", 18, "Crates for Fresh Produce and"),
        ("serif", 18, "Salmonella"),
        ("sans", 18, "Survival"),
    ]
    title = _title(tmp_path, "Crates_for_Fresh_Produce", [*lines, *BODY])
    assert title == "Crates for Fresh Produce and Salmonella Survival"


def test_a_word_cut_at_a_line_end_is_joined_as_the_file_name_has_it(tmp_path: Path) -> None:
    lines = [
        ("sans", 18, "MODELS AS EFFEC-"),
        ("sans", 18, "TIVE ROBOT IMI-"),
        ("sans", 18, "TATORS"),
    ]
    assert _title(tmp_path, "models_as_effective_robot_imitators", [*lines, *BODY]) == (
        "MODELS AS EFFECTIVE ROBOT IMITATORS"
    )


def test_adding_a_paper_again_gives_it_its_printed_title(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / ".rca",
        graph_db_path=tmp_path / ".rca/graph.sqlite3",
        vector_dir=tmp_path / ".rca/vectors",
        experiment_db_path=tmp_path / ".rca/experiments.sqlite3",
        telemetry_log_path=tmp_path / ".rca/telemetry.jsonl",
    )
    path = tmp_path / "PackBot_Intuitive_Grocery_Handling.pdf"
    path.write_bytes(make_title_pdf([*TITLE[:1], *BODY]))

    class Before(PDFExtractor):
        def extract(self, path):
            payload = super().extract(path)
            del payload["printed_title"]
            payload["metadata"]["text_extractor"] = "pdfium+table-headers"
            return payload | {"title": Path(path).stem}

    first = IngestFlow(settings=settings, pdf_extractor=Before()).ingest_path(path)
    flow = IngestFlow(settings=settings)
    assert flow.graph_store.get_node(first.source_id).title == path.stem

    again = flow.ingest_path(path)
    assert again.source_id == first.source_id
    title = "PackBot: Intuitive Grocery Handling"
    assert flow.graph_store.get_node(first.source_id).title == title
    assert flow.graph_store.get_node(again.chunk_ids[0]).title == f"{title} #1"

    # The same paper under a name that says nothing keeps the title it has.
    copy = tmp_path / "download.pdf"
    copy.write_bytes(path.read_bytes())
    assert flow.ingest_path(copy).source_id == first.source_id
    assert flow.graph_store.get_node(first.source_id).title == title


def test_a_file_name_as_macos_spells_its_accents_finds_the_title(tmp_path: Path) -> None:
    lines = [("sans", 18, "Café Robots: for Groceries"), *BODY]
    name = unicodedata.normalize("NFD", "Café_Robots_for_Groceries")
    assert _title(tmp_path, name, lines) == "Café Robots: for Groceries"
