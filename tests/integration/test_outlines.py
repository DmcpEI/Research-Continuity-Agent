"""Outlines, and what stands in their sections (step 72c), over a real store and API."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from rca.store.graph_store import GraphStore
from rca.store.outlines import moved
from tests.integration.test_entries import keep, link
from tests.integration.test_highlights import mark
from tests.integration.test_notebook import book, ids, save, write  # noqa: F401
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401


def make(library: Library, title: str = "Thesis", *lines, **more) -> str:  # noqa: F811
    """`lines`: "Method", or "> Data" for one that is in the one before."""
    sections = [{"title": line.lstrip("> "), "depth": 1 + line.count(">")} for line in lines]
    body = {"title": title, "sections": sections} | more
    reply = library.client.post("/outlines/sections", json=body)
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def read(library: Library, own: str) -> list[dict]:  # noqa: F811
    reply = library.client.get(f"/outlines/{own}")
    assert reply.status_code == 200, reply.text
    return reply.json()["sections"]


def seen(library: Library, own: str) -> list[str]:  # noqa: F811
    """The outline as lines, with the words of what stands in it."""
    return [
        "> " * section["depth"]
        + ": ".join(
            [section["title"], *(", ".join(i["text"] for i in section["items"]),)][
                : 1 + bool(section["items"])
            ]
        )
        for section in read(library, own)
    ]


def named(library: Library, own: str) -> dict[str, str]:  # noqa: F811
    return {section["title"]: section["id"] for section in read(library, own)}


def place(library: Library, *items: str, **where):  # noqa: F811
    return library.client.patch("/outlines/items", json={"items": list(items)} | where)


def move(library: Library, own: str, parent: str, before: str | None = None):  # noqa: F811
    body = {"parent": parent, "before": before}
    return library.client.post(f"/outlines/sections/{own}/move", json=body)


def test_an_outline_is_made_of_lines(library) -> None:  # noqa: F811
    own = make(library, " My\nthesis ", "Intro", "Method", "> Data", ">> Boxes", "> Model", "End")
    assert seen(library, own) == [
        "My thesis",
        "> Intro",
        "> Method",
        "> > Data",
        "> > > Boxes",
        "> > Model",
        "> End",
    ]
    (listed,) = library.client.get("/outlines").json()["outlines"]
    assert (listed["id"], listed["title"], len(listed["sections"])) == (own, "My thesis", 7)
    assert [section["depth"] for section in listed["sections"]] == [0, 1, 1, 2, 3, 2, 1]


def test_lines_that_skip_a_level_or_go_too_deep_lose_nothing(library) -> None:  # noqa: F811
    own = make(library, "T", ">>> A", ">>>>>> B", "C", ">> D", ">>>>> E", ">>>>> F", ">>>>> G")
    assert [(s["title"], s["depth"]) for s in read(library, own)] == [
        ("T", 0),
        ("A", 1),
        ("B", 2),
        ("C", 1),
        ("D", 2),
        ("E", 3),
        ("F", 4),
        ("G", 4),
    ]


def test_the_newest_outline_comes_first(library) -> None:  # noqa: F811
    one, two = make(library, "One"), make(library, "Two")
    listed = library.client.get("/outlines").json()["outlines"]
    assert [outline["id"] for outline in listed] == [two, one]


def test_a_new_one_sent_twice_is_one(library) -> None:  # noqa: F811
    own = "outline-1234567"
    assert make(library, "T", "A", id=own) == make(library, "T", "A", id=own) == own
    assert seen(library, own) == ["T", "> A"]
    assert len(library.client.get("/outlines").json()["outlines"]) == 1


def test_everything_can_stand_in_a_section(library, book) -> None:  # noqa: F811
    one, two, run = (
        library.add("boxbot.pdf", LONGER),
        library.add("two.pdf", LONGER + "\nMore."),
        library.add("week.md", "# Week 1\n\nIt slipped."),
    )
    write(library, two, "Slips too.")
    items = [
        f"highlight:{mark(library, one).json()['id']}",
        f"note:{two}",
        f"file:{run}",
        save(library),
        keep(library, "question", "Which size?"),
        keep(library, "idea", "Try rubber"),
        keep(library),
        f"source:{one}",
    ]
    own = make(library, "Thesis", "Method")
    section = named(library, own)["Method"]
    assert place(library, *items, into=section).status_code == 200
    there = read(library, own)[1]["items"]
    assert [item["id"] for item in there] == items
    assert [item["kind"] for item in there] == [
        *("highlight", "note", "note", "answer"),
        *("question", "idea", "decision", "paper"),
    ]
    assert not any("gone" in item for item in there)
    kept = [item for item in items if not item.startswith("source:")]
    for whole in (own, section):  # of the outline, what stands in its sections
        assert set(ids(book(section=whole))) == set(kept)
    for item in kept:
        (stands,) = book(item=item)["items"][0]["sections"]
        assert stands == {
            "id": section,
            "title": "Method",
            "outline": own,
            "outline_title": "Thesis",
        }


def test_a_thing_in_two_sections_is_one_thing(library, book) -> None:  # noqa: F811
    own = make(library, "Thesis", "A", "> B")
    at = named(library, own)
    idea = keep(library, "idea", "Try rubber")
    for title in ("A", "B", "B"):  # twice in one is once
        assert place(library, idea, into=at[title]).status_code == 200
    assert seen(library, own) == ["Thesis", "> A: Try rubber", "> > B: Try rubber"]
    library.client.patch(f"/notebook/entries/{idea}", json={"title": "Try foam"})
    assert seen(library, own) == ["Thesis", "> A: Try foam", "> > B: Try foam"]
    assert book(section=own)["total"] == 1

    assert place(library, idea, out_of=at["A"]).status_code == 200
    assert seen(library, own) == ["Thesis", "> A", "> > B: Try foam"]
    assert book()["total"] == 1


def test_things_are_put_in_order(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "B")
    at = named(library, own)
    a, b, c, d = (keep(library, "idea", name) for name in "abcd")

    def after(*items: str, **where) -> list[str]:
        assert place(library, *items, **where).status_code == 200
        return seen(library, own)[1:]

    assert after(a, b, c, into=at["A"]) == ["> A: a, b, c", "> B"]
    assert after(c, into=at["A"], out_of=at["A"], before=a) == ["> A: c, a, b", "> B"]
    assert after(c, into=at["A"], out_of=at["A"], before=a) == ["> A: c, a, b", "> B"]
    assert after(c, into=at["A"], out_of=at["A"], before=c) == ["> A: c, a, b", "> B"]
    assert after(c, into=at["A"], out_of=at["A"]) == ["> A: a, b, c", "> B"]
    assert after(d, into=at["A"], before=b) == ["> A: a, d, b, c", "> B"]
    assert after(d, into=at["A"]) == ["> A: a, d, b, c", "> B"], "it is there already"
    assert after(b, into=at["B"], out_of=at["A"]) == ["> A: a, d, c", "> B: b"]
    assert after(b, into=at["B"], out_of=at["A"]) == ["> A: a, d, c", "> B: b"], "sent twice"
    assert after(d, a, into=at["B"], out_of=at["A"], before=b) == ["> A: c", "> B: d, a, b"]
    # What it was to come before was taken out in another window.
    assert after(c, into=at["B"], out_of=at["A"], before="entry:gone") == ["> A", "> B: d, a, b, c"]


def test_a_move_of_what_is_in_both_leaves_one(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "B")
    at = named(library, own)
    a, b = (keep(library, "idea", name) for name in "ab")
    place(library, a, b, into=at["A"])
    place(library, b, a, into=at["B"])
    assert place(library, a, into=at["B"], out_of=at["A"], before=b).status_code == 200
    assert seen(library, own) == ["T", "> A: b", "> B: a, b"]


def test_what_was_taken_out_elsewhere_is_not_moved(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "B")
    at = named(library, own)
    idea = keep(library, "idea", "a")
    place(library, idea, into=at["A"])
    place(library, idea, out_of=at["A"])
    assert place(library, idea, into=at["B"], out_of=at["A"]).status_code == 200
    assert seen(library, own) == ["T", "> A", "> B"]


def test_what_is_gone_keeps_its_words_and_can_be_moved(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    marked, whole = f"highlight:{mark(library, paper).json()['id']}", f"source:{paper}"
    idea = keep(library, "idea", "Try rubber")
    own = make(library, "T", "A", "B")
    at = named(library, own)
    place(library, marked, whole, idea, into=at["A"])
    before = {item["id"]: item for item in read(library, own)[1]["items"]}

    library.client.delete(f"/notebook/entries/{idea}")
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    assert place(library, marked, idea, into=at["B"], out_of=at["A"]).status_code == 200
    _, a, b = read(library, own)
    assert [item["id"] for item in a["items"] + b["items"]] == [whole, marked, idea]
    for item in a["items"] + b["items"]:
        assert item == before[item["id"]] | {"gone": True}
    assert place(library, "entry:never", into=at["A"]).status_code == 404


def test_what_is_gone_keeps_the_words_it_had_last(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    work = f"/paper-work/{paper}"
    marked = mark(library, paper).json()["id"]
    idea = keep(library, "idea", "Try rubber")
    library.client.patch(work, json={"notes": "Slips."})
    own = make(library, "T", "A", "B")
    at = named(library, own)
    items = [idea, f"note:{paper}", f"highlight:{marked}"]
    for section in ("A", "B"):
        place(library, *items, into=at[section])

    library.client.patch(
        f"/notebook/entries/{idea}", json={"title": "Try foam", "kind": "decision"}
    )
    library.client.patch(work, json={"notes": "Slips when wet."})
    kinds = library.client.get("/labels").json()["highlight"]
    library.client.patch(f"/highlights/{marked}", json={"kind": kinds[-1]["id"]})
    with sqlite3.connect(library.settings.graph_db_path) as connection:
        connection.execute("UPDATE nodes SET title = 'New name' WHERE id = ?", (paper,))
    before = [section["items"] for section in read(library, own)[1:]]

    library.client.delete(f"/notebook/entries/{idea}")
    library.client.patch(work, json={"notes": " \n"})  # emptied: that note is gone too
    note = read(library, own)[1]["items"][1]
    assert (note["text"], note["gone"]) == ("Slips when wet.", True)
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    for section, stood in zip(read(library, own)[1:], before, strict=True):
        assert section["items"] == [item | {"gone": True} for item in stood]
    assert before[0][0]["text"] == "Try foam"


def test_an_entry_that_is_gone_keeps_what_it_rested_on_last(library) -> None:  # noqa: F811
    old, new = library.add("a.pdf", LONGER), library.add("b.pdf", LONGER + " Other.")
    own = keep(library, "decision", "Use\0 foam", links=[f"source:{old}"])
    at = named(library, make(library, "T", "A", "B"))
    for section in ("A", "B"):
        place(library, own, into=at[section])
    link(library, own, f"source:{new}", remove=[f"source:{old}"])
    library.client.patch(f"/notebook/entries/{own}", json={"status": "dropped"})
    before = [section["items"] for section in read(library, at["T"])[1:]]
    assert (before[0][0]["sources"], before[0][0]["status"]) == ([new], "dropped")

    assert library.client.delete(f"/notebook/entries/{own}").status_code == 200
    after = [section["items"] for section in read(library, at["T"])[1:]]
    assert after == [[item | {"gone": True} for item in items] for items in before]


def test_a_source_that_is_gone_keeps_its_last_title_and_the_start_of_its_notes(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    at = named(library, make(library, "T", "A"))
    library.client.patch(f"/paper-work/{paper}", json={"notes": "short"})
    place(library, f"source:{paper}", f"note:{paper}", into=at["A"])
    library.client.patch(f"/paper-work/{paper}", json={"notes": "word " * 1000})
    with sqlite3.connect(library.settings.graph_db_path) as connection:
        connection.execute("UPDATE nodes SET title = 'New name' WHERE id = ?", (paper,))
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    whole, note = read(library, at["T"])[1]["items"]
    assert (whole["titles"], whole["gone"]) == (["New name"], True)
    assert (note["titles"], note["text"]) == (["New name"], "word " * 200)


def test_nothing_of_a_removed_section_stays_behind(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "> B", ">> C", "D")
    at = named(library, own)
    for section in at.values():
        place(library, keep(library, "idea", "x"), into=section)

    def left() -> tuple[int, ...]:
        with sqlite3.connect(library.settings.graph_db_path) as connection:
            return tuple(
                connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("sections", "placed", "entries")
            )

    assert left() == (5, 5, 5)
    library.client.delete(f"/outlines/sections/{at['A']}")
    assert left() == (2, 2, 5)
    library.client.delete(f"/outlines/sections/{own}")
    assert left() == (0, 0, 5)


def test_the_list_says_how_much_is_in_each_and_what_was_used_last(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "B")
    at = named(library, own)
    x, y = keep(library, "idea", "x"), keep(library, "idea", "y")
    place(library, x, y, into=at["A"])
    place(library, x, into=at["B"])
    (listed,) = library.client.get("/outlines").json()["outlines"]
    top, a, b = listed["sections"]
    assert [one["count"] for one in (top, a, b)] == [0, 2, 1]
    assert top["used_at"] is None
    assert a["used_at"] < b["used_at"]


def test_sections_are_moved_and_removed(library, book) -> None:  # noqa: F811
    own = make(library, "T", "A", "> B", ">> C", "D")
    at = named(library, own)
    idea = keep(library, "idea", "x")
    place(library, idea, into=at["C"])
    assert move(library, at["D"], own, at["A"]).status_code == 200
    assert seen(library, own) == ["T", "> D", "> A", "> > B", "> > > C: x"]
    assert move(library, at["B"], at["D"]).status_code == 200
    assert seen(library, own) == ["T", "> D", "> > B", "> > > C: x", "> A"]
    assert move(library, at["B"], own, at["A"]).status_code == 200
    assert seen(library, own) == ["T", "> D", "> B", "> > C: x", "> A"]

    added = make(library, "New", parent=at["B"], before=at["C"])
    assert seen(library, own) == ["T", "> D", "> B", "> > New", "> > C: x", "> A"]
    assert read(library, at["B"])[1]["id"] == added
    for _ in range(2):
        assert library.client.delete(f"/outlines/sections/{at['B']}").status_code == 200
    assert seen(library, own) == ["T", "> D", "> A"]
    (item,) = book()["items"]
    assert (item["id"], item["sections"]) == (idea, [])


def test_a_section_goes_nowhere_it_cannot_be(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "> B", ">> C", ">>> D", "E", "> F")
    at = named(library, own)
    other = make(library, "Other", "X")
    before = seen(library, own)
    refused = {
        422: [
            (other, own),
            (at["A"], at["A"]),
            (at["A"], at["C"]),
            (own, at["A"]),
            (at["E"], at["C"]),
        ],
        404: [(at["A"], "none"), ("none", own)],
    }
    for status, moves in refused.items():
        for section, parent in moves:
            assert move(library, section, parent).status_code == status, (section, parent)
    too_deep = {"title": "X", "parent": at["D"]}
    assert library.client.post("/outlines/sections", json=too_deep).status_code == 422
    assert seen(library, own) == before


def test_what_a_section_is_to_say_is_not_written_over(library) -> None:  # noqa: F811
    own = make(library, "T")
    url = f"/outlines/sections/{own}"

    def change(**values) -> int:
        return library.client.patch(url, json=values).status_code

    assert change(text="Say **why**.\r\nThen how.", text_before="") == 200
    assert read(library, own)[0]["text"] == "Say **why**.\nThen how."
    assert change(text="Say **why**.\nThen how.", text_before="") == 200, "sent again"
    assert change(text="Mine", text_before="") == 409
    assert change(title="Thesis") == 200
    assert change(title=" \n ") == 422
    assert read(library, own)[0]["text"] == "Say **why**.\nThen how."
    assert read(library, own)[0]["title"] == "Thesis"
    assert change(text="", text_before="Say **why**.\nThen how.") == 200
    assert library.client.patch("/outlines/sections/none", json={"title": "X"}).status_code == 404


@pytest.mark.parametrize("own", ["none", "%F0%9F%98%80", "entry:1"])
def test_an_outline_that_is_not_there(library, book, own) -> None:  # noqa: F811
    assert library.client.get(f"/outlines/{own}").status_code == 404
    keep(library)
    assert book(section=own)["items"] == []
    assert place(library, "entry:1", into="none").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"title": ""},
        {"title": "  "},
        {"title": "x" * 501},
        {"title": "T", "id": "a b"},
        {"title": "T", "sections": [{"title": "", "depth": 1}]},
        {"title": "T", "sections": [{"title": "A", "depth": 0}]},
        {"title": "T", "sections": [{"title": "A", "depth": 1}] * 501},
        {"title": "T", "parent": "none", "expected": 404},
    ],
)
def test_what_is_no_section_is_refused_whole(library, body) -> None:  # noqa: F811
    expected = body.pop("expected", 422)
    assert library.client.post("/outlines/sections", json=body).status_code == expected
    assert library.client.get("/outlines").json()["outlines"] == []


def test_two_windows_at_once_lose_nothing(library) -> None:  # noqa: F811
    own = make(library, "T", "A", "B")
    at = named(library, own)
    items = [keep(library, "idea", f"i{n}") for n in range(12)]
    place(library, *items[:6], into=at["A"])

    def do(n: int) -> int:
        item = items[n % 12]
        if n % 12 >= 6:
            return place(library, item, into=at["A"], before=items[0]).status_code
        return place(library, item, into=at["B"], out_of=at["A"]).status_code

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(do, range(48))) == {200}
    _, a, b = read(library, own)
    assert sorted(item["id"] for item in a["items"]) == sorted(items[6:])
    assert sorted(item["id"] for item in b["items"]) == sorted(items[:6])


def test_a_saved_answer_in_a_section_counts_as_used(library) -> None:  # noqa: F811
    answer = save(library)
    own = make(library, "T")

    def is_used() -> bool:
        return library.client.get("/notebook/answers").json()["answers"][0]["is_used"]

    assert not is_used()
    place(library, answer, into=own)
    assert is_used()


def test_the_backup_has_the_outlines(library, tmp_path) -> None:  # noqa: F811
    own = make(library, "T", "A")
    place(library, keep(library, "idea", "x"), into=named(library, own)["A"])
    zipped = zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content))
    (name,) = [name for name in zipped.namelist() if name.endswith("graph.sqlite3")]
    copy = tmp_path / "copy.sqlite3"
    copy.write_bytes(zipped.read(name))
    GraphStore(copy)  # as a start of the app opens it
    with sqlite3.connect(copy) as connection:
        assert connection.execute("SELECT title FROM sections ORDER BY rowid").fetchall() == [
            ("T",),
            ("A",),
        ]
        assert connection.execute("SELECT count(*) FROM placed").fetchone() == (1,)


@pytest.mark.parametrize(
    ("items", "before", "expected"),
    [
        ("d", "a", "dabc"),
        ("a", "c", "bac"),
        ("a", None, "bca"),
        ("a", "a", "abc"),
        ("ac", "b", "acb"),
        ("ca", "c", "bca"),
        ("b", "x", "acb"),
    ],
)
def test_moved(items, before, expected) -> None:
    assert "".join(moved(list("abc"), list(items), before)) == expected
