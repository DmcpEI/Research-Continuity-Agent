"""Highlights are kept with their paper and come back at their words (step 66a-2)."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from rca.store.graph_store import GraphStore
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401
from tests.pdf_fixtures import make_pdf

WORDS = "Trial 4 moved crate 28 to shelf 12."  # the whole of page 6
PLACE = {"first_page": 6, "first_word": 2, "last_page": 6, "last_word": 4}


def mark(library: Library, paper: str, place=PLACE, text="moved crate 28", kind="method"):  # noqa: F811
    new = {"source_id": paper, "kind": kind, "place": place, "text": text}
    return library.client.post("/highlights", json=new)


def listed(library: Library, paper: str) -> list[dict]:  # noqa: F811
    reply = library.client.get(f"/highlights/{paper}")
    assert reply.status_code == 200, reply.text
    return reply.json()["highlights"]


def test_kept_changed_listed_in_reading_order_and_removed(library: Library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    empty = library.client.get(f"/highlights/{paper}").json()
    assert (empty["highlights"], empty["is_pdf_read"]) == ([], True)
    first = mark(library, paper).json()
    assert (first["text"], first["kind"], first["note"]) == ("moved crate 28", "method", "")
    assert (first["page"], first["place"]) == (6, PLACE)
    early = {"first_page": 1, "first_word": 0, "last_page": 2, "last_word": 0}
    text = "BoxBot packs porous boxes with a parallel gripper and fails on wet boxes. Trial"
    second = mark(library, paper, early, text, "important").json()
    assert [item["id"] for item in listed(library, paper)] == [second["id"], first["id"]]
    assert library.client.get("/sources").json()[0]["highlight_count"] == 2

    note = {"note": "Ask User A: ünïcode\n\n why?", "note_before": ""}
    changed = library.client.patch(f"/highlight/{first['id']}", json=note).json()
    assert changed == {"id": first["id"], "kind": "method", "note": note["note"]}
    library.client.patch(f"/highlight/{first['id']}", json={"kind": "limitation"})
    kept = listed(library, paper)[1]
    assert (kept["kind"], kept["note"]) == ("limitation", note["note"])

    for _ in range(2):  # a second window removes it too
        assert library.client.delete(f"/highlight/{first['id']}").status_code == 200
    assert [item["id"] for item in listed(library, paper)] == [second["id"]]
    gone = library.client.patch(f"/highlight/{first['id']}", json={"note": "late"})
    assert (gone.status_code, gone.json()["detail"]) == (404, "This highlight was removed.")


def test_a_note_changed_in_another_window_is_not_replaced(library: Library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    url = f"/highlight/{mark(library, paper).json()['id']}"
    assert library.client.patch(url, json={"note": "One", "note_before": ""}).status_code == 200
    late = library.client.patch(url, json={"note": "Two", "note_before": ""})
    assert late.status_code == 409
    assert listed(library, paper)[0]["note"] == "One"
    # The same one again, because its answer was lost on the way.
    assert library.client.patch(url, json={"note": "One", "note_before": ""}).status_code == 200


def test_the_same_words_marked_twice_are_one_highlight(library: Library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda _: mark(library, paper), range(6)))
    assert {reply.status_code for reply in replies} == {200}
    library.client.patch(f"/highlight/{replies[0].json()['id']}", json={"note": "Mine"})
    again = mark(library, paper, kind="result").json()
    assert (again["kind"], again["note"]) == ("result", "Mine")
    assert [item["kind"] for item in listed(library, paper)] == ["result"]


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"text": "moved crate 29"}, 409),
        ({"place": PLACE | {"last_word": 99}}, 409),
        ({"place": PLACE | {"first_page": 99, "last_page": 99}}, 409),
        ({"place": PLACE | {"first_word": -1}}, 422),
        ({"kind": "nice"}, 422),
        ({"text": ""}, 422),
        ({"text": "x" * 4001}, 422),
        ({"source_id": "src:pdf/none"}, 404),
    ],
)
def test_what_cannot_be_marked_is_refused(library: Library, change: dict, status: int) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    new = {"source_id": paper, "kind": "method", "place": PLACE, "text": "moved crate 28"}
    assert library.client.post("/highlights", json=new | change).status_code == status
    assert listed(library, paper) == []
    note = library.add("note.md")
    assert library.client.get(f"/highlights/{note}").status_code == 404


def test_at_the_same_words_after_a_restart_a_reread_a_new_version_and_a_backup(
    library: Library,  # noqa: F811
) -> None:
    paper = library.add("boxbot.pdf", LONGER)
    mine = mark(library, paper).json()
    library.client.patch(f"/highlight/{mine['id']}", json={"note": "Mine"})
    kept = listed(library, paper)
    library.open()
    assert listed(library, paper) == kept
    assert library.client.post("/sources/reread", json={"source_id": paper}).status_code == 200
    assert listed(library, paper) == kept

    # A new version with a page in front: the words are on page 7 now.
    path = library.folder / "papers" / "boxbot.pdf"
    path.parent.mkdir()
    for text in (LONGER, f"A new first page.\n{LONGER}"):
        path.write_bytes(make_pdf(text.split("\n")))
        assert library.ingest.ingest_path(path).source_id == paper
    moved = listed(library, paper)[0]
    there = PLACE | {"first_page": 7, "last_page": 7}
    assert (moved["place"], moved["page"], moved["note"]) == (there, 7, "Mine")
    # Marked there once more, it is still the one with my note.
    assert mark(library, paper, there).json()["id"] == mine["id"]

    # And one without them: kept, with the page it was on, and said to be lost.
    path.write_bytes(make_pdf(LONGER.replace(WORDS, "Trial 4 failed.").split("\n")))
    assert library.ingest.ingest_path(path).source_id == paper
    lost = listed(library, paper)[0]
    assert (lost["place"], lost["page"], lost["text"]) == (None, 6, "moved crate 28")

    with zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)) as backup:
        name = next(n for n in backup.namelist() if n.endswith("graph.sqlite3"))
        copy = library.folder / "copy.sqlite3"
        copy.write_bytes(backup.read(name))
    with sqlite3.connect(copy) as connection:
        rows = connection.execute("SELECT source_id, text, note FROM highlights").fetchall()
    connection.close()
    assert rows == [(paper, "moved crate 28", "Mine")]


def test_words_and_places_say_which_file_they_are_of(library: Library) -> None:  # noqa: F811
    path = library.folder / "papers" / "boxbot.pdf"
    path.parent.mkdir()
    seen = []
    for text in (LONGER, f"A new first page.\n{LONGER}"):
        path.write_bytes(make_pdf(text.split("\n")))
        paper = library.ingest.ingest_path(path).source_id
        words = library.client.get(f"/source-words/{paper}?page=1").json()["file_version"]
        assert library.client.get(f"/highlights/{paper}").json()["file_version"] == words
        seen.append(words)
    assert seen[0] != seen[1]


def test_what_goes_away_while_it_is_marked_is_not_kept(library: Library) -> None:  # noqa: F811
    marked = {"text": "x", "text_before": "", "text_after": "", "alike": 1, "version": ""} | PLACE
    store = GraphStore(library.settings.graph_db_path)
    assert store.add_highlight("src:pdf/none", "method", marked) is None


def test_words_without_a_letter_are_refused_with_a_reason(library: Library) -> None:  # noqa: F811
    paper = library.add("dash.pdf", "One - two")
    there = {"first_page": 1, "first_word": 1, "last_page": 1, "last_word": 1}
    reply = mark(library, paper, there, "-")
    assert reply.status_code == 422
    assert reply.json()["detail"].startswith("There is nothing in these words")


def test_without_its_pdf_a_highlight_is_not_called_lost(library: Library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mark(library, paper)
    for file in library.folder.rglob("boxbot*.pdf"):
        file.unlink()
    reply = library.client.get(f"/highlights/{paper}").json()
    assert reply["is_pdf_read"] is False
    assert (reply["highlights"][0]["place"], reply["highlights"][0]["page"]) == (None, 6)


def test_removing_a_paper_removes_its_highlights(library: Library) -> None:  # noqa: F811
    paper, other = (
        library.add("boxbot.pdf", LONGER),
        library.add("cratebot.pdf", f"Crates\n{WORDS}"),
    )
    mark(library, paper)
    there = PLACE | {"first_page": 2, "last_page": 2}
    assert mark(library, other, there).status_code == 200
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    assert library.client.get(f"/highlights/{paper}").status_code == 404
    assert mark(library, paper).status_code == 404
    assert library.add("boxbot.pdf", LONGER) == paper
    assert listed(library, paper) == []
    assert len(listed(library, other)) == 1
