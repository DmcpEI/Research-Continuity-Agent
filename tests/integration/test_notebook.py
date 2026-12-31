"""Highlights, notes and saved answers in one list (step 72a), over a real store and the API."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from rca.store.graph_store import GraphStore
from rca.store.notebook import NotebookStore
from tests.integration.test_highlights import mark
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401

QUESTION = {"id": "q1", "role": "user", "content": "How often does it slip?"}
ANSWER = {
    "id": "a1",
    "role": "assistant",
    "content": "It slips once in ten [[chk:pdf/boxbot:0001]], not twice [[12]].",
    "model": "qwen3.5:4b",
    "timestamp": "2026-12-27T10:00:00.000Z",
    "citations": [
        {
            "source_id": "chk:pdf/boxbot:0001",
            "title": "BoxBot",
            "passages": [{"text": "x😀 \u2028"}],
        }
    ],
}
SAVED = {"conversation_id": "c1", "question": QUESTION, "answer": ANSWER}


@pytest.fixture
def book(library: Library):  # noqa: F811
    def ask(**asked) -> dict:
        reply = library.client.get("/notebook", params=asked)
        assert reply.status_code == 200, reply.text
        return reply.json()

    return ask


def save(library: Library, **change) -> str:  # noqa: F811
    reply = library.client.post("/notebook/answers", json=SAVED | change)
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def write(library: Library, paper: str, notes: str) -> None:  # noqa: F811
    reply = library.client.patch(f"/paper-work/{paper}", json={"notes": notes})
    assert reply.status_code == 200, reply.text


def tag(library: Library, item: str, *add: str, remove=()):  # noqa: F811
    change = {"item": item, "add": list(add), "remove": list(remove)}
    return library.client.patch("/notebook/tags", json=change)


def tagged(library: Library) -> list[str]:  # noqa: F811
    """What has a tag in the store, also what the list cannot show."""
    with sqlite3.connect(library.settings.graph_db_path) as store:
        return [item for (item,) in store.execute("SELECT item FROM tags ORDER BY item")]


def ids(found: dict) -> list[str]:
    return [item["id"] for item in found["items"]]


def test_all_kinds_in_one_list_newest_first(library, book) -> None:  # noqa: F811
    assert book() == {"items": [], "total": 0, "kept": 0, "papers": [], "tags": []}
    paper = library.add("boxbot.pdf", LONGER)
    marked = f"highlight:{mark(library, paper).json()['id']}"
    write(library, paper, "  \n\t")  # nothing written
    assert ids(book()) == [marked]
    write(library, paper, "Use for chapter 3.")
    answer = save(library)
    found = book()
    assert ids(found) == [answer, f"note:{paper}", marked]
    assert (found["total"], found["kept"]) == (3, 3)
    title = library.client.get("/sources").json()[0]["title"]
    assert found["papers"] == [{"id": paper, "title": title, "count": 3}]
    first, note, highlight = found["items"]
    assert first["saved"] == {"question": QUESTION, "answer": ANSWER}  # as it was read
    assert first["text"] == "It slips once in ten, not twice."
    assert note["text"] == "Use for chapter 3."
    assert (highlight["highlight_kind"], highlight["page"]) == ("method", 6)
    assert highlight["titles"] == [title]


def test_a_note_file_is_found_at_its_passage(library, book) -> None:  # noqa: F811
    text = "# Weeks\n\n" + "\n\n".join(f"Week {n}: I tried setup {n * 11}. " * 30 for n in range(9))
    reply = library.client.post("/sources/ingest", files={"file": ("weeks.md", text)})
    assert reply.status_code == 200, reply.text
    [item] = book(q="setup 77")["items"]
    assert (item["id"], item["kind"]) == (f"file:{reply.json()['source_id']}", "note")
    assert "setup 77" in item["text"]
    assert len(item["text"]) < len(text) / 2
    assert "passages" not in item


@pytest.mark.parametrize(
    "words",
    ["", "slip", "SLIPS once", "decisão", "DECISAO", "gripper", "ten boxbot", "  how   often "],
)
def test_words_find_a_saved_answer(library, book, words) -> None:  # noqa: F811
    text = "Decisão: it slips once in ten. The grip- per is worn [[chk:pdf/hidden:0001]]."
    answer = save(library, answer=ANSWER | {"content": text})
    assert ids(book(q=words)) == [answer]


@pytest.mark.parametrize(
    "written",
    ["manipu- lation", "manipu-\nlation", "manipu-\r\nlation", "manipu-\n  lation"]
    + ["manipu\u00ad\nlation", "mani\u00adpulation", "manipu\u2010 lation"],
)
def test_words_cut_at_the_end_of_a_line_are_found(library, book, written) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, f"On {written} of bags.")
    for words in ("manipulation", "MANIPULATION bags", "manipu"):
        assert book(q=words)["total"] == 1, words


def test_a_hyphen_is_found_however_it_is_printed(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "They co\u2011operate.")
    assert book(q="co-operate")["total"] == 1


def test_a_question_about_selected_words_keeps_them(library, book) -> None:  # noqa: F811
    about = {"sourceId": "src:pdf/a", "text": "fails on wet boxes \ud83d", "page": 2, "around": ""}
    whole = SAVED | {"question": QUESTION | {"content": "Why?", "about": about}}
    headers = {"Content-Type": "application/json"}
    sent = library.client.post("/notebook/answers", content=json.dumps(whole), headers=headers)
    assert sent.status_code == 200, sent.text
    [item] = book(q="wet boxes")["items"]
    assert (item["question"], item["about"]) == ("Why?", "fails on wet boxes \ufffd")
    for n, odd in enumerate(("words", 3, {"text": 4}, {})):
        save(library, conversation_id=f"odd{n}", question=QUESTION | {"about": odd})
    assert book()["total"] == 5


@pytest.mark.parametrize("words", ["twice", "slip never", "hidden", "chk", "qwen"])
def test_words_that_are_not_in_it_find_nothing(library, book, words) -> None:  # noqa: F811
    text = "It slips once in ten [[chk:pdf/hidden:0001]]."
    save(library, answer=ANSWER | {"content": text})
    found = book(q=words)
    assert (found["items"], found["total"], found["kept"]) == ([], 0, 1)


def test_filters_and_pages(library, book) -> None:  # noqa: F811
    one, two = library.add("boxbot.pdf", LONGER), library.add("two.pdf", LONGER + "\nMore.")
    marked = f"highlight:{mark(library, one).json()['id']}"
    write(library, two, "Slips too.")
    answer = save(library)
    assert ids(book(kind="highlight")) == ids(book(label="method")) == [marked]
    assert ids(book(label="result")) == []
    assert ids(book(kind="note")) == [f"note:{two}"]
    assert ids(book(kind="answer")) == [answer]
    assert ids(book(source_id=one)) == [answer, marked]
    assert ids(book(source_id=two, q="slips")) == [f"note:{two}"]
    assert ids(book(source_id="src:pdf/none")) == []
    parts = [book(start=start, limit=2) for start in (0, 2, 4)]
    assert [ids(part) for part in parts] == [[answer, f"note:{two}"], [marked], []]
    assert {part["total"] for part in parts} == {3}
    for wrong in (
        {"kind": "plan"},
        {"kind": "method"},
        {"status": "maybe"},
        {"start": -1},
        {"limit": 0},
    ):
        assert library.client.get("/notebook", params=wrong).status_code == 422


def test_an_answer_saved_twice_is_one_and_goes_once(library, book) -> None:  # noqa: F811
    with ThreadPoolExecutor(8) as pool:
        [answer] = set(pool.map(lambda _: save(library), range(8)))
    other = save(library, conversation_id="c2")
    assert ids(book()) == [other, answer]
    listed = library.client.get("/notebook/answers").json()["answers"]
    assert {(one["conversation_id"], one["message_id"], one["has_tags"]) for one in listed} == {
        ("c1", "a1", False),
        ("c2", "a1", False),
    }
    tag(library, answer, "Chapter 3")
    for _ in range(2):  # two windows
        assert library.client.delete(f"/notebook/answers/{answer}").status_code == 200
    assert ids(book()) == [other]
    assert ids({"items": [{"id": save(library)}]}) != [answer]
    assert (book()["tags"], tagged(library)) == ([], [])


def test_a_saved_answer_outlives_its_conversation_and_paper(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    whole = {"about": {"title": "t", "timestamp": "2026"}, "is_whole": True}
    library.client.put("/conversations/c1", json=whole | {"messages": [QUESTION, ANSWER]})
    marked = f"highlight:{mark(library, paper).json()['id']}"
    write(library, paper, "Mine.")
    answer = save(library)
    for item in (marked, f"note:{paper}", answer):
        assert tag(library, item, "Keep").status_code == 200
    library.client.delete("/conversations/c1")
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    library.open()  # a restart
    found = book()
    assert ids(found) == [answer]
    assert found["items"][0]["saved"] == {"question": QUESTION, "answer": ANSWER}
    assert found["items"][0]["titles"] == ["BoxBot"]  # the name it had in the answer
    assert found["tags"] == [{"name": "Keep", "count": 1}]
    assert tagged(library) == [answer]
    # Tags went with what they were on: the same paper, added again, starts without.
    library.add("boxbot.pdf", LONGER)
    write(library, paper, "New.")
    assert book(kind="note")["items"][0]["tags"] == []


def test_tags(library, book) -> None:  # noqa: F811
    answer, other = save(library), save(library, conversation_id="c2")
    assert tag(library, answer, " Chapter   3 ", "método", " ").json() == {
        "tags": ["Chapter 3", "método"]
    }
    # The spelling in use stays; a second window's tag does too.
    assert tag(library, other, "chapter 3", "METODO", "x" * 100).json()["tags"] == [
        "Chapter 3",
        "método",
        "x" * 60,
    ]
    assert book()["tags"][:2] == [{"name": "Chapter 3", "count": 2}, {"name": "método", "count": 2}]
    assert ids(book(tag="Chapter 3")) == [other, answer]
    assert ids(book(q="metodo slip")) == [other, answer]
    assert tag(library, answer, remove=["CHAPTER 3", "never there"]).json() == {"tags": ["método"]}
    assert ids(book(tag="Chapter 3")) == [other]
    for gone in ("answer:none", "highlight:x", "note:src:pdf/x", "file:src:note/x", "paper:x", ""):
        assert tag(library, gone, "late").status_code == 404


def test_notes_that_were_emptied_take_their_tags_with_them(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "About a colleague.")
    tag(library, f"note:{paper}", "Private")
    write(library, paper, "About a colleague and me.")
    assert book()["items"][0]["tags"] == ["Private"]
    write(library, paper, " \n")
    write(library, paper, "Quite another note.")
    assert (book()["items"][0]["tags"], tagged(library)) == ([], [])


def test_what_the_app_sent_is_checked(library, book) -> None:  # noqa: F811
    strange = [None, 3, {"source_id": 4}, {"source_id": "http://x"}, {"source_id": "src:pdf/b"}]
    answer = save(library, question=None, answer=ANSWER | {"citations": strange})
    [item] = book()["items"]
    assert (item["id"], item["question"], item["sources"]) == (answer, "", ["src:pdf/b"])
    save(library, conversation_id="c2", answer=ANSWER | {"citations": "no list"})

    def send(**change) -> int:  # as a browser writes it: half an emoji is "\\ud83d"
        answer = json.dumps(SAVED | {"conversation_id": "c3", "answer": ANSWER | change})
        as_json = {"Content-Type": "application/json"}
        return library.client.post("/notebook/answers", content=answer, headers=as_json).status_code

    cited = [{"source_id": "src:pdf/b", "title": "\ud83d", "passages": [{"text": "\ud83d"}]}]
    assert send(content="cut \ud83d", citations=cited, trace=float("nan")) == 200
    assert book()["total"] == 3
    for wrong in ({"conversation_id": ""}, {"answer": None}, {"answer": {"id": "a"}}):
        assert library.client.post("/notebook/answers", json=SAVED | wrong).status_code == 422


def test_a_library_from_before_keeps_its_notes(library, book) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    write(library, paper, "Older.")
    path = library.settings.graph_db_path
    with sqlite3.connect(path) as old:
        old.executescript(
            "DROP TRIGGER highlights_tags; DROP TRIGGER paper_work_tags; DROP TRIGGER notes_tags;"
            "DROP TRIGGER paper_work_emptied;"
            "DROP TABLE entries; DROP TABLE tags; ALTER TABLE paper_work DROP COLUMN notes_at;"
        )
    library.open()
    marked = f"highlight:{mark(library, paper).json()['id']}"
    found = book()
    assert ids(found) == [marked, f"note:{paper}"]
    assert found["items"][1]["at"] is None
    write(library, paper, "Older. And more.")
    assert ids(book()) == [f"note:{paper}", marked]


def test_it_is_in_the_backup(library, book) -> None:  # noqa: F811
    tag(library, save(library), "Keep")
    with zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)) as backup:
        name = next(n for n in backup.namelist() if n.endswith("graph.sqlite3"))
        copy = library.folder / "put-back.sqlite3"
        copy.write_bytes(backup.read(name))
    assert NotebookStore(GraphStore(copy).connect).find() == book()


def test_a_note_file_read_again_keeps_its_tags(library, book) -> None:  # noqa: F811
    def add(text: str) -> str:
        reply = library.client.post("/sources/ingest", files={"file": ("week.md", text)})
        assert reply.status_code == 200, reply.text
        return f"file:{reply.json()['source_id']}"

    note = add("The belt is fast.")
    tag(library, note, "Chapter 3")
    assert add("The belt is slow.") == note
    [item] = book()["items"]
    assert (item["text"], item["tags"]) == ("The belt is slow.", ["Chapter 3"])
