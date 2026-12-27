"""Conversations kept with the library (step 67a), over a real store and the API."""

from __future__ import annotations

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from rca.store.conversations import ConversationStore
from rca.store.graph_store import GraphStore
from tests.integration.test_paper_work import Library, library  # noqa: F401

ABOUT = {"title": "Which gripper", "timestamp": "2026-12-27T10:00:00.000Z", "scope": "notes"}


def question(number: int) -> dict:
    return {"id": f"q{number}", "role": "user", "content": f"Question {number}"}


def answer(number: int) -> dict:
    # The app reads the rest of it: whatever is in it comes back as it was.
    more = {"citations": [{"source_id": "src:pdf/ä", "passages": [{"text": "x😀 \u2028"}]}]}
    text = f"Answer {number} [[chk:pdf/ä:0001]]"
    return {"id": f"a{number}", "role": "assistant", "content": text, **more, "trace": {"ms": 1.5}}


WHOLE = {"about": ABOUT, "messages": [question(1), answer(1)], "is_whole": True}


@pytest.fixture
def put(library: Library):  # noqa: F811
    def send(name: str, **change):
        return library.client.put(f"/conversations/{name}", json=change)

    return send


def listed(library: Library) -> dict[str, list[str]]:  # noqa: F811
    found = library.client.get("/conversations").json()["conversations"]
    return {item["id"]: [message["id"] for message in item["messages"]] for item in found}


def about_of(library: Library) -> dict:  # noqa: F811
    [found] = library.client.get("/conversations").json()["conversations"]
    return found["about"]


def test_a_conversation_comes_back_as_it_was(library, put) -> None:  # noqa: F811
    assert listed(library) == {}
    assert put("c1", **WHOLE).status_code == 200
    library.open()  # a restart
    [found] = library.client.get("/conversations").json()["conversations"]
    assert found == {"id": "c1", "about": ABOUT, "messages": [question(1), answer(1)]}


def test_it_is_in_the_backup(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    before = library.client.get("/conversations").json()
    with zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)) as backup:
        name = next(n for n in backup.namelist() if n.endswith("graph.sqlite3"))
        copy = library.folder / "put-back.sqlite3"
        copy.write_bytes(backup.read(name))
        guide = next(n for n in backup.namelist() if n.endswith("HOW-TO-RESTORE.txt"))
        assert "questions and\nanswers" in backup.read(guide).decode()
    assert json.loads(ConversationStore(GraphStore(copy).connect).read_all()[1]) == before


def test_two_windows_add_and_each_answer_stands_under_its_question(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    put("c1", messages=[question(2)])
    put("c1", messages=[question(3)])  # another window, before the first has its answer
    put("c1", messages=[question(2), answer(2)])
    put("c1", messages=[question(3), answer(3)])
    assert listed(library) == {"c1": ["q1", "a1", "q2", "a2", "q3", "a3"]}
    put("c1", messages=[question(3), answer(3)])  # the same request again
    assert listed(library) == {"c1": ["q1", "a1", "q2", "a2", "q3", "a3"]}


def test_many_at_once_lose_nothing(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    with ThreadPoolExecutor(8) as pool:
        replies = list(
            pool.map(lambda n: put("c1", messages=[question(n), answer(n)]), range(2, 42))
        )
    assert {reply.status_code for reply in replies} == {200}
    ids = listed(library)["c1"]
    assert len(ids) == 82 and all(
        ids[at + 1] == f"a{ids[at].removeprefix('q')}" for at in range(0, 82, 2)
    )


def test_what_is_left_out_stays_and_what_is_removed_goes(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    put("c1", about=ABOUT | {"title": "Renamed"})
    put("c1", removed=["a1", "not there"])
    [found] = library.client.get("/conversations").json()["conversations"]
    assert (found["about"]["title"], [m["id"] for m in found["messages"]]) == ("Renamed", ["q1"])
    put("c1", removed=["q1"])
    assert listed(library) == {}  # an empty one is no conversation
    assert put("c1", messages=[question(1)]).status_code == 200


def test_a_deleted_one_leaves_no_words_and_no_old_copy_brings_it_back(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    put("c2", **WHOLE)
    assert library.client.delete("/conversations/c1").status_code == 200
    assert listed(library) == {"c2": ["q1", "a1"]}
    with library.ingest.graph_store.connect() as connection:
        row = connection.execute("SELECT * FROM conversations WHERE id = 'c1'").fetchone()
        assert (row["about"], row["is_deleted"]) == ("{}", 1)
    assert put("c1", **WHOLE, is_old=True).status_code == 410
    assert put("c1", messages=[question(2)]).status_code == 404  # only a part of it
    assert listed(library) == {"c2": ["q1", "a1"]}
    assert put("c1", **WHOLE).status_code == 200  # undo, or asked on in another window
    assert listed(library)["c1"] == ["q1", "a1"]
    assert library.client.delete("/conversations/never-seen").status_code == 200
    assert put("never-seen", **WHOLE, is_old=True).status_code == 410


def test_a_deletion_takes_only_what_was_seen(library, put) -> None:  # noqa: F811
    def delete(key: str, *seen: str):
        body = {"seen": list(seen), "key": key}
        return library.client.request("DELETE", "/conversations/c1", json=body)

    put("c1", **WHOLE)
    put("c1", messages=[question(2), answer(2)])  # another window, which still shows it
    assert delete("k1", "q1", "a1").status_code == 200
    assert listed(library) == {"c1": ["q2", "a2"]}
    [found] = library.client.get("/conversations").json()["conversations"]
    assert found["about"] == ABOUT | {"title": "Question 2"}  # not the words deleted
    delete("k2", "q2")  # its answer came after it was deleted, and stays with it
    assert listed(library) == {"c1": ["q2", "a2"]}
    delete("k2b", "q2", "a2")
    assert listed(library) == {}
    assert put("c1", **WHOLE, is_old=True).status_code == 410
    put("c1", **WHOLE)  # asked on in the other window
    delete("k2b", "q1", "a1")  # once more, as the page that closed did not hear it was done
    assert listed(library) == {"c1": ["q1", "a1"]}
    delete("k3", "q1", "a1")
    assert listed(library) == {}


def test_a_question_sent_late_stays_above_its_answer(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    put("c1", messages=[question(2), answer(2)])
    put("c1", messages=[question(1)])
    assert listed(library) == {"c1": ["q1", "a1", "q2", "a2"]}
    note = {"id": "s", "role": "system", "content": "Switched"}
    put("c1", messages=[question(1), note, answer(1)])
    assert listed(library) == {"c1": ["q2", "a2", "q1", "s", "a1"]}


def test_an_old_copy_only_adds_what_is_missing(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    other = question(1) | {"content": "Older words"}
    old = {"about": ABOUT | {"title": "Old"}, "messages": [question(0), other], "is_whole": True}
    assert put("c1", **old, is_old=True).status_code == 200
    [found] = library.client.get("/conversations").json()["conversations"]
    assert found["about"] == ABOUT
    assert found["messages"] == [question(1), answer(1), question(0)]


def test_nothing_is_read_again_when_nothing_changed(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)

    def ask(tag: str):
        return library.client.get("/conversations", headers={"If-None-Match": tag})

    tag = library.client.get("/conversations").headers["etag"]
    assert (ask(tag).status_code, ask(tag).content) == (304, b"")
    for change in (
        lambda: put("c1", messages=[question(2)]).json(),
        lambda: put("c1", about=ABOUT).json(),
        lambda: put("c1", removed=["q2"]).json(),
        lambda: library.client.delete("/conversations/c1").json(),
        lambda: put("c1", **WHOLE).json(),
    ):
        states = change()
        assert states["before"] == tag and states["after"] != tag
        assert ask(tag).status_code == 200
        tag = states["after"]
        assert ask(tag).status_code == 304


def test_after_a_restart_the_list_is_read_again(library, put) -> None:  # noqa: F811
    """A backup put back counts on from an earlier number: the same number, another list."""
    put("c1", **WHOLE)
    tag = library.client.get("/conversations").headers["etag"]
    library.open()
    reply = library.client.get("/conversations", headers={"If-None-Match": tag})
    assert (reply.status_code, len(reply.json()["conversations"])) == (200, 1)


@pytest.mark.parametrize(
    "change",
    [
        {"messages": [{"role": "user", "content": "no id"}]},
        {"messages": [question(1) | {"role": "tool"}]},
        {"messages": [question(1) | {"content": 5}]},
        {"messages": "all"},
        {"about": {"title": "no time"}},
        {"about": ABOUT | {"title": None}},
        {"about": ABOUT | {"name": 5}},
        {"about": ABOUT | {"name": "x" * 201}},
    ],
)
def test_what_is_no_conversation_is_refused(library, put, change) -> None:  # noqa: F811
    assert put("c1", **WHOLE | change).status_code == 422
    assert listed(library) == {}


def test_a_name_stays_until_it_is_changed(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE)
    put("c1", about=ABOUT | {"name": "Chapter 3"})
    assert about_of(library)["name"] == "Chapter 3"
    # A window that has not read it asks on, or a copy is sent whole.
    put("c1", about=ABOUT | {"scope": "papers"}, messages=[question(2)])
    put("c1", **WHOLE)
    assert about_of(library) == ABOUT | {"name": "Chapter 3"}
    library.client.request("DELETE", "/conversations/c1", json={"seen": ["q1", "a1"], "key": "k"})
    about = about_of(library)
    assert (about["title"], about["name"]) == ("Question 2", "Chapter 3")
    put("c1", about=ABOUT | {"name": ""})
    put("c1", about=ABOUT)
    assert not about_of(library).get("name")


def test_a_deleted_one_brought_back_has_no_old_name(library, put) -> None:  # noqa: F811
    put("c1", **WHOLE | {"about": ABOUT | {"name": "Chapter 3"}})
    library.client.delete("/conversations/c1")
    put("c1", **WHOLE)
    assert "name" not in about_of(library)


def test_a_whole_one_needs_its_title(library, put) -> None:  # noqa: F811
    assert put("c1", messages=[question(1)], is_whole=True).status_code == 404


def test_odd_characters_and_numbers_do_not_make_the_list_unreadable(library) -> None:  # noqa: F811
    body = json.dumps(WHOLE).replace("Question 1", "half \\ud83d").replace("1.5", "NaN")
    reply = library.client.put(
        "/conversations/a%20b%22%C3%A4",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert reply.status_code in (200, 422)
    found = json.loads(library.client.get("/conversations").text, parse_constant=pytest.fail)
    assert [item["id"] for item in found["conversations"]] == (
        ['a b"ä'] if reply.status_code == 200 else []
    )
