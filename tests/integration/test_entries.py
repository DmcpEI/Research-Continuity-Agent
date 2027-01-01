"""Questions, ideas and decisions, and what they rest on (step 72b), over a real store and API."""

from __future__ import annotations

import io
import sqlite3
import zipfile

import pytest

from rca.store.graph_store import GraphStore
from rca.store.notebook import NotebookStore
from tests.integration.test_highlights import mark
from tests.integration.test_notebook import book, ids, save, tag, write  # noqa: F401
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401


def keep(library: Library, kind: str = "decision", title: str = "Use 512 px", **more) -> str:  # noqa: F811
    reply = library.client.post("/notebook/entries", json={"kind": kind, "title": title} | more)
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def change(library: Library, entry: str, **values):  # noqa: F811
    return library.client.patch(f"/notebook/entries/{entry}", json=values)


def link(library: Library, entry: str, *add: str, remove=()):  # noqa: F811
    body = {"entry": entry, "add": list(add), "remove": list(remove)}
    return library.client.patch("/notebook/links", json=body)


def test_an_entry_from_nothing(library, book) -> None:  # noqa: F811
    entry = keep(library, "question", "  Does it\nslip? ", text="On **wet** boxes.\n")
    (item,) = book()["items"]
    assert item["id"] == entry
    assert item["kind"] == "question"
    assert item["title"] == "Does it slip?"
    assert item["text"] == "On **wet** boxes.\n"
    assert item["status"] == "open"
    assert (item["sources"], item["rests_on"], item["used_in"]) == ([], [], [])


def test_a_decision_leads_to_all_it_rests_on_and_back(library, book) -> None:  # noqa: F811
    papers = [
        library.add(f"{name}.pdf", f"{LONGER}\n{name}.") for name in ("boxbot", "b", "c", "d")
    ]
    note = library.add("week.md", "# Week 1\n\nIt slipped.")
    marked = f"highlight:{mark(library, papers[1]).json()['id']}"
    write(library, papers[2], "Slips too.")
    answer = save(library)  # cites the first
    question = keep(library, "question", "Which size?", links=[f"source:{papers[3]}"])
    rests_on = [marked, f"note:{papers[2]}", f"file:{note}", answer, question]
    decision = keep(library, links=rests_on)

    found = book(item=decision)["items"][0]
    assert {one["id"] for one in found["rests_on"]} == set(rests_on)
    assert not any("gone" in one for one in found["rests_on"])
    assert set(found["sources"]) == {*papers, note}
    for paper in papers:
        assert decision in ids(book(source_id=paper, kind="entry"))
    for item_id in rests_on:
        (used,) = book(item=item_id)["items"][0]["used_in"]
        assert (used["id"], used["text"], used["status"]) == (decision, "Use 512 px", "open")


def test_entries_that_rest_on_each_other(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    one = keep(library, "idea", "One", links=[f"source:{paper}"])
    two = keep(library, "idea", "Two", links=[one])
    assert link(library, one, two).status_code == 200
    assert [item["sources"] for item in book()["items"]] == [[paper], [paper]]
    assert link(library, one, one).status_code == 422


def test_what_is_gone_keeps_its_words(library, book) -> None:  # noqa: F811
    paper, other = library.add("boxbot.pdf", LONGER), library.add("two.pdf", LONGER + "\nMore.")
    highlight = mark(library, paper).json()
    marked = f"highlight:{highlight['id']}"
    write(library, other, "Slips too.")
    idea = keep(library, "idea", "Try rubber")
    decision = keep(library, links=[marked, f"source:{paper}", f"note:{other}", idea])
    before = {one["id"]: one for one in book(item=decision)["items"][0]["rests_on"]}

    write(library, other, "")
    library.client.delete(f"/notebook/entries/{idea}")
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    (item,) = book()["items"]
    rests_on = {one["id"]: one for one in item["rests_on"]}
    assert all(one["gone"] for one in rests_on.values())
    assert rests_on[marked]["text"] == highlight["text"]
    assert rests_on[f"source:{paper}"]["titles"] == before[marked]["titles"] == ["boxbot"]
    assert rests_on[f"note:{other}"]["text"] == "Slips too."
    assert rests_on[idea]["text"] == "Try rubber"
    assert item["sources"] == []  # nothing to open or to filter by

    assert library.add("boxbot.pdf", LONGER) == paper
    rests_on = {one["id"]: one for one in book()["items"][0]["rests_on"]}
    assert "gone" not in rests_on[f"source:{paper}"]


def test_links_are_added_once_and_taken_off(library, book) -> None:  # noqa: F811
    paper = f"source:{library.add('boxbot.pdf', LONGER)}"
    entry = keep(library)
    for _ in range(2):
        assert link(library, entry, paper).status_code == 200
    assert [one["id"] for one in book()["items"][0]["rests_on"]] == [paper]
    for _ in range(2):
        assert link(library, entry, remove=[paper]).status_code == 200
    assert book()["items"][0]["rests_on"] == []


def test_a_link_to_nothing_keeps_nothing(library, book) -> None:  # noqa: F811
    note = library.add("week.md", "# Week 1\n\nIt slipped.")
    for wrong in ("source:src:pdf/none", f"source:{note}", "highlight:0", "entry:0", "x", "%"):
        new = {"kind": "idea", "title": "Two", "links": [wrong]}
        assert library.client.post("/notebook/entries", json=new).status_code == 404, wrong
    assert ids(book(kind="entry")) == []  # nor the entry without its link
    answer = save(library)
    assert link(library, answer, f"file:{note}").status_code == 404
    assert link(library, "entry:0", f"file:{note}").status_code == 404


def test_what_changes_and_what_stays(library, book) -> None:  # noqa: F811
    paper = f"source:{library.add('boxbot.pdf', LONGER)}"
    entry = keep(library, "question", links=[paper])
    tag(library, entry, "grasping")
    before = book()["items"][0]
    assert change(library, entry, kind="decision", status="done").status_code == 200
    after = book(kind="decision", status="done", tag="grasping")["items"][0]
    assert after == before | {"kind": "decision", "status": "done", "label": "done"}
    assert book(status="open")["items"] == []


def test_words_of_another_window_are_not_written_over(library, book) -> None:  # noqa: F811
    entry = keep(library)
    seen = book()["items"][0]["updated_at"]
    assert change(library, entry, title="Mine", text="Why", seen=seen).status_code == 200
    # The reply was lost and it is sent again: nothing is in the way.
    assert change(library, entry, title="Mine", text="Why", seen=seen).status_code == 200
    assert change(library, entry, title="Other", seen=seen).status_code == 409
    assert change(library, entry, status="done", seen=seen).status_code == 200  # no words
    item = book()["items"][0]
    assert (item["title"], item["text"], item["status"]) == ("Mine", "Why", "done")
    assert change(library, entry, title="Other", seen=item["updated_at"]).status_code == 200


def test_removed_with_its_tags_and_links(library, book) -> None:  # noqa: F811
    paper = f"source:{library.add('boxbot.pdf', LONGER)}"
    entry = keep(library, links=[paper])
    tag(library, entry, "grasping")
    answer = save(library)
    for _ in range(2):
        assert library.client.delete(f"/notebook/entries/{entry}").status_code == 200
    assert ids(book()) == [answer]
    assert change(library, entry, status="done").status_code == 404
    with sqlite3.connect(library.settings.graph_db_path) as connection:
        assert connection.execute("SELECT count(*) FROM links").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM tags").fetchone() == (0,)


def test_an_answer_and_an_entry_are_not_each_other(library, book) -> None:  # noqa: F811
    answer, entry = save(library), keep(library)
    as_entry, as_answer = answer.replace("answer:", "entry:"), entry.replace("entry:", "answer:")
    assert change(library, as_entry, title="x").status_code == 404
    assert tag(library, as_answer, "x").status_code == 404
    library.client.delete(f"/notebook/entries/{as_entry}")
    library.client.delete(f"/notebook/answers/{as_answer}")
    assert set(ids(book())) == {answer, entry}
    saved = library.client.get("/notebook/answers").json()["answers"]
    assert [(one["id"], one["is_used"]) for one in saved] == [(answer, False)]
    link(library, entry, answer)
    assert library.client.get("/notebook/answers").json()["answers"][0]["is_used"]


def test_entries_are_searched(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    entry = keep(
        library, title="Decisão final", text="Por causa do atrito", links=[f"source:{paper}"]
    )
    title = book()["items"][0]["titles"][0]
    for words in ("decisao", "ATRITO final", title):
        assert ids(book(q=words)) == [entry]
    assert ids(book(q="grasp")) == []


@pytest.mark.parametrize(
    "new",
    [
        {"title": " \n "},
        {"title": ""},
        {"title": "x" * 501},
        {"text": "x" * 20_001},
        {"kind": "answer"},
        {"status": "maybe"},
        {"links": [""]},
        {"links": "source:x"},
    ],
)
def test_what_the_app_sends_is_checked(library, book, new) -> None:  # noqa: F811
    body = {"kind": "idea", "title": "Try"} | new
    assert library.client.post("/notebook/entries", json=body).status_code == 422
    assert book()["kept"] == 0


def test_half_a_character_is_kept_as_a_mark(library, book) -> None:  # noqa: F811
    body = b'{"kind": "idea", "title": "Try \\ud83d", "text": "\\ud83d"}'
    headers = {"Content-Type": "application/json"}
    reply = library.client.post("/notebook/entries", content=body, headers=headers)
    assert reply.status_code == 200
    assert book()["items"][0]["title"] == "Try \ufffd"


def test_a_library_from_before_keeps_its_answers(library, book) -> None:  # noqa: F811
    answer = save(library)
    path = library.settings.graph_db_path
    with sqlite3.connect(path) as connection:
        new = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND sql LIKE '%happened%'"
        for name in ("entries_links", *(row[0] for row in connection.execute(new).fetchall())):
            connection.execute(f"DROP TRIGGER {name}")
        connection.execute("DROP TABLE links")
        connection.execute("ALTER TABLE entries DROP COLUMN status")
        connection.execute("ALTER TABLE entries DROP COLUMN updated_at")
    connection.close()
    notebook = NotebookStore(GraphStore(path).connect)
    entry = notebook.add_entry("decision", "Use it", links=[answer])
    found = notebook.find()["items"]
    assert [item["id"] for item in found] == [entry, answer]
    assert found[1]["used_in"][0]["id"] == entry


def test_it_is_in_the_backup(library, book) -> None:  # noqa: F811
    paper = f"source:{library.add('boxbot.pdf', LONGER)}"
    entry = keep(library, links=[paper])
    archive = zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content))
    (name,) = [name for name in archive.namelist() if name.endswith("graph.sqlite3")]
    copy = library.folder / "copy.sqlite3"
    copy.write_bytes(archive.read(name))
    (item,) = NotebookStore(GraphStore(copy).connect).find()["items"]
    assert (item["id"], [one["id"] for one in item["rests_on"]]) == (entry, [paper])


def test_an_entry_sent_twice_is_one(library, book) -> None:  # noqa: F811
    """The reply to the first was lost, and the words were changed before it was sent again."""
    first = keep(library, "idea", "Use rubber", id="entry-12345678")
    paper = library.add("bags.pdf", LONGER)
    again = keep(
        library, "decision", "Use soft rubber", id="entry-12345678", links=[f"source:{paper}"]
    )
    assert again == first == "entry:entry-12345678"
    (item,) = book(kind="entry")["items"]
    assert (item["kind"], item["title"]) == ("decision", "Use soft rubber")
    assert [linked["id"] for linked in item["rests_on"]] == [f"source:{paper}"]
    for wrong in ("short", "a/b/c/d/e/f", "é" * 12):
        body = {"kind": "idea", "title": "x", "id": wrong}
        assert library.client.post("/notebook/entries", json=body).status_code == 422


def test_ids_that_cannot_be_are_refused_and_do_not_fail(library) -> None:  # noqa: F811
    paper = library.add("bags.pdf", LONGER)
    highlight = mark(library, paper).json()["id"]
    for other in (f"highlight:{highlight}", "highlight:nothing", "answer:nothing"):
        reply = library.client.patch(f"/notebook/entries/{other}", json={"title": "x"})
        assert reply.status_code == 404, other
    own = keep(library, "idea", "Use rubber")
    half = b'{"entry": "%s", "add": ["highlight:\\ud83d"]}' % own.encode()
    headers = {"Content-Type": "application/json"}
    assert library.client.patch("/notebook/links", content=half, headers=headers).status_code == 404
