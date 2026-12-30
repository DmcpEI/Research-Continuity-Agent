"""The user's decisions, ideas and questions in answers (step 72b-3), over real stores and the API."""

from __future__ import annotations

from time import perf_counter

from rca.flows.generate_flow import GenerateFlow
from rca.store.graph_store import GraphStore
from rca.store.notebook import NotebookStore
from tests.integration.test_answers_from_notes import NOTE, asked  # noqa: F401
from tests.integration.test_entries import change, keep, link
from tests.integration.test_highlights import mark
from tests.integration.test_notebook import book, save, write  # noqa: F401
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401

# ruff: noqa: F811


def check(library: Library, answer: dict) -> list[str]:
    passages = [p for citation in answer["citations"] for p in citation["passages"]]
    refs = [{name: p[name] for name in ("node_id", "text_sha256")} for p in passages]
    reply = library.client.post("/passages/check", json={"passages": refs})
    return [result["status"] for result in reply.json()["results"]]


def is_listed(reply: tuple[dict, str]) -> bool:
    """Given by code, without a model."""
    answer, prompt = reply
    stages = {stage["name"] for stage in answer["trace"]["stages"]}
    return "notebook" in stages and prompt == ""


def test_a_decision_is_answered_from_the_decision(library, asked) -> None:
    library.add("thesis.md", NOTE)
    entry = keep(
        library, title="Use the foam gripper", text="It holds porous boxes.", status="done"
    )
    answer, prompt = asked("What did I decide about the gripper?", cites="foam gripper")
    assert "[1] The user's own decision, decided, written down on" in prompt
    assert "The user's own note: thesis" in prompt  # the notes still have places
    [citation] = answer["citations"]
    assert citation["source_id"] == entry.replace("entry:", "src:entry/")
    assert citation["title"] == "Use the foam gripper"
    [passage] = citation["passages"]
    assert passage["under"].startswith("decision, decided")
    assert answer["outcome"] == "answered"
    assert "In your Notebook" not in answer["answer"]


def test_one_taken_back_is_never_given_as_current(library, asked) -> None:
    library.add("thesis.md", NOTE)
    old = keep(library, title="Use the foam gripper", status="dropped")
    keep(library, title="Use the suction cup", status="done", links=[old])
    answer, prompt = asked("Do I use the foam gripper?", cites="It is used in")
    assert "decision, taken back" in prompt and "(it no longer holds)" in prompt
    assert "- decision, decided: Use the suction cup" in prompt
    # The model of this test says nothing of it.
    assert answer["answer"].endswith("In your Notebook: “Use the foam gripper” was taken back.")


def test_not_chosen_yet_is_an_answer(library, asked) -> None:
    keep(library, title="Which gripper", text="There is no information on this yet, of either.")
    answer, _ = asked("Which gripper did I choose?")
    assert answer["outcome"] == "answered"
    assert "“Which gripper” is still to decide." in answer["answer"]


def test_a_changed_entry_is_told_from_one_whose_evidence_changed(library, asked) -> None:
    paper = library.add("boxbot.pdf", LONGER)
    entry = keep(library, title="Use the foam gripper", status="done")
    answer, _ = asked("What did I decide about the gripper?")
    assert check(library, answer) == ["same"]
    link(library, entry, f"source:{paper}")
    assert check(library, answer) == ["same"]
    change(library, entry, status="dropped")
    assert check(library, answer) == ["changed"]
    change(library, entry, status="done")
    assert check(library, answer) == ["same"]
    library.client.delete(f"/notebook/entries/{entry}")
    assert check(library, answer) == ["removed"]


def test_an_open_question_does_not_answer_itself(library, asked) -> None:
    library.add("thesis.md", NOTE)
    keep(library, "question", "Does the foam gripper slip on wet boxes?")
    _, prompt = asked("Does the foam gripper slip on wet boxes?")
    assert "own question" not in prompt
    _, prompt = asked("What questions did I have about the foam gripper?")
    assert "[1] The user's own question, still open" in prompt


def test_where_entries_are_not_read(library, asked) -> None:
    paper = library.add("boxbot.pdf", LONGER)
    keep(library, title="Pack porous boxes with a gripper", status="done")
    question = "How are porous boxes packed with a gripper?"
    assert "own decision" in asked(question)[1]
    assert "own decision" in asked(question, scope="notes")[1]
    assert "own decision" not in asked(question, scope="papers")[1]
    assert "own decision" not in asked(question, source_ids=[paper])[1]
    listed = "What did I decide?"
    assert is_listed(asked(listed))
    assert not is_listed(asked(listed, scope="papers"))
    assert not is_listed(asked(listed, source_ids=[paper]))


def test_a_library_without_entries_is_asked_as_before(library, asked) -> None:
    library.add("thesis.md", NOTE)
    save(library)  # a saved answer is no entry
    assert not is_listed(asked("What did I decide?"))
    _, prompt = asked("Why did I decide to give up on the foam gripper?")
    assert "[1] The user's own note: thesis #" in prompt
    assert GenerateFlow.OWN_NOTES in prompt and GenerateFlow.OWN_ENTRIES not in prompt


def test_the_list_of_what_is_open(library, asked) -> None:
    keep(library, "question", "Does it slip?")
    keep(library, "question", "How long does it last?", status="done")
    answer, prompt = asked("What are my open questions?")
    assert is_listed((answer, prompt))
    assert answer["outcome"] == "answered"
    assert "1 question still open" in answer["answer"] and "Does it slip?" in answer["answer"]
    assert "How long" not in answer["answer"]
    assert check(library, answer) == ["same"]
    answer, _ = asked("Which questions did I drop?")
    assert "no questions dropped" in answer["answer"]
    assert (answer["outcome"], answer["citations"]) == ("not_found", [])


def test_an_entry_sent_with_a_capital_id_can_be_cited(library, asked) -> None:
    entry = keep(library, title="Use the foam gripper", id="ABCDEF12-3456")
    assert entry == "entry:abcdef12-3456"
    answer, _ = asked("What did I decide about the gripper?")
    assert answer["citations"][0]["source_id"] == "src:entry/abcdef12-3456"


def test_a_saved_answer_that_cites_an_entry_has_no_such_source(library, book) -> None:
    entry = keep(library, title="Use the foam gripper")
    source = entry.replace("entry:", "src:entry/")
    cites = [{"source_id": source, "title": "Use the foam gripper"}]
    message = {
        "id": "m2",
        "role": "assistant",
        "content": f"It is [[{source}]].",
        "citations": cites,
    }
    body = {"conversation_id": "c9", "question": None, "answer": message}
    assert library.client.post("/notebook/answers", json=body).status_code == 200
    found = book()
    assert found["papers"] == []
    assert all(item["sources"] == [] for item in found["items"])


def test_all_that_a_decision_rests_on(library, book) -> None:
    paper = library.add("boxbot.pdf", LONGER)
    other = library.add("other.pdf", LONGER.replace("BoxBot", "CrateBot"))
    note = library.add("week.md", "# Week 1\n\nIt slipped.")
    marked = f"highlight:{mark(library, paper).json()['id']}"
    write(library, other, "Slips too.")
    answer = save(library)
    question = keep(library, "question", "Which size?", links=[answer, f"note:{other}"])
    decision = keep(library, links=[marked, f"file:{note}", question])
    link(library, question, decision)  # and each on the other
    keep(library, title="Another one", links=[marked])

    found = book(item=decision, evidence=True)
    first, *evidence = found["items"]
    assert (first["id"], found["total"]) == (decision, 1)
    assert "is_evidence" not in first
    assert {one["id"] for one in evidence} == {
        marked, f"file:{note}", question, answer, f"note:{other}",
    }  # fmt: skip
    assert len(evidence) == 5
    assert all(one["is_evidence"] for one in evidence)
    asked_for = next(one for one in evidence if one["id"] == question)
    assert len(asked_for["rests_on"]) == 3
    assert "saved" in next(one for one in evidence if one["id"] == answer)
    assert len(book(item=decision)["items"]) == 1
    # What is in the list is not in it twice.
    everything = [one["id"] for one in book(evidence=True)["items"]]
    assert len(everything) == len(set(everything)) == 7


def test_many_entries_are_read_in_time(library) -> None:
    store = GraphStore(library.settings.graph_db_path)
    notebook = NotebookStore(store.connect)
    first = notebook.add_entry("decision", "The first")
    with store.connect() as connection:
        connection.executemany(
            "INSERT INTO entries (id, kind, title, text, body, created_at, status, updated_at) "
            "VALUES (?, 'decision', ?, 'Because of it.', '{}', '2026-10-01T00:00:00+00:00', "
            "'done', '2026-10-01T00:00:00+00:00')",
            [(f"many-{n:08}", f"Use crate {n}") for n in range(2000)],
        )
        connection.executemany(
            "INSERT INTO links (entry, item, seen, created_at) VALUES (?, ?, '{}', '')",
            [(f"many-{n:08}", first) for n in range(2000)],
        )
    started = perf_counter()
    assert len(notebook.entries()) == 2001
    assert perf_counter() - started < 1  # 0.06 s here; much more says it is read once for each
