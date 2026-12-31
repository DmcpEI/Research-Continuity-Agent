"""Open questions looked for in what was added since (step 72b), over a real store and API."""

from __future__ import annotations

import threading
import time

import pytest

from rca.api import open_questions
from rca.store.notebook import NotebookStore
from tests.integration.test_entries import change, keep
from tests.integration.test_notebook import book, ids  # noqa: F401
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401
from tests.pdf_fixtures import make_pdf

ON_GLUE = LONGER + "\nThe glue holds for nine hours at forty degrees."
QUESTION = "How long does the glue hold?"


class Reranker:
    """Finds an answer in a passage that has the word the question is about, a doubtful one in
    "paste" and next to none in "string"."""

    def __init__(self, word: str = "glue") -> None:
        self.word = word
        self.asked: list[str] = []
        self.error: Exception | None = None
        self.before = lambda: None

    def rerank(self, query: str, hits: list, top_k: int | None = None, **_) -> list:
        self.asked.append(query)
        self.before()
        if self.error:
            raise self.error
        words = {self.word: 4.0, "paste": 0.5, "string": -1.0}

        def score(text: str) -> float:
            return max([value for word, value in words.items() if word in text], default=-6.0)

        scored = [
            hit.model_copy(
                update={"metadata": hit.metadata | {"rerank_score": score(hit.text or "")}}
            )
            for hit in hits
        ]
        return sorted(scored, key=lambda hit: -hit.metadata["rerank_score"])[:top_k]


def give_reranker(library: Library) -> Reranker:  # noqa: F811
    library.retrieve._reranker = Reranker()
    library.retrieve.vector_store._collection = None  # there is no Ollama to embed with
    return library.retrieve._reranker


@pytest.fixture
def reranker(library: Library) -> Reranker:  # noqa: F811
    return give_reranker(library)


def offers(library: Library) -> dict[str, list[str]]:  # noqa: F811
    """What is offered once RCA has looked at everything."""
    end = time.monotonic() + 10
    while True:
        reply = library.client.get("/notebook/offers")
        assert reply.status_code == 200, reply.text
        if not reply.json()["is_looking"]:
            found = reply.json()["offers"]
            return {offer["id"]: [source["id"] for source in offer["sources"]] for offer in found}
        assert time.monotonic() < end, "still looking"
        time.sleep(0.01)


def test_adding_the_paper_brings_the_question_back(library, reranker, book) -> None:  # noqa: F811
    library.add("before.pdf", ON_GLUE + "\nBefore.")
    question = keep(library, "question", QUESTION)
    assert offers(library) == {}  # what was there did not answer it
    library.add("other.pdf", LONGER + "\nOther.")
    assert offers(library) == {}
    glue = library.add("glue.pdf", ON_GLUE)
    assert offers(library) == {question: [glue]}
    assert ids(book(status="offered")) == [question]
    asked = len(reranker.asked)
    assert offers(library) == {question: [glue]}
    assert len(reranker.asked) == asked  # each source is looked at once
    # It goes with its paper, and comes back with it.
    library.client.delete(f"/sources/{glue}")
    assert offers(library) == {}
    library.add("glue.pdf", ON_GLUE)
    assert offers(library) == {question: [glue]}


def test_it_goes_on_after_a_restart(library) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)  # as `rca-ingest` does: nobody looked
    library.open()
    give_reranker(library)
    assert offers(library) == {question: [glue]}


def test_only_open_questions_are_looked_for(library, reranker) -> None:  # noqa: F811
    idea, done = keep(library, "idea", QUESTION), keep(library, "question", QUESTION, status="done")
    glue = library.add("glue.pdf", ON_GLUE)
    assert offers(library) == {}
    assert reranker.asked == []
    change(library, idea, kind="question")
    change(library, done, status="open")
    assert offers(library) == {idea: [glue], done: [glue]}
    change(library, done, status="done")
    assert offers(library) == {idea: [glue]}


def test_what_was_turned_down_is_not_offered_again(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    one = library.add("glue.pdf", ON_GLUE)
    assert offers(library) == {question: [one]}
    two = library.add("week.md", "# Week 1\n\nThe glue held for ten hours.")
    assert sorted(offers(library)[question]) == sorted([one, two])
    body = {"entry": question, "sources": [one, two]}
    assert library.client.patch("/notebook/offers", json=body).status_code == 200
    assert offers(library) == {}
    # The note has something new in it; and another question is another search.
    library.add(
        "week.md", "# Week 1\n\nThe glue held for ten hours.\n\n# Week 2\n\nThe glue: twelve."
    )
    assert offers(library) == {question: [two]}
    change(library, question, title="Which glue is used?")
    assert sorted(offers(library)[question]) == sorted([one, two])


def test_a_question_changed_while_it_is_looked_for(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", "Is there any tape?")
    library.add("glue.pdf", ON_GLUE)
    reranker.word = "tape"

    def reword() -> None:
        reranker.before = lambda: None
        reranker.word = "glue"
        change(library, question, title=QUESTION)
        reranker.word = "tape"

    reranker.before = reword
    offers(library)
    assert reranker.asked[-1] == QUESTION  # what was found for the old words does not count


def test_a_search_that_failed_is_made_again(library, reranker, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(open_questions, "_AFTER_FAILURE_S", 0.2)
    question = keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)
    reranker.error = RuntimeError("no room")
    assert offers(library) == {}
    asked = len(reranker.asked)
    assert offers(library) == {}
    assert len(reranker.asked) == asked  # not at once
    reranker.error = None
    time.sleep(0.25)
    assert offers(library) == {question: [glue]}


def test_what_the_index_does_not_find_yet_is_looked_for_later(  # noqa: F811
    library,  # noqa: F811
    reranker,
    monkeypatch,
) -> None:
    """Added while Ollama was off: the first search does not find it, and only then copies it."""
    monkeypatch.setattr(open_questions, "_AFTER_FAILURE_S", 0.2)
    question = keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)
    vectors, copied = library.retrieve.vector_store, []
    everything = vectors.query

    def query(*args, **kwargs):
        copied.append(vectors._documents)
        vectors._documents = {}
        return []

    vectors._collection = object()
    monkeypatch.setattr(vectors, "query", query)
    monkeypatch.setattr(library.retrieve.graph_store, "search_nodes", lambda *_, **__: [])
    assert offers(library) == {}
    vectors._documents, vectors._collection = copied[0], None
    monkeypatch.setattr(vectors, "query", everything)
    time.sleep(0.25)
    assert offers(library) == {question: [glue]}


def test_one_that_says_much_does_not_hide_the_others(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    much = "\n".join(
        f"Batch {n}: the glue holds {n} hours, then the glue lets go." for n in range(300)
    )
    added = [library.add("much.md", much), library.add("glue.pdf", ON_GLUE)]
    added += [library.add(f"note{n}.md", f"# Day {n}\n\nThe glue held.") for n in range(25)]
    assert sorted(offers(library)[question]) == sorted(added)


def test_the_best_is_first_and_a_doubtful_one_is_not_there(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    paste = library.add("a.md", "The paste holds long.")
    library.add("b.md", "The string holds long.")
    glue = library.add("c.yaml", "glue: holds long\nseed: 1\n")
    assert offers(library) == {question: [glue, paste]}


def test_the_paper_a_question_names_is_offered(library, reranker) -> None:  # noqa: F811
    """Its passages are chosen by meaning, so the best one may not be among those that are scored
    (step 75); that the paper is there now is reason enough."""
    question = keep(library, "question", "How fast is the string winding paper than others?")
    other = library.add("Paste.pdf", LONGER + "\nThe paste is slow.")
    named = library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is 7,000 times faster.")
    assert offers(library) == {question: [named, other]}  # that one first
    library.client.patch(
        "/notebook/offers", json={"entry": question, "sources": [named, other]}
    ).raise_for_status()
    library.add("Winding_Clocks.pdf", LONGER + "\nClocks.")
    assert offers(library) == {}


def test_only_the_paper_that_is_named_is_offered_for_its_name(library, reranker) -> None:  # noqa: F811
    asked = "Is the string winding paper faster than the clocks of others?"
    question = keep(library, "question", asked)
    named = library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is 7,000 times faster.")
    library.add("Clocks.pdf", LONGER + "\nClocks.")
    library.add("Zebra.pdf", "Nothing here.")
    assert offers(library) == {question: [named]}


def test_a_name_that_an_older_paper_has_is_not_the_new_one(library, reranker) -> None:  # noqa: F811
    library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is 7,000 times faster.")
    keep(library, "question", "Which crate moved in a trial of the string winding paper?")
    long = "\n".join(f"{LONGER} Part {part}." for part in range(9))
    library.add("String_Winding_by_Hand.pdf", long)
    assert offers(library) == {}


@pytest.mark.parametrize(
    ("asked", "file"),
    [
        ("How many people took part in the user study?", "User_Preferences_for_Cookies.pdf"),
        ("How good is it on the KITTI benchmark?", "Karate_Is_Terribly_Tough_Indeed.pdf"),
        ("Which other papers beat the string winding paper?", "String_Winding_by_Robots.pdf"),
        ("What was the learning rate of the ablation study?", "ablation.yaml"),
    ],
)
def test_what_only_looks_like_its_name_is_not_offered(  # noqa: F811
    library, reranker, asked: str, file: str
) -> None:
    keep(library, "question", asked)
    library.add(file, "rate: 3" if file.endswith("yaml") else LONGER)
    assert offers(library) == {}


def test_each_paper_of_a_comparison_is_offered(library, reranker) -> None:  # noqa: F811
    library.add("Clock_Repair_at_Home.pdf", LONGER + "\nClocks.")
    asked = "Is the clock repair paper slower than the string winding paper?"
    question = keep(library, "question", asked)
    named = library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is faster.")
    assert offers(library) == {question: [named]}


def test_a_note_with_the_name_of_a_paper_is_not_that_paper(library, reranker) -> None:  # noqa: F811
    library.add("before.md", "# String winding paper\n\nFind that one next week.")
    question = keep(library, "question", "How fast is the string winding paper?")
    library.add("after.md", "# String winding\n\nAsk User A.")
    assert offers(library) == {}
    named = library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is faster.")
    assert offers(library) == {question: [named]}


def test_one_with_the_name_of_an_older_paper_does_not_hide_the_others(  # noqa: F811
    library, reranker
) -> None:
    library.add("String_Winding_by_Robots.pdf", LONGER + "\nIt is faster.")
    question = keep(library, "question", "Which glue moved a crate in the string winding paper?")
    long = "\n".join(f"{LONGER} Part {part}." for part in range(9))
    library.add("String_Winding_by_Hand.pdf", long)
    wood = library.add("Wood.pdf", ON_GLUE)
    assert offers(library) == {question: [wood]}


def test_only_what_is_new_is_searched(library, reranker, monkeypatch) -> None:  # noqa: F811
    library.add("before.pdf", ON_GLUE + "\nBefore.")
    keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)
    asked, retrieve = [], library.retrieve.retrieve

    def noted(*args, **kwargs):
        asked.append((kwargs["within"], kwargs["asked"]))
        return retrieve(*args, **kwargs)

    monkeypatch.setattr(library.retrieve, "retrieve", noted)
    offers(library)
    assert asked == [({glue}, QUESTION)]


def test_a_question_asked_while_the_paper_is_added(library, reranker, monkeypatch) -> None:  # noqa: F811
    made, vectors = [], library.ingest.vector_store
    add = vectors.upsert_texts

    def slow(*args, **kwargs):
        made.append(keep(library, "question", QUESTION))
        return add(*args, **kwargs)

    monkeypatch.setattr(vectors, "upsert_texts", slow)
    glue = library.add("glue.pdf", ON_GLUE)
    assert offers(library) == {made[0]: [glue]}


def test_a_question_asked_between_two_tries_to_add_it(library, reranker, monkeypatch) -> None:  # noqa: F811
    path = library.folder / "glue.pdf"
    path.write_bytes(make_pdf(ON_GLUE.split("\n")))

    def failing(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(library.ingest.vector_store, "upsert_texts", failing)
        with pytest.raises(OSError, match="disk full"):
            library.ingest.ingest_path(path)
    question = keep(library, "question", QUESTION)
    assert offers(library) == {}
    glue = library.ingest.ingest_path(path).source_id
    assert offers(library) == {question: [glue]}


def test_a_note_that_only_moved_is_not_new(library, reranker) -> None:  # noqa: F811
    old, new = library.folder / "one" / "week.md", library.folder / "two" / "week.md"
    old.parent.mkdir()
    new.parent.mkdir()
    old.write_text("The glue holds.")
    before = keep(library, "question", QUESTION)
    note = library.ingest.ingest_path(old).source_id
    after = keep(library, "question", QUESTION + " And why?")
    assert offers(library) == {before: [note]}
    library.client.patch("/notebook/offers", json={"entry": before, "sources": [note]})
    old.rename(new)
    assert library.ingest.ingest_path(new).source_id == note
    assert offers(library) == {}
    new.write_text("The glue holds. It is the green one.")
    library.ingest.ingest_path(new)
    assert offers(library) == {before: [note], after: [note]}


def test_a_new_version_of_a_paper_is_not_offered_again(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    path = library.folder / "glue.pdf"
    path.write_bytes(make_pdf(ON_GLUE.split("\n")))
    glue = library.ingest.ingest_path(path).source_id
    assert offers(library) == {question: [glue]}
    library.client.patch("/notebook/offers", json={"entry": question, "sources": [glue]})
    path.write_bytes(make_pdf([*ON_GLUE.split("\n"), "Accepted version."]))
    again = library.ingest.ingest_path(path)
    assert (again.source_id, again.ingest_status) == (glue, "updated")
    assert offers(library) == {}


def test_one_that_cannot_be_searched_does_not_stop_the_others(
    library, reranker, monkeypatch
) -> None:  # noqa: F811
    monkeypatch.setattr(open_questions, "_AFTER_FAILURE_S", 0.2)
    first = keep(library, "question", QUESTION)
    bad = keep(library, "question", "Bad glue?")
    glue = library.add("glue.pdf", ON_GLUE)

    def fail() -> None:
        if reranker.asked[-1] == "Bad glue?":
            raise RuntimeError("no")

    reranker.before = fail
    assert offers(library) == {first: [glue]}
    assert library.client.get("/notebook/offers").json()["is_waiting"]
    reranker.before = lambda: None
    time.sleep(0.25)
    assert offers(library) == {bad: [glue], first: [glue]}
    assert not library.client.get("/notebook/offers").json()["is_waiting"]


def test_it_can_start_later_when_no_thread_could(library, reranker, monkeypatch) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)

    def refuse(*_) -> None:
        raise RuntimeError("can't start new thread")

    looker = open_questions.OpenQuestions(
        NotebookStore(library.retrieve.graph_store.connect),
        library.retrieve,
        library.client.app.state.scheduler,
    )
    with monkeypatch.context() as full:
        full.setattr(threading.Thread, "start", refuse)
        with pytest.raises(RuntimeError):
            looker.look()
    end = time.monotonic() + 10
    while looker.look():
        assert time.monotonic() < end, "it says that it is looking, and is not"
        time.sleep(0.01)
    assert offers(library) == {question: [glue]}


def test_what_was_looked_at_goes_with_the_question(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    library.add("glue.pdf", ON_GLUE)
    offers(library)
    library.client.delete(f"/notebook/entries/{question}")
    with library.retrieve.graph_store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM looks").fetchone()[0] == 0


def test_a_source_that_is_still_being_added_waits(library, reranker) -> None:  # noqa: F811
    question = keep(library, "question", QUESTION)
    glue = library.add("glue.pdf", ON_GLUE)
    store = library.retrieve.graph_store
    revision = store.get_node(glue).metadata["current_revision_id"]
    store.set_metadata_field(glue, "current_revision_id", "not there yet")
    assert offers(library) == {}
    store.set_metadata_field(glue, "current_revision_id", revision)
    assert offers(library) == {question: [glue]}


def test_it_waits_for_an_answer(library, reranker) -> None:  # noqa: F811
    keep(library, "question", QUESTION)
    library.add("glue.pdf", ON_GLUE)
    scheduler = library.client.app.state.scheduler
    with scheduler.answering():
        assert library.client.get("/notebook/offers").json()["is_looking"]
        time.sleep(0.1)
        assert reranker.asked == []
    assert offers(library)


def test_many_ask_at_once_and_one_looks(library, reranker) -> None:  # noqa: F811
    keep(library, "question", QUESTION)
    library.add("glue.pdf", ON_GLUE)
    most = []
    reranker.before = lambda: most.append(
        sum("_look_at_all" in thread.name for thread in threading.enumerate())
    )
    asks = [threading.Thread(target=offers, args=(library,)) for _ in range(8)]
    for ask in asks:
        ask.start()
    for ask in asks:
        ask.join()
    assert max(most) == 1


def test_without_the_reranker_nothing_is_offered(library) -> None:  # noqa: F811
    keep(library, "question", QUESTION)
    library.add("glue.pdf", ON_GLUE)
    library.retrieve.vector_store._collection = None  # a search would work
    assert offers(library) == {}
    assert NotebookStore(library.retrieve.graph_store.connect).next_to_look_at() is not None


def test_a_refused_question_is_kept_once(library, reranker, book) -> None:  # noqa: F811
    glue = library.add("glue.pdf", ON_GLUE)  # after it was asked, before it was kept
    asked_in = {
        "conversation_id": "c1",
        "message_id": "m2",
        "asked_at": "2026-01-01T10:00:00+01:00",
    }
    first = keep(library, "question", QUESTION, asked_in=asked_in)
    assert keep(library, "question", QUESTION, asked_in=asked_in) == first
    assert book()["items"][0]["at"] == "2026-01-01T09:00:00+00:00"
    assert offers(library) == {first: [glue]}
    kept = library.client.get("/notebook/answers").json()
    (one,) = kept["questions"]
    assert one == {"id": first, "title": QUESTION, "conversation_id": "c1", "message_id": "m2"}
    assert kept["answers"] == []
    library.client.delete(f"/notebook/entries/{first}")
    assert keep(library, "question", QUESTION, asked_in=asked_in) != first


def test_when_it_was_asked_is_checked(library, book) -> None:  # noqa: F811
    asked_in = {"conversation_id": "c1", "message_id": "m2"}
    ahead = keep(
        library, "question", "One", asked_in=asked_in | {"asked_at": "2999-01-01T10:00:00Z"}
    )
    assert book(item=ahead)["items"][0]["at"] < "2999"
    for wrong in ("yesterday", "2026-01-01T10:00:00", 5):
        new = {"kind": "question", "title": "x", "asked_in": asked_in | {"asked_at": wrong}}
        reply = library.client.post("/notebook/entries", json=new)
        assert reply.status_code == (200 if wrong == 5 else 422), wrong
