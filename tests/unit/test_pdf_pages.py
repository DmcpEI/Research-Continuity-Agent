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
from rca.extractors.pdf_pages import locate, page_png
from rca.store.graph_store import GraphStore
from tests.pdf_fixtures import _with_xref, make_pdf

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
    figure = f"q 0 0 50 50 re W n BT /F1 10 Tf 40 300 Td ({FIRST}) Tj ET Q".encode()
    pdf = make_pdf([FIRST])
    text = f"BT /F1 10 Tf 40 700 Td ({FIRST}) Tj ET".encode()
    pdf = pdf.replace(text, b"/Fig Do " + text).replace(
        b"<< /Length %d >>" % len(text), b"<< /Length %d >>" % (len(text) + 8)
    )
    pdf = pdf.replace(b"/Resources <<", b"/Resources << /XObject << /Fig 6 0 R >>")
    form = (
        b"6 0 obj\n<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Length %d"
        b" /Resources << /Font << /F1 5 0 R >> >> >>\nstream\n" % len(figure)
    )
    pdf = pdf.replace(b"xref\n0", form + figure + b"\nendstream\nendobj\nxref\n0", 1)
    path = _pdf(tmp_path, _with_xref(pdf))
    (box,) = locate(path, FIRST)["found"][0]["boxes"]
    assert box["y"] == pytest.approx(1 - 700 / 792, abs=0.02)


def test_a_page_as_a_picture(tmp_path: Path) -> None:
    path = _pdf(tmp_path, make_pdf([FIRST]).replace(b"[0 0 612 792]", b"[0 0 611 791]"))
    png = page_png(path, 1)
    width, height, rows = _pixels(png)
    assert (width, height) == (1222, 1582)
    assert len(rows) == height * (width * 3 + 1)
    assert page_png(path, 0) is None
    assert page_png(path, 2) is None


def test_a_huge_page_is_drawn_smaller(tmp_path: Path) -> None:
    path = _pdf(
        tmp_path, _with_xref(make_pdf([FIRST]).replace(b"[0 0 612 792]", b"[0 0 9000 6000]"))
    )
    width, height, _rows = _pixels(page_png(path, 1))
    assert max(width, height) == 2600


def test_a_file_that_is_not_a_pdf_is_refused(tmp_path: Path) -> None:
    path = _pdf(tmp_path, b"not a pdf")
    with pytest.raises(UnreadablePDFError):
        page_png(path, 1)
    with pytest.raises(UnreadablePDFError):
        locate(path, FIRST)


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


def test_the_text_of_a_note_is_given_once_without_the_overlaps(library) -> None:
    client, store, root = library
    text = "# Meeting\n\n" + "\n".join(
        f"- Point {number}: something to do." for number in range(40)
    )
    chunks = [text[:600].strip(), text[450:1050].strip(), text[900:].strip()]
    _add(store, "src:note/m", NodeKind.note, root / "m.md", chunks)
    assert client.get("/sources/src:note/m/text").json() == {
        "id": "src:note/m",
        "title": "A",
        "kind": "note",
        "text": text,
    }
    assert client.get("/sources/src:note/none/text").status_code == 404
