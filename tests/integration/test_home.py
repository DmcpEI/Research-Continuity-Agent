"""Home (step 73): what happened and when, what was worked on last, what is open, over a real store
and API."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from rca.store.graph_store import GraphStore
from tests.integration.test_entries import change, keep, link
from tests.integration.test_highlights import mark
from tests.integration.test_notebook import save, write
from tests.integration.test_outlines import make, named, place
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401

LONG_AGO = "2000-01-01T00:00:00+00:00"


def look(library: Library, since: str = LONG_AGO) -> dict:  # noqa: F811
    reply = library.client.get("/home", params={"since": since})
    assert reply.status_code == 200, reply.text
    return reply.json()


def told(home: dict) -> list[tuple]:
    """What happened, the oldest first."""
    return [
        (event["what"], event["item"]["id"], *([event["label"]] if "label" in event else []))
        for event in reversed(home["events"])
    ]


def read(library: Library, paper: str, status: str) -> None:  # noqa: F811
    reply = library.client.patch(f"/paper-work/{paper}", json={"reading_status": status})
    assert reply.status_code == 200, reply.text


def on(library: Library, query: str, *values: object) -> None:  # noqa: F811
    with sqlite3.connect(library.settings.graph_db_path) as store:
        store.execute(query, values)


def test_all_that_happens_is_told_in_order(library) -> None:  # noqa: F811
    assert look(library) == {"events": [], "recent": [], "open": []}
    paper = library.add("boxbot.pdf", LONGER)
    note = library.add("week.md", "# Week 1\n\nIt slipped.")
    run = library.add("run.json", '{"name": "Otter", "accuracy": 0.84}')
    marked = f"highlight:{mark(library, paper).json()['id']}"
    write(library, paper, "Use for chapter 3.")
    read(library, paper, "reading")
    answer = save(library)
    question = keep(library, "question", "Which size?")
    decision = keep(library, title="Use 512 px", status="done")
    change(library, question, status="done")
    outline = f"outline:{make(library, 'Thesis', 'Method')}"
    section = named(library, outline.removeprefix("outline:"))["Method"]
    place(library, marked, into=section)
    library.client.patch(f"/outlines/sections/{section}", json={"text": "Say why."})

    home = look(library)
    assert told(home) == [
        ("added", f"source:{paper}"),
        ("added", f"source:{note}"),
        ("added", f"source:{run}"),
        ("highlight", marked),
        ("notes", f"note:{paper}"),
        ("status", f"source:{paper}", "reading"),
        ("saved", answer),
        ("made", question),
        ("made", decision),
        ("status", decision, "done"),
        ("status", question, "done"),
        ("made", outline),
        ("placed", outline),
        ("changed", outline),
    ]
    assert [one["item"]["id"] for one in home["recent"]] == [
        outline,
        question,
        decision,
        f"source:{paper}",
        f"source:{note}",
    ]
    dates = [event["at"] for event in home["events"]]
    assert dates == sorted(dates, reverse=True)
    assert home["open"] == []


def test_only_what_happened_since_is_told_and_all_that_is_open(library) -> None:  # noqa: F811
    old = keep(library, "question", "Which size?")
    on(library, "UPDATE entries SET created_at = '2026-01-05T23:30:00+00:00'")
    on(library, "UPDATE happened SET at = '2026-01-05T23:30:00+00:00'")
    new = keep(library, "idea", "Try rubber")
    home = look(library, "2026-01-06T00:00:00+00:00")
    assert told(home) == [("made", new)]
    assert [(one["item"]["id"], one["at"][:10]) for one in home["open"]] == [
        (new, datetime.now(UTC).date().isoformat()),
        (old, "2026-01-05"),
    ]
    # The same moment in another place, and without one.
    assert len(look(library, "2026-01-06T00:30:00+01:00")["events"]) == 2
    assert len(look(library, "2026-01-05T23:30:00")["events"]) == 2
    assert library.client.get("/home", params={"since": "soon"}).status_code == 422
    assert library.client.get("/home").status_code == 422
    assert len(look(library, "0001-01-01T00:00:00+05:00")["events"]) == 2
    assert look(library, "9999-12-31T23:59:59-05:00")["events"] == []


def test_every_change_of_a_status_has_its_date(library) -> None:  # noqa: F811
    entry = keep(library)
    for status in ("done", "done", "dropped", "open"):
        change(library, entry, status=status)
    change(library, entry, title="Use 1024 px")  # no status
    change(library, entry, kind="idea")  # the one that means the same
    found = [event for event in look(library)["events"][::-1] if event["what"] == "status"]
    assert [(one["before"], one["label"], one["status"]) for one in found] == [
        ("open", "done", "done"),
        ("done", "dropped", "dropped"),
        ("dropped", "open", "open"),
    ]
    assert [one["name"] for one in found] == ["Decided", "Taken back", "To decide"]
    assert {one["list"] for one in found} == {"decision"}
    assert all(
        datetime.now(UTC) - datetime.fromisoformat(one["at"]) < timedelta(minutes=1)
        for one in found
    )


def test_what_is_as_it_was_is_no_change(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    note = library.add("week.md", "# Week 1")
    for _ in range(2):
        read(library, paper, "reading")
    later = library.client.post("/labels/decision", json={"name": "Postponed", "means": "open"})
    entry = keep(library)
    change(library, entry, status=later.json()["id"])
    change(library, entry, kind="idea")  # which has no such status
    outline = make(library, "Thesis")
    library.client.patch(f"/outlines/sections/{outline}", json={"title": "Thesis"})
    # Read again by a newer RCA: another revision of the same text.
    on(
        library,
        "INSERT INTO source_revisions SELECT 'another', source_id, 2, 'updated', path, ingest_name, "
        "title, file_sha256, content_sha256, metadata, '2030-01-01T00:00:00+00:00' "
        "FROM source_revisions WHERE source_id = ?",
        note,
    )
    assert sorted(what for what, *_ in told(look(library))) == [
        *("added", "added", "made", "made", "status", "status")
    ]


def test_a_paper_has_notes_only_from_the_day_they_are_written(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    read(library, paper, "reading")
    on(library, "UPDATE happened SET at = '2026-12-01T10:00:00+00:00'")
    write(library, paper, "Good.")
    assert [at[:4] for what, at in dated(library) if what == "notes"] == [
        str(datetime.now(UTC).year)
    ]
    on(library, "UPDATE happened SET at = '2026-12-02T10:00:00+00:00' WHERE what = 'notes'")
    write(library, paper, "Good.")  # sent again
    assert [at[:10] for what, at in dated(library) if what == "notes"] == ["2026-12-02"]


def test_an_entry_written_in_is_where_to_go_on(library) -> None:  # noqa: F811
    old, new = keep(library, title="Old"), keep(library, title="New")
    change(library, old, text="Because of the noise.")
    assert [one["item"]["id"] for one in look(library)["recent"]] == [old, new]


def test_a_status_that_is_removed_or_renamed_is_no_change_by_the_user(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    own = library.client.post("/labels/reading", json={"name": "Skimmed"}).json()["id"]
    read(library, paper, own)
    library.client.patch(f"/labels/reading/{own}", json={"name": "Skimmed twice"})
    (event,) = [one for one in look(library)["events"] if one["what"] == "status"]
    assert event["name"] == "Skimmed twice"
    reply = library.client.request("DELETE", f"/labels/reading/{own}", params={"to": "read"})
    assert reply.status_code == 200, reply.text
    assert library.work(paper)["reading_status"] == "read"
    (event,) = [one for one in look(library)["events"] if one["what"] == "status"]
    assert (event["label"], event["name"]) == (own, "Skimmed twice")


def test_a_note_is_told_of_each_time_its_text_changed_and_a_paper_once(library) -> None:  # noqa: F811
    paths = {name: library.folder / "own" / name for name in ("week.md", "boxbot.pdf")}
    paths["week.md"].parent.mkdir()
    from tests.pdf_fixtures import make_pdf

    for text in ("One.", "One.", "Two."):
        paths["week.md"].write_text(f"# Week\n\n{text}")
        paths["boxbot.pdf"].write_bytes(make_pdf([LONGER, text]))
        for path in paths.values():
            library.ingest.ingest_path(path)
    found = told(look(library))
    assert sorted(what for what, item in found if "note" in item) == ["added", "changed"]
    assert [what for what, item in found if "pdf" in item] == ["added"]


def test_what_is_removed_is_told_of_no_more(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    mark(library, paper)
    write(library, paper, "Good.")
    read(library, paper, "read")
    entry = keep(library, links=[f"source:{paper}"])
    change(library, entry, status="done")
    outline = make(library, "Thesis", "Method")
    place(library, f"source:{paper}", into=named(library, outline)["Method"])
    library.client.delete(f"/sources/{paper}")
    library.client.delete(f"/notebook/entries/{entry}")
    library.client.delete(f"/outlines/sections/{outline}")
    assert look(library) == {"events": [], "recent": [], "open": []}
    with sqlite3.connect(library.settings.graph_db_path) as store:
        assert store.execute("SELECT count(*) FROM happened").fetchone() == (0,)
    # Another paper in its place has nothing of it.
    library.add("boxbot.pdf", LONGER)
    assert [what for what, *_ in told(look(library))] == ["added"]


def test_a_library_of_an_earlier_version(library) -> None:  # noqa: F811
    """What it does not know is not made up; and that version still writes to it."""
    entry = keep(library, "question", "Which size?", status="done")
    path = library.settings.graph_db_path
    with sqlite3.connect(path) as store:
        new = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND sql LIKE '%happened%'"
        for (name,) in store.execute(new).fetchall():
            store.execute(f"DROP TRIGGER {name}")
        store.execute("DROP TABLE happened")
    GraphStore(path)
    GraphStore(path)
    assert told(look(library)) == [("made", entry)]
    on(library, "UPDATE entries SET status = 'open', label = 'open'")  # by RCA 1.7
    GraphStore(path)
    found = [event for event in look(library)["events"][::-1] if event["what"] == "status"]
    assert [(one["before"], one["status"], one["name"]) for one in found] == [
        ("done", "open", "Open")
    ]


def test_an_earlier_library_gives_the_dates_it_knows(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "Good.")
    entry, outline = keep(library), make(library, "Thesis", "Method")
    place(library, entry, into=outline)
    old = "2026-12-01T10:00:00+00:00"
    on(library, "UPDATE paper_work SET notes_at = ?", old)
    on(library, "UPDATE entries SET created_at = ?", old)
    on(library, "UPDATE placed SET created_at = ?", old)
    on(library, "UPDATE sections SET created_at = ?", old)
    on(library, "UPDATE entries SET updated_at = '2026-12-05T10:00:00+00:00'")
    on(library, "DELETE FROM happened")
    for _ in range(2):
        GraphStore(library.settings.graph_db_path)
    write(library, paper, "Very good.")  # which has another date from now on
    days = [(what, at[:10]) for what, at in dated(library) if what != "added"]
    today = datetime.now(UTC).date().isoformat()
    assert sorted(days) == [
        ("changed", "2026-12-01"),  # its section
        ("changed", "2026-12-05"),  # the words of the entry
        ("made", "2026-12-01"),
        ("made", "2026-12-01"),  # the outline
        ("notes", "2026-12-01"),
        ("notes", today),
        ("placed", "2026-12-01"),
    ]


def dated(library: Library) -> list[tuple[str, str]]:  # noqa: F811
    return [(event["what"], event["at"]) for event in look(library)["events"]]


def test_later_work_takes_nothing_from_an_earlier_day(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "Good.")
    entry = keep(library)
    change(library, entry, text="Because.")
    outline = make(library, "Thesis", "Method", "Results")
    parts = named(library, outline)
    library.client.patch(f"/outlines/sections/{outline}", json={"text": "Say why."})
    place(library, entry, into=parts["Method"])
    on(library, "UPDATE happened SET at = '2026-12-01T10:00:00.000+00:00'")
    before = [one for one in dated(library) if one[1].startswith("2026-12-01")]
    assert sorted(what for what, _ in before) == [
        *("changed", "changed", "changed", "changed"),  # the entry, the outline, its two sections
        *("made", "made", "notes", "placed"),
    ]
    write(library, paper, "Good, and short.")
    change(library, entry, text="Because of that.")
    library.client.patch(f"/outlines/sections/{outline}", json={"text": "Say how."})
    place(library, entry, into=parts["Results"], out_of=parts["Method"])
    assert [one for one in dated(library) if one[1].startswith("2026-12-01")] == before


def test_a_text_that_is_saved_while_typed_is_one_row(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "G")
    for at in ("23:55:00", "23:59:59", "00:00:00", "00:04:59", "00:05:00"):
        day = "2026-12-02" if at.startswith("00") else "2026-12-01"
        on(
            library,
            "INSERT INTO happened (item, what, at) VALUES ('note:' || ?, 'notes', ?)",
            paper,
            f"{day}T{at}.000+00:00",
        )
    kept = [at[:19] for what, at in dated(library) if what == "notes"][::-1]
    assert kept[:3] == ["2026-12-01T23:59:59", "2026-12-02T00:04:59", "2026-12-02T00:05:00"]
    assert len(kept) == 4


def test_a_section_that_is_added_is_work_on_its_outline(library) -> None:  # noqa: F811
    outline = make(library, "Thesis")
    on(library, "UPDATE happened SET at = '2026-12-01T10:00:00+00:00'")
    other = keep(library)
    library.client.post(
        "/outlines/sections", json={"id": "a" * 32, "title": "M", "parent": outline}
    )
    home = look(library)
    assert told(home)[-1] == ("changed", f"outline:{outline}")
    assert [one["item"]["id"] for one in home["recent"]] == [f"outline:{outline}", other]


def test_a_question_kept_from_an_old_answer_is_kept_today(library) -> None:  # noqa: F811
    asked = "2026-12-01T10:00:00+00:00"
    asked_in = {"conversation_id": "c", "message_id": "m", "asked_at": asked}
    question = keep(library, "question", "Which size?", asked_in=asked_in)
    home = look(library, "2026-12-20T00:00:00+00:00")
    assert told(home) == [("made", question)]
    assert home["open"][0]["at"] == asked


def test_another_kind_and_status_at_once(library) -> None:  # noqa: F811
    entry = keep(library, "question", "Which size?")
    change(library, entry, kind="decision", status="done")
    (event,) = [one for one in look(library)["events"] if one["what"] == "status"]
    assert (event["list"], event["before"], event["name"]) == ("decision", "open", "Decided")


def test_a_library_opens_while_another_process_writes(library) -> None:  # noqa: F811
    keep(library)
    path = library.settings.graph_db_path
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        try:
            GraphStore(path)  # there is nothing to write
            other.execute("DELETE FROM happened")
            other.execute("COMMIT")
            other.execute("BEGIN IMMEDIATE")
            with ThreadPoolExecutor(1) as pool:
                opening = pool.submit(GraphStore, path)  # the dates are to be written: it waits
                with pytest.raises(TimeoutError):
                    opening.result(0.3)
                other.execute("COMMIT")
                opening.result(10)
        finally:
            if other.in_transaction:
                other.execute("ROLLBACK")
    assert [what for what, _ in dated(library)] == ["made"]


def test_a_removed_section_leaves_its_work_to_the_outline(library) -> None:  # noqa: F811
    entry, outline = keep(library), make(library, "Thesis", "Method", "> Data")
    parts = named(library, outline)
    place(library, entry, into=parts["Data"])
    on(library, "UPDATE happened SET at = '2026-12-01T10:00:00+00:00'")
    before = told(look(library))
    library.client.delete(f"/outlines/sections/{parts['Method']}")
    assert told(look(library)) == before
    assert ("placed", f"outline:{outline}") in before


def test_notes_are_work_also_on_a_highlight_and_when_emptied(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    marked = mark(library, paper).json()["id"]
    write(library, paper, "Good.")
    write(library, paper, "")
    on(library, "UPDATE happened SET at = '2026-12-01T10:00:00+00:00'")
    for before in ("", "See too."):  # the same words again are none
        on(library, "UPDATE happened SET at = '2026-12-03T10:00:00+00:00' WHERE item LIKE 'high%'")
        note = {"note": "See too.", "note_before": before}
        assert library.client.patch(f"/highlight/{marked}", json=note).status_code == 200
    home = look(library)
    notes = [event for event in home["events"] if event["what"] == "notes"]
    assert [event["item"]["id"] for event in notes] == [f"note:{paper}"] * 2
    assert [event["at"][:10] for event in notes] == ["2026-12-03", "2026-12-01"]
    assert home["recent"][0]["item"]["id"] == f"source:{paper}"
    library.client.delete(f"/highlight/{marked}")
    assert [what for what, _ in dated(library)] == ["added", "notes"]
    with closing(sqlite3.connect(library.settings.graph_db_path)) as store:
        rows = store.execute("SELECT item FROM happened").fetchall()
    assert rows == [(f"note:{paper}",)]


def test_what_was_written_in_last_is_where_to_go_on(library) -> None:  # noqa: F811
    one, other = keep(library, title="One"), keep(library, title="Other")
    for entry, text in ((one, "a"), (other, "b"), (one, "c")):
        change(library, entry, text=text)
    assert [place["item"]["id"] for place in look(library)["recent"]] == [one, other]


def test_the_same_again_is_no_change(library) -> None:  # noqa: F811
    own = "b" * 32
    for _ in range(2):  # sent again after a reply that was lost
        keep(library, title="Use 512 px", id=own)
    on(library, "UPDATE entries SET status = 'done'")  # without its label
    GraphStore(library.settings.graph_db_path)  # which gives it one
    assert [what for what, *_ in told(look(library))] == ["made", "status"]


def test_a_note_read_again_is_no_work(library) -> None:  # noqa: F811
    note = library.add("week.md", "# Week 1")
    on(
        library,
        "INSERT INTO source_revisions SELECT 'another', source_id, 2, 'updated', path, ingest_name, "
        "title, file_sha256, content_sha256, metadata, '2030-01-01T00:00:00+00:00' "
        "FROM source_revisions WHERE source_id = ?",
        note,
    )
    assert look(library)["recent"][0]["at"] < "2030"


@pytest.mark.parametrize("at", ["", "soon", "0001-01-01T00:00:00+05:00", None])
def test_what_has_no_date_is_under_none(library, at) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "Good.")
    if at is not None:  # the column takes none
        keep(library)
        on(library, "UPDATE entries SET created_at = ?, updated_at = NULL", at)
    on(library, "UPDATE paper_work SET notes_at = ?", at)
    on(library, "DELETE FROM happened")
    GraphStore(library.settings.graph_db_path)
    assert told(look(library)) == [("added", f"source:{paper}")]
    assert look(library)["recent"] == []
    assert [one["at"] for one in look(library)["open"]] == [None] * (at is not None)


def test_it_is_in_a_backup(library) -> None:  # noqa: F811
    entry = keep(library)
    change(library, entry, status="done")
    with zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)) as zipped:
        name = next(one for one in zipped.namelist() if one.endswith("graph.sqlite3"))
        copy = library.folder / "copy.sqlite3"
        copy.write_bytes(zipped.read(name))
    with sqlite3.connect(copy) as store:
        assert store.execute(
            "SELECT item, label FROM happened WHERE what = 'status'"
        ).fetchall() == [(entry, "done")]


def test_runs_have_their_measures(library) -> None:  # noqa: F811
    run = library.add("run.json", '{"name": "Otter", "accuracy": 0.84, "seed": 3}')
    (found,) = library.client.get("/runs").json()["runs"]
    assert found["id"] == run
    assert found["measures"]["accuracy"] == "0.84"


def test_links_are_no_work_of_their_own(library) -> None:  # noqa: F811
    one, two = keep(library, title="One"), keep(library, title="Two")
    link(library, two, one)
    assert told(look(library)) == [("made", one), ("made", two)]
