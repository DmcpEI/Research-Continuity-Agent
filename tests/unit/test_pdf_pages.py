"""Where a passage stands on a page, and pages as pictures (step 60)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.extractors.pdf_extractor import UnreadablePDFError
from rca.extractors.pdf_pages import locate, page_png, page_sizes, page_words
from rca.store.graph_store import GraphStore
from tests.pdf_fixtures import _with_xref, make_pdf, make_pdf_with_cropped_text, make_table_pdf

FIRST = "The gripper opens the bag before it inserts any of the objects."
SECOND = "Packing took nine seconds per object on the real robot arm."


def _pdf(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "paper.pdf"
    path.write_bytes(data)
    return path


def _pixels(png: bytes) -> tuple[int, int, bytes]:
    width, height = struct.unpack(">II", png[16:24])
    start = png.index(b"IDAT") + 4
    length = struct.unpack(">I", png[start - 8 : start - 4])[0]
    return width, height, zlib.decompress(png[start : start + length])


def _dark_share(png: bytes, box: dict[str, float]) -> float:
    """How much of a box is ink: a box on empty paper has none."""
    width, height, rows = _pixels(png)
    line = width * 3 + 1
    dark = total = 0
    for y in range(int(box["y"] * height), int((box["y"] + box["height"]) * height)):
        row = rows[y * line + 1 : (y + 1) * line]
        for x in range(int(box["x"] * width), int((box["x"] + box["width"]) * width)):
            dark += row[x * 3] < 128
            total += 1
    return dark / max(total, 1)


def test_a_passage_is_found_on_its_page_whatever_its_spacing(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf(["Title page", FIRST, SECOND]))
    stored = SECOND.replace("seconds per", "sec-\nonds  per")
    result = locate(path, stored)
    assert [page["page"] for page in result["found"]] == [3]
    assert result["pages"] == [{"width": 612.0, "height": 792.0}] * 3
    (box,) = result["found"][0]["boxes"]
    # The fixture writes at 40, 700 in points, from the bottom left.
    assert box["x"] == pytest.approx(40 / 612, abs=0.01)
    assert box["y"] + box["height"] == pytest.approx(1 - 700 / 792, abs=0.01)
    assert _dark_share(page_png(path, 3), box) > 0.1


def test_only_the_quote_is_boxed_and_a_lost_quote_falls_back_to_the_passage(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([f"{FIRST} {SECOND}"]))
    whole = locate(path, f"{FIRST} {SECOND}")["found"][0]["boxes"][0]
    quoted = locate(path, f"{FIRST} {SECOND}", SECOND)["found"][0]["boxes"][0]
    assert quoted["x"] > whole["x"] + 0.2
    assert quoted["x"] + quoted["width"] == pytest.approx(whole["x"] + whole["width"], abs=0.001)
    assert locate(path, f"{FIRST} {SECOND}", "Not a word of this is in there at all.")["found"][0][
        "boxes"
    ] == [whole]


def test_a_short_quote_is_boxed_only_when_it_is_there_once(tmp_path: Path) -> None:
    passage = f"{FIRST} DWA 85 83. {SECOND} TEB 71."
    path = _pdf(tmp_path, make_pdf([passage]))
    whole = locate(path, passage)["found"][0]["boxes"][0]
    row = locate(path, passage, "DWA 85 83")["found"][0]["boxes"][0]
    assert row["width"] < whole["width"] / 5
    assert whole["x"] < row["x"] < whole["x"] + whole["width"]
    # "the" is there several times, "PRM 9" not at all: the passage, not a guess.
    for quote in ("the", "PRM 9"):
        assert locate(path, passage, quote)["found"][0]["boxes"] == [whole]


def test_a_passage_that_is_not_in_the_pdf_is_not_found(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST]))
    for passage in ("", "of", SECOND, "Something else that this paper never says. " * 20 + FIRST):
        assert locate(path, passage)["found"] == [], passage[:20]


def test_a_passage_over_a_page_end_is_boxed_on_both_pages(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST, SECOND, "Another page."]))
    assert [page["page"] for page in locate(path, f"{FIRST}\n\n{SECOND}")["found"]] == [1, 2]
    # A sentence that stands whole on one page is not also looked for on the other.
    assert [page["page"] for page in locate(path, f"{FIRST}\n\n{SECOND}", SECOND)["found"]] == [2]


def test_the_page_hint_decides_between_two_copies_of_a_passage(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST, "Empty", "Empty", "Empty", FIRST]))
    assert [page["page"] for page in locate(path, FIRST, page_hint=5)["found"]] == [5]
    assert [page["page"] for page in locate(path, FIRST, page_hint=99)["found"]] == [1]


def test_boxes_follow_a_turned_page(tmp_path: Path) -> None:
    turned = make_pdf([FIRST]).replace(b"/MediaBox", b"/Rotate 90 /MediaBox")
    path = _pdf(tmp_path, _with_xref(turned))
    result = locate(path, FIRST)
    assert result["pages"] == [{"width": 792.0, "height": 612.0}]
    (box,) = result["found"][0]["boxes"]
    assert box["height"] > box["width"]  # the line runs down the page as it is shown
    assert _dark_share(page_png(path, 1), box) > 0.1


def test_text_cropped_out_of_sight_is_not_where_the_passage_is(tmp_path: Path) -> None:
    """A figure can hold the whole earlier page, cropped to the drawing (two papers of one
    publisher): its text is read first, but the reader sees something else there."""
    path = _pdf(tmp_path, make_pdf_with_cropped_text(FIRST, hidden=FIRST))
    (box,) = locate(path, FIRST)["found"][0]["boxes"]
    assert box["y"] == pytest.approx(1 - 700 / 792, abs=0.02)


def test_hidden_text_inside_a_passage_gets_no_box(tmp_path: Path) -> None:
    pdf = make_pdf_with_cropped_text(FIRST, hidden="An old draft of the page.", after=SECOND)
    (found,) = locate(_pdf(tmp_path, pdf), f"{FIRST} {SECOND}")["found"]
    assert [round(792 * (1 - box["y"] - box["height"])) for box in found["boxes"]] == [
        pytest.approx(698, abs=3),
        pytest.approx(678, abs=3),
    ]


def test_words_repeated_on_every_page_do_not_end_the_search(tmp_path: Path) -> None:
    """Running headers and download lines add up over a long paper; without a page number the
    search stopped there, and 21 of 1,737 real passages were not found or marked on page 1."""
    header = "Transactions on Automation Science and Engineering 2024 "
    path = _pdf(tmp_path, make_pdf([header] * 24 + [header + FIRST]))
    found = locate(path, header + FIRST)["found"]
    assert [place["page"] for place in found] == [25]


def test_the_quote_is_boxed_where_the_passage_is(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_table_pdf([(40, 700, SECOND), (40, 500, FIRST), (40, 480, SECOND)]))
    (found,) = locate(path, f"{FIRST} {SECOND}", SECOND)["found"]
    assert [box["y"] for box in found["boxes"]] == [pytest.approx(1 - 488 / 792, abs=0.01)]


def test_a_page_as_a_picture(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST]).replace(b"[0 0 612 792]", b"[0 0 611 791]"))
    png = page_png(path, 1)
    width, height, rows = _pixels(png)
    assert (width, height) == (1222, 1582)
    assert len(rows) == height * (width * 3 + 1)
    assert page_png(path, 0) is None
    assert page_png(path, 2) is None
    assert _pixels(page_png(path, 1, 4))[:2] == (2444, 3164)
    assert page_sizes(path) == [{"width": 611, "height": 791}]


def test_a_damaged_page_does_not_hide_the_others(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST, SECOND]).replace(b"/Count 2", b"/Count 4"))
    assert page_sizes(path) == [{"width": 612, "height": 792}] * 4
    assert page_png(path, 2) is not None
    assert page_png(path, 4) is None
    result = locate(path, SECOND)
    assert [page["page"] for page in result["found"]] == [2]
    assert len(result["pages"]) == 4


def test_a_huge_page_is_drawn_smaller(tmp_path: Path) -> None:
    path = _pdf(
        tmp_path, _with_xref(make_pdf([FIRST]).replace(b"[0 0 612 792]", b"[0 0 9000 6000]"))
    )
    width, height, _rows = _pixels(page_png(path, 1))
    assert max(width, height) == 3400


def test_a_file_that_is_not_a_pdf_is_refused(tmp_path: Path) -> None:
    path = _pdf(tmp_path, b"not a pdf")
    with pytest.raises(UnreadablePDFError):
        page_png(path, 1)
    with pytest.raises(UnreadablePDFError):
        locate(path, FIRST)


def _replace_text(pdf: bytes, old: str, new: bytes) -> bytes:
    """The page's drawing of `old`, replaced by other drawing commands."""
    before = f"BT /F1 10 Tf 40 700 Td ({old}) Tj ET".encode()
    length = b"<< /Length %d >>"
    return _with_xref(pdf.replace(before, new).replace(length % len(before), length % len(new)))


def test_the_words_of_a_page_are_where_they_are_drawn(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf(["Title", FIRST]))
    words = page_words(path, 2)
    assert [word["text"] for word in words] == FIRST.split()
    picture = page_png(path, 2)
    lefts = [word["boxes"][0]["x"] for word in words]
    assert lefts == sorted(lefts)
    for word in words:
        (box,) = word["boxes"]
        assert _dark_share(picture, box) > 0.1, word


def test_a_word_cut_at_a_line_end_is_one_word_with_two_boxes(tmp_path: Path) -> None:
    lines = b"BT /F1 10 Tf 40 700 Td (Two robot grip-) Tj 0 -11 Td (pers open the Hodgkin-) Tj 0 -11 Td (Huxley bag.) Tj ET"
    words = page_words(_pdf(tmp_path, _replace_text(make_pdf(["X"]), "X", lines)), 1)
    assert [word["text"] for word in words] == [
        *("Two", "robot", "grippers", "open", "the", "Hodgkin-Huxley", "bag."),
    ]
    assert [len(word["boxes"]) for word in words] == [1, 1, 2, 1, 1, 2, 1]
    end, start = words[2]["boxes"]
    assert (start["x"] < end["x"], start["y"] > end["y"]) == (True, True)


def test_a_cut_word_keeps_a_hyphen_the_page_writes_elsewhere(tmp_path: Path) -> None:
    lines = b"BT /F1 10 Tf 40 700 Td (Self-attention or self-) Tj 0 -11 Td (attention, of grip-) Tj 0 -11 Td (pers) Tj ET"
    words = page_words(_pdf(tmp_path, _replace_text(make_pdf(["X"]), "X", lines)), 1)
    assert [word["text"] for word in words] == [
        *("Self-attention", "or", "self-attention,", "of", "grippers"),
    ]


def test_a_word_in_two_fonts_is_one_box(tmp_path: Path) -> None:
    raised = b"BT /F1 10 Tf 40 700 Td (area) Tj /F1 6 Tf 3 Ts (12) Tj 0 Ts /F1 10 Tf ( next) Tj ET"
    words = page_words(_pdf(tmp_path, _replace_text(make_pdf(["X"]), "X", raised)), 1)
    assert [(word["text"], len(word["boxes"])) for word in words] == [("area12", 1), ("next", 1)]


def test_a_letter_of_a_formula_is_whole(tmp_path: Path) -> None:
    """PDFium gives a letter such as U+1D465 (an italic x) as two halves, which no JSON can hold."""
    names = b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /N def"
    names += b" 1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfchar <78> <D835DC65>"
    names += b" endbfchar endcmap end end"
    pdf = make_pdf(["for x in"]).replace(
        b"/BaseFont /Helvetica", b"/BaseFont /Helvetica /ToUnicode 6 0 R"
    )
    stream = b"6 0 obj\n<< /Length %d >>\nstream\n" % len(names) + names + b"\nendstream\nendobj\n"
    path = _pdf(tmp_path, _with_xref(pdf.replace(b"xref\n0", stream + b"xref\n0", 1)))
    assert [word["text"] for word in page_words(path, 1)] == ["for", "\U0001d465", "in"]


def test_words_nobody_can_see_or_that_are_not_there_are_not_given(tmp_path: Path) -> None:
    hidden = make_pdf_with_cropped_text(FIRST, hidden="An old draft of the page.")
    assert [word["text"] for word in page_words(_pdf(tmp_path, hidden), 1)] == FIRST.split()
    path = _pdf(tmp_path, make_pdf([None]))
    assert page_words(path, 1) == []  # a scan
    assert (page_words(path, 0), page_words(path, 2)) == (None, None)


def test_the_words_of_a_turned_page(tmp_path: Path) -> None:
    turned = _with_xref(make_pdf([FIRST]).replace(b"/MediaBox", b"/Rotate 90 /MediaBox"))
    boxes = [word["boxes"][0] for word in page_words(_pdf(tmp_path, turned), 1)]
    assert [box["y"] for box in boxes] == sorted(box["y"] for box in boxes)  # down the page
    assert boxes[-1]["y"] - boxes[0]["y"] > 0.2


@pytest.fixture
def library(tmp_path: Path) -> tuple[TestClient, GraphStore, Path]:
    runtime = tmp_path / ".rca"
    settings = Settings(
        workspace_root=tmp_path,
        filesystem_root=tmp_path,
        data_dir=runtime,
        graph_db_path=runtime / "graph.sqlite3",
        vector_dir=runtime / "vectors",
        telemetry_log_path=runtime / "telemetry.jsonl",
        experiment_db_path=runtime / "experiments.sqlite3",
    )
    store = GraphStore(settings.graph_db_path)
    return TestClient(create_app(settings=settings, graph_store=store)), store, tmp_path


def _add(store: GraphStore, source_id: str, kind: NodeKind, path: Path, chunks: list[str]) -> None:
    store.upsert_node(Node(id=source_id, kind=kind, title="A", metadata={"latest_path": str(path)}))
    for index, text in enumerate(chunks):
        chunk_id = f"{source_id.replace('src:', 'chk:')}:{index:04d}"
        store.upsert_node(
            Node(
                id=chunk_id,
                kind=NodeKind.chunk,
                title="A",
                text=text,
                metadata={"source_id": source_id},
            )
        )
        store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))


def test_page_and_place_over_the_api(library) -> None:
    client, store, root = library
    _add(store, "src:pdf/a", NodeKind.paper, _pdf(root, make_pdf(["Title", FIRST])), [FIRST])
    picture = client.get("/sources/src:pdf/a/pages/2")
    assert (picture.status_code, picture.headers["content-type"]) == (200, "image/png")
    assert client.get("/sources/src:pdf/a/pages/3").status_code == 404
    sharper = client.get("/sources/src:pdf/a/pages/2?scale=4")
    assert _pixels(sharper.content)[0] == 2 * _pixels(picture.content)[0]
    for scale in ("0", "5", "x"):
        assert client.get(f"/sources/src:pdf/a/pages/2?scale={scale}").status_code == 422
    size = {"width": 612, "height": 792}
    assert client.get("/source-pages/src:pdf/a").json() == {"pages": [size, size], "found": []}
    body = {"source_id": "src:pdf/a", "text": FIRST}
    found = client.post("/passages/locate", json=body)
    assert [page["page"] for page in found.json()["found"]] == [2]
    assert client.post("/passages/locate", json={**body, "page": 0}).status_code == 422


def test_pages_and_places_keep_the_rules_of_the_pdf(library) -> None:
    client, store, root = library
    broken = root / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    _add(store, "src:pdf/out", NodeKind.paper, Path("/tmp/outside.pdf"), [])
    _add(store, "src:pdf/gone", NodeKind.paper, root / "gone.pdf", [])
    _add(store, "src:pdf/broken", NodeKind.paper, broken, [])
    for source, status in (("out", 403), ("gone", 404), ("missing", 404), ("broken", 422)):
        body = {"source_id": f"src:pdf/{source}", "text": FIRST}
        assert client.post("/passages/locate", json=body).status_code == status, source
        assert client.get(f"/sources/src:pdf/{source}/pages/1").status_code == status, source
        assert client.get(f"/source-pages/src:pdf/{source}").status_code == status, source
        assert client.get(f"/source-words/src:pdf/{source}?page=1").status_code == status, source


def test_the_words_of_a_page_over_the_api(library) -> None:
    client, store, root = library
    _add(store, "src:pdf/a", NodeKind.paper, _pdf(root, make_pdf(["Title", FIRST])), [FIRST])
    words = client.get("/source-words/src:pdf/a?page=2").json()["words"]
    assert " ".join(word["text"] for word in words) == FIRST
    assert client.get("/source-words/src:pdf/a?page=3").status_code == 404
    for page in ("0", "x", ""):
        assert client.get(f"/source-words/src:pdf/a?page={page}").status_code == 422
    assert client.get("/source-words/src:pdf/a").status_code == 422


def test_a_note_called_pages_can_still_be_opened(library) -> None:
    client, store, root = library
    _add(store, "src:note/pages", NodeKind.note, root / "pages.md", ["Foam seals."])
    assert client.get("/sources/src:note/pages").json()["id"] == "src:note/pages"


def test_the_text_of_a_note_is_given_once_without_the_overlaps(library) -> None:
    client, store, root = library
    text = "# Meeting\n\n" + "\n".join(
        f"- Point {number}: something to do." for number in range(40)
    )
    chunks = [text[:600].strip(), text[450:1050].strip(), text[900:].strip()]
    _add(store, "src:note/m", NodeKind.note, root / "m.md", chunks)
    assert client.get("/source-text/src:note/m").json() == {
        "id": "src:note/m",
        "title": "A",
        "kind": "note",
        "text": text,
        "is_markdown": True,
    }
    _add(store, "src:note/plain", NodeKind.note, root / "plain.txt", ["# Not a heading"])
    assert client.get("/source-text/src:note/plain").json()["is_markdown"] is False
    assert client.get("/source-text/src:note/none").status_code == 404
