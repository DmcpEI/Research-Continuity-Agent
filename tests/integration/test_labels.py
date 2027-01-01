"""Categories and statuses of one's own (step 66a-3), over a real store and API: whatever is done
to a name, nothing that has it is lost."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from rca.retrieval.entries import entry_passages, how_they_stand, write_list
from rca.retrieval.own_notes import kept_passages
from rca.store.graph_store import GraphStore
from rca.store.labels import DEFAULTS, LabelStore
from rca.store.notebook import NotebookStore
from tests.integration.test_entries import change, keep, link
from tests.integration.test_highlights import PLACE, listed, mark
from tests.integration.test_notebook import book, ids, tag, write  # noqa: F401
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401

JSON = {"Content-Type": "application/json"}


def labels(library: Library, of: str = "highlight") -> list[dict]:  # noqa: F811
    return library.client.get("/labels").json()[of]


def names(library: Library, of: str = "highlight") -> list[str]:  # noqa: F811
    return [label["name"] for label in labels(library, of)]


def add(library: Library, name: str, of: str = "highlight", **more):  # noqa: F811
    more = more or ({"colour": "teal"} if of == "highlight" else {})
    return library.client.post(f"/labels/{of}", json={"name": name} | more)


def added(library: Library, name: str, of: str = "highlight", **more) -> str:  # noqa: F811
    reply = add(library, name, of, **more)
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def put(library: Library, label: str, of: str = "highlight", **values):  # noqa: F811
    return library.client.patch(f"/labels/{of}/{label}", json=values)


def remove(library: Library, label: str, of: str = "highlight", **to):  # noqa: F811
    return library.client.delete(f"/labels/{of}/{label}", params=to)


def read_as(library: Library, paper: str, status: str):  # noqa: F811
    return library.client.patch(f"/paper-work/{paper}", json={"reading_status": status})


def test_a_library_starts_with_the_names_it_had(library) -> None:  # noqa: F811
    assert names(library) == ["Important", "Method", "Result", "Limitation"]
    assert names(library, "reading") == ["To read", "Reading", "Read"]
    assert names(library, "decision") == ["To decide", "Decided", "Taken back"]
    assert labels(library)[0] == {
        "id": "important",
        "name": "Important",
        "used": 0,
        "colour": "orange",
    }
    assert labels(library, "idea")[1] == {
        "id": "done",
        "name": "Worked",
        "used": 0,
        "means": "done",
    }
    assert labels(library, "reading")[0] == {"id": "to_read", "name": "To read", "used": 0}


def test_nothing_on_a_highlight_is_lost_by_what_is_done_to_its_category(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mine = added(library, "  To \n cite ")
    marked = mark(library, paper, kind=mine).json()["id"]
    item = f"highlight:{marked}"
    note = {"note": "For chapter 2", "note_before": ""}
    library.client.patch(f"/highlight/{marked}", json=note)
    tag(library, item, "thesis")
    decision = keep(library, links=[item])
    before = listed(library, paper)

    assert put(library, mine, name="Cite this", colour="pink", place=0).status_code == 200
    assert [label["name"] for label in labels(library)][:2] == ["Cite this", "Important"]
    assert labels(library)[0] == {"id": mine, "name": "Cite this", "used": 1, "colour": "pink"}
    assert listed(library, paper) == before
    assert ids(book(label=mine)) == [item]

    refused = remove(library, mine)
    assert refused.status_code == 409
    assert listed(library, paper) == before
    assert remove(library, mine, to="nothing").status_code == 422
    assert remove(library, mine, to=mine).status_code == 422
    assert listed(library, paper) == before
    for _ in range(2):  # a second window removes it too
        assert remove(library, mine, to="method").status_code == 200
    assert "Cite this" not in names(library)
    assert listed(library, paper) == [before[0] | {"kind": "method"}]
    (now,) = book(label="method")["items"]
    assert (now["id"], now["note"], now["tags"]) == (item, "For chapter 2", ["thesis"])
    assert [one["id"] for one in now["used_in"]] == [decision]


def test_what_rca_comes_with_can_go_and_does_not_come_back(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mark(library, paper, kind="important")
    for gone in ("method", "result", "limitation"):
        assert remove(library, gone).status_code == 200
    last = remove(library, "important")
    assert (last.status_code, "has to stay" in last.json()["detail"]) == (422, True)
    mine = added(library, "Mine")
    assert remove(library, "important", to=mine).status_code == 200
    put(library, mine, name="Important")  # its name is free again
    for own in ("to_read", "reading", "read"):  # all of them, for who does not use any
        assert remove(library, own, "reading").status_code == 200

    GraphStore(library.settings.graph_db_path)  # RCA starts again
    assert [(label["id"], label["name"]) for label in labels(library)] == [(mine, "Important")]
    assert labels(library, "reading") == []
    assert listed(library, paper)[0]["kind"] == mine


def test_a_removed_one_is_refused_and_nothing_is_written(library) -> None:  # noqa: F811
    """A window that was open before still offers it."""
    paper = library.add("boxbot.pdf", LONGER)
    marked = mark(library, paper).json()["id"]
    remove(library, "result")
    remove(library, "reading", "reading")
    work = {"reading_status": "reading", "notes": "typed"}
    waiting = added(library, "Waiting", "idea", means="open")
    idea = keep(library, "idea")
    remove(library, waiting, "idea")
    other = {"first_page": 6, "first_word": 0, "last_page": 6, "last_word": 1}
    for reply in (
        library.client.patch(f"/highlight/{marked}", json={"kind": "result", "note": "typed"}),
        mark(library, paper, kind="result"),  # the same words again
        mark(library, paper, other, "Trial 4", "result"),
        library.client.patch(f"/paper-work/{paper}", json=work),
        change(library, idea, status=waiting, title="typed"),
        library.client.post(
            "/notebook/entries", json={"kind": "idea", "title": "New", "status": waiting}
        ),
        put(library, "result", name="Back"),
    ):
        assert reply.status_code == 422, reply.text
        assert "was removed" in reply.json()["detail"]
    [kept] = listed(library, paper)
    assert (kept["kind"], kept["note"]) == ("method", "")
    assert library.client.get(f"/paper-work/{paper}").json()["notes"] == ""
    assert [label["used"] for label in labels(library, "idea")] == [1, 0, 0]


@pytest.mark.parametrize(
    ("of", "body"),
    [
        ("highlight", {"name": " \n ", "colour": "teal"}),
        ("highlight", {"name": "\u200b\u200d", "colour": "teal"}),
        ("highlight", {"name": "x" * 41, "colour": "teal"}),
        ("highlight", {"name": "mÉthod", "colour": "teal"}),  # as "Method"
        ("highlight", {"name": "No colour"}),
        ("highlight", {"name": "Free colour", "colour": "#ff0000"}),
        ("highlight", {"name": "Meaning", "colour": "teal", "means": "open"}),
        ("highlight", {"name": 3, "colour": "teal"}),
        ("highlight", {}),
        ("reading", {"name": "Coloured", "colour": "teal"}),
        ("reading", {"name": "Meaning", "means": "done"}),
        ("idea", {"name": "No meaning"}),
        ("idea", {"name": "Other", "means": "maybe"}),
        ("note", {"name": "No such list"}),
        ("idea", {"name": "With a text", "means": "open", "text": "x"}),
        ("template", {"name": "Meaning", "means": "open"}),
        ("template", {"name": "Coloured", "colour": "teal"}),
        ("template", {"name": "meeting"}),  # as "Meeting"
        ("template", {"name": "Long", "text": "x" * 20_001}),
        ("template", {"name": "Not a text", "text": ["x"]}),
    ],
)
def test_what_is_no_name_is_refused(library, of, body) -> None:  # noqa: F811
    before = library.client.get("/labels").json()
    assert library.client.post(f"/labels/{of}", json=body).status_code == 422
    assert library.client.get("/labels").json() == before


def test_names_are_kept_as_written_and_limited(library) -> None:  # noqa: F811
    added(library, "À citer 📌 <b>&\x00")
    assert names(library)[-1] == "À citer 📌 <b>&"
    # Nothing in it that cannot be seen; the joiner of an emoji stays, and か is not が.
    for typed, kept in (
        ("\x00 Met\u200bhods", "Methods"),
        ("\u202e\ufeffCheck", "Check"),
        ("👩\u200d🔬 lab", "👩\u200d🔬 lab"),
        ("か", "か"),
        ("が", "が"),
    ):
        added(library, typed)
        assert names(library)[-1] == kept
    assert add(library, "\u200bmethod\u200b").status_code == 422
    added(library, "x" * 40)
    half = '{"name": "\\ud83d half", "colour": "teal"}'  # of an emoji, which could not be sent back
    assert library.client.post("/labels/highlight", content=half, headers=JSON).status_code == 200
    assert add(library, "x" * 40).status_code == 422
    assert put(library, "method", name="RESULT").status_code == 422
    assert put(library, "method", name="METHOD").status_code == 200  # its own
    for number in range(30 - len(labels(library))):
        added(library, f"Mine {number}")
    assert add(library, "One more").status_code == 422
    assert put(library, "reading", "reading", colour="teal").status_code == 422


def test_the_order_is_the_users(library) -> None:  # noqa: F811
    put(library, "limitation", place=1)
    assert names(library) == ["Important", "Limitation", "Method", "Result"]
    put(library, "important", place=1000)
    assert names(library) == ["Limitation", "Method", "Result", "Important"]
    remove(library, "method")
    added(library, "Last")
    put(library, "result", place=0)
    assert names(library) == ["Result", "Limitation", "Important", "Last"]
    assert put(library, "result", place=-1).status_code == 422


def test_two_with_one_name_at_the_same_moment_are_one(library) -> None:  # noqa: F811
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: add(library, "Twice").status_code, range(8)))
    assert sorted(codes) == [200] + [422] * 7
    assert names(library).count("Twice") == 1


def test_marking_while_the_category_goes_loses_nothing(library) -> None:  # noqa: F811
    """Whichever comes first: no highlight is left with a category that is gone."""
    paper = library.add("boxbot.pdf", LONGER)
    marked = mark(library, paper).json()["id"]
    for number in range(8):
        mine = added(library, f"Mine {number}")
        with ThreadPoolExecutor(2) as pool:
            on = pool.submit(library.client.patch, f"/highlight/{marked}", json={"kind": mine})
            off = pool.submit(remove, library, mine, to="method")
            assert (on.result().status_code, off.result().status_code) in {(200, 200), (422, 200)}
        assert listed(library, paper)[0]["kind"] == "method"


def test_papers_keep_their_status_or_get_another(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mine = added(library, "For chapter 2", "reading")
    write(library, paper, "My notes.")
    assert read_as(library, paper, mine).json()["reading_status"] == mine
    assert library.client.get("/sources").json()[0]["reading_status"] == mine
    assert remove(library, mine, "reading").status_code == 409
    assert remove(library, mine, "reading", to="read").status_code == 200
    assert library.client.get(f"/paper-work/{paper}").json()["reading_status"] == "read"
    assert remove(library, "read", "reading", to="").status_code == 200  # none
    now = library.client.get(f"/paper-work/{paper}").json()
    assert (now["reading_status"], now["notes"]) == ("", "My notes.")
    assert read_as(library, paper, "").status_code == 200


def test_a_status_of_ones_own_counts_as_what_it_means(library, book) -> None:  # noqa: F811
    waiting = added(library, "Waiting for supervisor", "decision", means="open")
    decision = keep(library, status=waiting, text="Ask on Monday.")
    other = keep(library, title="Use a gripper", status="done")
    assert ids(book(kind="decision", status="open")) == ids(book(label=waiting)) == [decision]
    (item,) = book(item=decision)["items"]
    assert (item["status"], item["label"]) == ("open", waiting)
    assert ids(book(kind="decision", label="done")) == [other]

    change(library, decision, kind="question")  # which has no such status
    (item,) = book(item=decision)["items"]
    assert (item["status"], item["label"], item["text"]) == ("open", "open", "Ask on Monday.")
    change(library, decision, kind="decision", status=waiting)
    final = added(library, "Final", "decision", means="done")
    updated = book(item=decision)["items"][0]["updated_at"]
    assert remove(library, waiting, "decision").status_code == 409
    assert remove(library, waiting, "decision", to=final).status_code == 200
    (item,) = book(item=decision)["items"]
    assert (item["status"], item["label"], item["updated_at"]) == ("done", final, updated)


def test_each_meaning_keeps_a_status(library, book) -> None:  # noqa: F811
    """RCA itself makes open ones: a question that was not answered."""
    refused = remove(library, "open", "question")
    assert (refused.status_code, "counts as open" in refused.json()["detail"]) == (422, True)
    old = keep(library, "question", "Old?")
    mine = added(library, "To find out", "question", means="open")
    assert remove(library, "open", "question", to=mine).status_code == 200
    new = keep(library, "question", "New?")  # says "open", as every window that is still open
    assert {item["id"]: item["label"] for item in book(kind="question")["items"]} == {
        old: mine,
        new: mine,
    }
    change(library, new, status="done")
    idea = keep(library, "idea", "An idea")
    change(library, idea, kind="question")
    assert book(item=idea)["items"][0]["label"] == mine


def test_sent_again_an_entry_keeps_the_status_it_got(library, book) -> None:  # noqa: F811
    waiting = added(library, "Waiting", "idea", means="open")
    entry = keep(library, "idea", id="entry-00000001")
    change(library, entry, status=waiting)
    keep(library, "idea", "Other words", id="entry-00000001")
    assert book(item=entry)["items"][0]["label"] == waiting
    keep(library, "question", "Other words?", id="entry-00000001")  # which has no "Waiting"
    assert book(item=entry)["items"][0]["label"] == "open"
    change(library, entry, status="done")
    keep(library, "idea", "Other words", id="entry-00000001")  # as what it means
    (item,) = book(item=entry)["items"]
    assert (item["kind"], item["status"], item["label"]) == ("idea", "done", "done")


def test_what_an_earlier_version_wrote_is_put_right(library, book) -> None:  # noqa: F811
    """It knows its own names only, and not the label of an entry."""
    paper = library.add("boxbot.pdf", LONGER)
    marked = mark(library, paper, kind="result").json()["id"]
    read_as(library, paper, "reading")
    waiting = added(library, "Waiting", "decision", means="open")
    final = added(library, "Final", "decision", means="done")
    decision = keep(library, status=waiting)
    question = keep(library, "question", "Why?", status="dropped")
    for of, label, to in (
        ("highlight", "method", None),
        ("highlight", "important", None),
        ("reading", "read", None),
        ("decision", "done", final),
    ):
        assert remove(library, label, of, **({"to": to} if to else {})).status_code == 200
    with sqlite3.connect(library.settings.graph_db_path) as db:
        db.execute("UPDATE highlights SET kind = 'method'")
        db.execute("UPDATE paper_work SET reading_status = 'read'")
        db.execute("UPDATE entries SET status = 'done' WHERE kind = 'decision'")
    GraphStore(library.settings.graph_db_path)
    assert names(library) == ["Method", "Result", "Limitation"]  # not the other that was removed
    assert [one["kind"] for one in listed(library, paper) if one["id"] == marked] == ["method"]
    assert {one["id"]: one["used"] for one in labels(library, "reading")}["read"] == 1
    (item,) = book(item=decision)["items"]
    assert (item["status"], item["label"]) == ("done", final)
    assert book(item=question)["items"][0]["label"] == "dropped"


def test_a_library_of_before_opens_with_all_it_had(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    marked = mark(library, paper, kind="limitation").json()["id"]
    read_as(library, paper, "reading")
    entry = keep(library, status="dropped", links=[f"highlight:{marked}"])
    with sqlite3.connect(library.settings.graph_db_path) as db:  # as version 1.6 left it
        new = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND sql LIKE '%happened%'"
        for (name,) in db.execute(new).fetchall():
            db.execute(f"DROP TRIGGER {name}")
        db.execute("DROP TABLE happened")
        db.execute("DROP TABLE labels")
        db.execute("ALTER TABLE entries DROP COLUMN label")
    GraphStore(library.settings.graph_db_path)
    assert listed(library, paper)[0]["kind"] == "limitation"
    (item,) = book(item=entry)["items"]
    assert (item["status"], item["label"]) == ("dropped", "dropped")
    assert labels(library, "decision")[2]["used"] == 1
    mine = added(library, "No longer", "decision", means="dropped")
    assert remove(library, "dropped", "decision").status_code == 409
    remove(library, "dropped", "decision", to=mine)
    assert book(item=entry)["items"][0]["label"] == mine
    with sqlite3.connect(library.settings.graph_db_path) as db:
        done = db.execute("SELECT what FROM happened WHERE item = ?", (entry,)).fetchall()
    assert done == [("made",)]  # the one date it had; the status is no change by the user


def test_a_start_that_was_cut_off_is_made_up_for(library) -> None:  # noqa: F811
    with sqlite3.connect(library.settings.graph_db_path) as db:
        db.execute("DELETE FROM labels WHERE id IN ('method', 'open')")
    remove(library, "result")
    GraphStore(library.settings.graph_db_path)
    assert names(library) == ["Important", "Method", "Limitation"]
    assert len(labels(library, "idea")) == 3


def said_of(library: Library) -> tuple[list[str], list[str], str, str]:  # noqa: F811
    """What a model or the user reads about what is kept."""
    store = GraphStore(library.settings.graph_db_path)
    kept = [one["under"] for one in kept_passages(*store.kept_about_papers(), with_plain=True)]
    entries = NotebookStore(store.connect).entries()
    under = [one["under"].split(", written")[0] for one in entry_passages(entries, with_open=True)]
    return kept, under, how_they_stand(entries), write_list(entries, ["decision"], "open")[0]


def test_answers_say_the_users_name_beside_what_it_means(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mark(library, paper)
    first = keep(library)
    before = said_of(library)
    assert before[0] == ["Highlighted as a method on page 6"]
    assert before[1] == ["decision, still to decide"]
    assert "(" not in before[3].split("[[")[0]

    waiting = added(library, "Waiting for *A*", "decision", means="open")
    put(library, "method", name="How")
    change(library, first, status=waiting)
    kept, under, stand, as_list = said_of(library)
    assert kept == ["Highlighted as “How” on page 6"]
    assert under == ["decision, still to decide (“Waiting for *A*”)"]
    assert stand == "In your Notebook: “Use 512 px” is still to decide (“Waiting for \\*A\\*”)."
    assert "- **Use 512 px** (“Waiting for \\*A\\*”) [[" in as_list

    second = keep(library, title="Second", links=[first])
    assert second
    entries = NotebookStore(GraphStore(library.settings.graph_db_path).connect).entries()
    text = next(p["text"] for p in entry_passages(entries, True) if p["title"] == "Second")
    assert "- decision, still to decide (“Waiting for *A*”): Use 512 px" in text


def test_another_name_does_not_make_a_cited_passage_changed(library) -> None:  # noqa: F811
    entry = keep(library)
    store = NotebookStore(GraphStore(library.settings.graph_db_path).connect)
    [before] = entry_passages(store.entries(), True)
    put(library, "open", "decision", name="Undecided")
    [after] = entry_passages(store.entries(), True)
    assert before["under"] != after["under"]
    assert before["own"] == after["own"]
    assert entry


def test_links_and_backups_hold_the_names(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mine = added(library, "Mine")
    marked = f"highlight:{mark(library, paper, PLACE, kind=mine).json()['id']}"
    entry = keep(library)
    link(library, entry, marked)
    assert book(item=entry)["items"][0]["rests_on"][0]["highlight_kind"] == mine
    with sqlite3.connect(library.settings.graph_db_path) as db:
        count = db.execute("SELECT count(*) FROM labels").fetchone()[0]
    assert count == len(DEFAULTS) + 1  # in the file a backup copies
    assert (
        LabelStore(GraphStore(library.settings.graph_db_path).connect).all()["highlight"][-1][
            "used"
        ]
        == 1
    )


def test_templates_are_the_users(library) -> None:  # noqa: F811
    """Step 72d: RCA's own can be changed and removed, and do not come back."""
    assert names(library, "template") == ["Meeting", "Paper notes", "Experiment", "Week"]
    assert all(row["text"].startswith("# ") for row in labels(library, "template"))
    text = "# Diary {date}\n\n\tWeather: ☀️\n"
    mine = added(library, "Diary", "template", text=text.replace("\n", "\r\n"))
    assert put(library, "week", "template", text="", name="Empty").status_code == 200
    remove(library, "meeting", "template")
    put(library, mine, "template", place=0)
    assert put(library, "method", text="x").status_code == 422
    assert put(library, mine, "template", text="x" * 20_001).status_code == 422
    assert put(library, "meeting", "template", text="x").status_code == 404
    # Another window changed it: not replaced unseen.
    assert put(library, mine, "template", text="b", text_before="a").status_code == 409
    assert put(library, mine, "template", text=text, text_before="a").status_code == 200
    assert put(library, mine, "template", text="b", text_before=text).status_code == 200
    assert put(library, mine, "template", text=text, text_before="b").status_code == 200
    GraphStore(library.settings.graph_db_path)  # a restart
    rows = [(row["id"], row["name"], row["used"]) for row in labels(library, "template")]
    assert rows == [
        (mine, "Diary", 0),
        ("paper", "Paper notes", 0),
        ("experiment", "Experiment", 0),
        ("week", "Empty", 0),
    ]
    assert [labels(library, "template")[place]["text"] for place in (0, 3)] == [text, ""]
    assert "text" not in labels(library)[0]


def test_a_library_of_version_1_7_gets_the_templates(library) -> None:  # noqa: F811
    put(library, "method", name="How")
    with sqlite3.connect(library.settings.graph_db_path) as db:
        db.execute("DELETE FROM labels WHERE list = 'template'")
        db.execute("ALTER TABLE labels DROP COLUMN text")
    GraphStore(library.settings.graph_db_path)
    assert names(library) == ["Important", "How", "Result", "Limitation"]
    assert [row["text"][:9] for row in labels(library, "template")] == [
        "# Meeting", "# Notes o", "# Experim", "# Week of",
    ]  # fmt: skip
