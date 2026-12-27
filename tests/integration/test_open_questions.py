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

ON_GLUE = LONGER + "\nThe glue holds for nine hours at forty degrees."
QUESTION = "How long does the glue hold?"


class Reranker:
    """Finds an answer in a passage that has the word the question is about."""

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
        scored = [
            hit.model_copy(
                update={
                    "metadata": hit.metadata
                    | {"rerank_score": 4.0 if self.word in (hit.text or "") else -6.0}
                }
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


def test_a_vector_search_that_fell_back_does_not_count(library, reranker, monkeypatch) -> None:  # noqa: F811
    keep(library, "question", QUESTION)
    library.add("glue.pdf", ON_GLUE)
    vectors, query = library.retrieve.vector_store, library.retrieve.vector_store.query

    def failing(*args, **kwargs):
        vectors.fallback_events += 1
        return query(*args, **kwargs)

    monkeypatch.setattr(vectors, "query", failing)
    assert offers(library) == {}
    assert NotebookStore(library.retrieve.graph_store.connect).next_to_look_at() is not None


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
    assert kept["questions"] == [{"id": first, "conversation_id": "c1", "message_id": "m2"}]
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
